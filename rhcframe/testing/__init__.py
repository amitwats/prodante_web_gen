"""Testing kit (section 10.2): TestApp, FakeAuthProvider and make_context.

* ``TestApp(config_path, overrides={...})`` wraps Starlette's TestClient. It forces
  ``environment: test`` and memory stores, takes no lock file, defaults ``hot_reload`` to
  ``manual``, and replaces every configured provider with ``FakeAuthProvider`` so
  ``login_as(email, approved=True, admin=False)`` needs no network (``fake_auth=False`` keeps the
  configured providers, for testing a provider itself).
* ``make_context(...)`` builds a RequestContext for calling an RHC's ``handle()`` directly.
"""

from __future__ import annotations

import secrets
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping
from urllib.parse import urlencode

import yaml
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from starlette.testclient import TestClient

from ..app_factory import Runtime, create_app
from ..auth.base import AuthProvider
from ..config.loader import deep_merge
from ..errors import AuthenticationFailed, LoginCancelled
from ..logging import request_logger
from ..rhc.context import RequestContext
from ..rhc.registry import RHCRegistry, build_url
from ..rhc.reloader import ReloadReport
from ..services import ServiceContainer
from ..session.manager import SessionState, session_key
from ..session.models import AuthFlowState, Session, UserIdentity, utcnow
from ..web.templates import TemplateRenderer

__all__ = ["FakeAuthProvider", "TestApp", "make_context", "make_identity"]

TEST_SECRET = "test-secret-" + "x" * 32
FAKE_PROVIDER = "rhcframe.testing:FakeAuthProvider"


def make_identity(email: str, *, provider: str = "google", subject: str | None = None, name: str | None = None,
                  verified: bool = True) -> UserIdentity:
    return UserIdentity(provider=provider, subject=subject or f"sub-{email.lower()}", email=email.lower(),
                        email_verified=verified, name=name)


class FakeAuthProvider(AuthProvider):
    """A provider that signs in whatever identity the test queued. No network, no secrets."""

    display_name = "Test sign-in"

    def __init__(self, provider_id: str, settings: dict[str, Any], redirect_uri: str) -> None:
        super().__init__(provider_id, settings, redirect_uri)
        self.queue: list[UserIdentity] = []

    async def begin_login(self, ctx: RequestContext, return_to: str) -> Response:
        state = secrets.token_urlsafe(16)
        flows = dict(ctx.session.auth_flows)
        flows[state] = AuthFlowState(provider=self.id, nonce="fake", code_verifier="fake", return_to=return_to,
                                     created_at=utcnow())
        ctx.session.auth_flows = flows
        return RedirectResponse(ctx.url_for(f"rhc.auth.{self.id}.callback", state=state, code="fake"),
                                status_code=302)

    async def complete_login(self, ctx: RequestContext) -> tuple[UserIdentity, str]:
        query = ctx.request.query_params
        flows = dict(ctx.session.auth_flows)
        flow = flows.pop(query.get("state", ""), None)
        ctx.session.auth_flows = flows
        if query.get("error"):
            raise LoginCancelled()
        if flow is None:
            raise AuthenticationFailed("Unknown or expired sign-in attempt")
        if not self.queue:
            raise AuthenticationFailed("FakeAuthProvider has no identity queued")
        identity = self.queue.pop(0)
        if not identity.email_verified:
            raise AuthenticationFailed("Email address not verified")
        return identity.model_copy(update={"provider": self.id}), flow.return_to


def _module_roots_from_yaml(config_path: Path) -> list[str]:
    """Top-level module names an app config refers to (services, session model)."""
    try:
        raw = yaml.safe_load(config_path.read_text()) or {}
    except Exception:
        return []
    names = []
    for ref in ((raw.get("app") or {}).get("services"), (raw.get("session") or {}).get("model")):
        if isinstance(ref, str) and ":" in ref and "${" not in ref:
            names.append(ref.split(":", 1)[0].split(".", 1)[0])
    return names


def _purge(names: list[str]) -> None:
    for name in list(sys.modules):
        if any(name == n or name.startswith(n + ".") for n in names):
            del sys.modules[name]


class TestApp:
    __test__ = False  # not a pytest test class

    def __init__(self, config_path: str | Path, overrides: Mapping[str, Any] | None = None, *,
                 stores: str = "memory", data_dir: str | Path | None = None, fake_auth: bool = True,
                 raise_server_exceptions: bool = True) -> None:
        """``stores="memory"`` (default) forces memory stores; any other value (``"sqlite"``,
        ``"config"``) keeps the configured stores, with ``data_dir`` overriding ``app.data_dir``."""
        self.config_path = Path(config_path).resolve()
        overrides = dict(overrides or {})
        if data_dir is not None:
            overrides = deep_merge(overrides, {"app": {"data_dir": str(data_dir)}})
        user_overrides = overrides

        def transform(raw: dict[str, Any]) -> None:
            app = raw.setdefault("app", {})
            app["environment"] = "test"
            user_app = user_overrides.get("app", {})
            if "base_url" not in user_app:
                app["base_url"] = "http://testserver"
            if "hot_reload" not in user_app:
                app["hot_reload"] = "manual"
            session = raw.setdefault("session", {})
            if "secret_key" not in user_overrides.get("session", {}):
                session["secret_key"] = TEST_SECRET
            auth = raw.setdefault("auth", {})
            if stores == "memory":
                session["store"] = {"type": "memory"}
                auth["access_store"] = {"type": "memory"}
            if fake_auth:
                auth["providers"] = [{"id": p.get("id", "google"), "class": FAKE_PROVIDER}
                                     for p in (auth.get("providers") or [{"id": "google"}]) if isinstance(p, dict)]

        _purge(_module_roots_from_yaml(self.config_path))
        self.app = create_app(self.config_path, overrides=overrides, transform=transform, testing=True)
        self.runtime: Runtime = self.app.state.rhc
        self.client = TestClient(self.app, base_url="http://testserver", follow_redirects=True,
                                 raise_server_exceptions=raise_server_exceptions)
        self.client.__enter__()  # runs the lifespan
        self._closed = False

    # -- lifecycle ---------------------------------------------------------------------------------
    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self.client.__exit__(None, None, None)

    def __enter__(self) -> "TestApp":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # -- shortcuts ---------------------------------------------------------------------------------
    @property
    def config(self):
        return self.runtime.config

    @property
    def auth(self):
        return self.runtime.auth

    @property
    def registry(self) -> RHCRegistry:
        return self.runtime.reloader.current

    @property
    def prefix(self) -> str:
        return self.runtime.config.app.dispatch_prefix

    def url(self, rhc_id: str, **query: Any) -> str:
        return build_url(self.prefix, rhc_id, query)

    def run(self, fn: Any, *args: Any) -> Any:
        """Run an async function on the app's event loop."""
        return self.client.portal.call(fn, *args)  # type: ignore[union-attr]

    def get(self, url: str, **kwargs: Any):
        return self.client.get(url, **kwargs)

    def post(self, url: str, **kwargs: Any):
        return self.client.post(url, **kwargs)

    def request(self, method: str, url: str, **kwargs: Any):
        return self.client.request(method, url, **kwargs)

    def get_rhc(self, rhc_id: str, params: Mapping[str, Any] | None = None, **kwargs: Any):
        return self.client.get(self.url(rhc_id), params=params, **kwargs)

    def post_rhc(self, rhc_id: str, *, json: Any = None, data: Any = None, files: Any = None,
                 headers: Mapping[str, str] | None = None, csrf: bool = True, method: str = "POST", **kwargs: Any):
        all_headers = dict(headers or {})
        if csrf:
            all_headers.setdefault("X-CSRF-Token", self.csrf_token)
        return self.client.request(method, self.url(rhc_id), json=json, data=data, files=files,
                                   headers=all_headers, **kwargs)

    # -- session -----------------------------------------------------------------------------------
    @property
    def cookie_value(self) -> str | None:
        for cookie in self.client.cookies.jar:
            if cookie.name == self.runtime.sessions.cookie_name:
                return cookie.value
        return None

    def session(self) -> Session | None:
        """The stored session for this client's cookie, or None."""
        sessions = self.runtime.sessions
        session_id = sessions.signer.unsign(self.cookie_value)
        if session_id is None:
            return None
        payload = self.run(sessions.store.load, session_key(session_id))
        if payload is None:
            return None
        import json as _json

        raw = _json.loads(payload)
        raw["session_id"] = session_id
        return sessions.session_cls.model_validate(raw)

    @property
    def csrf_token(self) -> str:
        session = self.session()
        if session is None:
            self.client.get(self.url("rhc.auth.signin"))  # rendering a page stores the session
            session = self.session()
        if session is None:
            raise RuntimeError("could not establish a session")
        return session.csrf_token

    # -- auth --------------------------------------------------------------------------------------
    def login_as(self, email: str, approved: bool = True, admin: bool = False, *, name: str | None = None,
                 subject: str | None = None, provider: str | None = None, verified: bool = True,
                 return_to: str = "/"):
        provider_id = provider or next(iter(self.runtime.auth.providers))
        fake = self.runtime.auth.providers[provider_id]
        if not isinstance(fake, FakeAuthProvider):
            raise RuntimeError(f"provider {provider_id!r} is not a FakeAuthProvider")
        if admin:
            self.runtime.auth.admins.add(email.lower())
        identity = make_identity(email, provider=provider_id, subject=subject, name=name, verified=verified)
        fake.queue.append(identity)
        response = self.client.get(self.url(f"rhc.auth.{provider_id}.login", return_to=return_to))
        if approved and not admin:
            record = self.runtime.auth.cache.get(identity.key)
            if record is not None and record.status != "approved":
                self.run(self.runtime.auth.decide, identity.key, "approve", "test", None)
                response = self.client.get(self.url("rhc.auth.pending"))
        return response

    def logout(self):
        return self.post_rhc("rhc.auth.logout")

    # -- reload ------------------------------------------------------------------------------------
    def reload(self) -> ReloadReport:
        return self.run(self.runtime.reloader.reload_now, "test")


class _LenientRegistry(RHCRegistry):
    """url_for() builds a URL for any ID; for unit tests that call handle() directly."""

    def url_for(self, rhc_id: str, **query: Any) -> str:
        return build_url(self.prefix, rhc_id, query)


def make_context(
    *,
    user: UserIdentity | str | None = None,
    is_admin: bool = False,
    services: ServiceContainer | Mapping[str, Any] | None = None,
    method: str = "GET",
    form_data: dict[str, Any] | None = None,
    query: Mapping[str, Any] | None = None,
    session: Session | None = None,
    rhc_id: str = "test.rhc",
    registry: RHCRegistry | None = None,
    templates_dir: str | Path | None = None,
    headers: Mapping[str, str] | None = None,
) -> RequestContext:
    """A RequestContext for unit-testing an RHC: ``await rhc.handle(make_context(...), payload)``."""
    if isinstance(user, str):
        user = make_identity(user)
    if services is None:
        services = ServiceContainer()
    elif not isinstance(services, ServiceContainer):
        container = ServiceContainer()
        for name, service in services.items():
            container.register(name, service)
        services = container
    now = utcnow()
    if session is None:
        session = Session(session_id=secrets.token_urlsafe(32), created_at=now, last_seen_at=now,
                          expires_at=now.replace(year=now.year + 1), csrf_token=secrets.token_urlsafe(32))
    if user is not None:
        session.user = user
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {
        "type": "http", "method": method.upper(), "path": f"/rhc/{rhc_id}", "raw_path": f"/rhc/{rhc_id}".encode(),
        "query_string": urlencode(query or {}, doseq=True).encode(), "headers": raw_headers, "state": {},
        "scheme": "http", "server": ("testserver", 80), "client": ("127.0.0.1", 12345), "root_path": "",
        "path_params": {"rhc_id": rhc_id},
    }
    state = SessionState(session=session, stored=False, snapshot=session.model_dump_json(), scope_state=scope["state"])
    scope["state"]["rhc_session"] = state
    scope["state"]["session"] = session
    scope["state"]["request_id"] = "test-request-id"
    request = Request(scope)
    renderer = TemplateRenderer(Path(templates_dir) if templates_dir else None, auto_reload=True)
    runtime = SimpleNamespace(renderer=renderer)
    return RequestContext(
        request_id="test-request-id", rhc_id=rhc_id, request=request, session=session, user=user,
        is_admin=is_admin, services=services, registry=registry or _LenientRegistry(0, {}),
        logger=request_logger("test-request-id", rhc_id), form_data=dict(form_data or {}),
        is_form_post=form_data is not None, runtime=runtime,
    )
