"""Providers, the access cache, user resolution and the approval rules (sections 8.3 to 8.7)."""

from __future__ import annotations

import asyncio
import inspect
import logging
from typing import TYPE_CHECKING, Any, Callable

from starlette.responses import RedirectResponse, Response

from ..config.models import FrameworkConfig
from ..errors import ConfigError, Conflict, NotFound
from ..security.redirects import safe_return_to
from ..session.models import UserIdentity
from ..utils import import_string
from .access.models import TRANSITIONS, AccessRecord, AccessStatus
from .access.store import AccessStore
from .base import AuthProvider

if TYPE_CHECKING:
    from ..rhc.context import RequestContext
    from ..session.manager import SessionManager
    from ..session.models import Session

logger = logging.getLogger("rhcframe.auth")

ProviderFactory = Callable[[str, dict[str, Any], str], AuthProvider]


def callback_uri(config: FrameworkConfig, provider_id: str) -> str:
    """Always built from config, never from the request's Host header."""
    return f"{config.app.base_url}{config.app.dispatch_prefix}/rhc.auth.{provider_id}.callback"


def load_providers(config: FrameworkConfig) -> dict[str, AuthProvider]:
    errors: list[str] = []
    providers: dict[str, AuthProvider] = {}
    for pc in config.auth.providers:
        where = f"{config.config_path}: auth.providers (id={pc.id})"
        try:
            cls = import_string(pc.class_path)
        except Exception as exc:
            errors.append(f"{where}: cannot import {pc.class_path}: {type(exc).__name__}: {exc}")
            continue
        if not (inspect.isclass(cls) and issubclass(cls, AuthProvider)):
            errors.append(f"{where}: {pc.class_path} is not an AuthProvider subclass")
            continue
        if inspect.isabstract(cls):
            errors.append(f"{where}: {pc.class_path} does not implement begin_login() and complete_login()")
            continue
        for name in ("begin_login", "complete_login", "logout", "on_startup", "on_shutdown"):
            if not inspect.iscoroutinefunction(getattr(cls, name)):
                errors.append(f"{where}: {cls.__name__}.{name} must be an async def method")
        try:
            providers[pc.id] = cls(pc.id, dict(pc.settings), callback_uri(config, pc.id))
        except Exception as exc:
            errors.append(f"{where}: {cls.__name__}(...) failed: {type(exc).__name__}: {exc}")
    if errors:
        raise ConfigError(errors)
    return providers


class AuthRegistry:
    def __init__(self, config: FrameworkConfig, providers: dict[str, AuthProvider], access_store: AccessStore,
                 sessions: "SessionManager") -> None:
        self.config = config
        self.providers = providers
        self.store = access_store
        self.sessions = sessions
        self.admins: set[str] = {a.lower() for a in config.auth.admins}
        self.admin_providers: set[str] = set(config.auth.admin_providers)
        self.max_pending = config.auth.max_pending_requests
        self.cache: dict[str, AccessRecord] = {}
        self._lock: asyncio.Lock | None = None

    @classmethod
    def from_config(cls, config: FrameworkConfig, access_store: AccessStore,
                    sessions: "SessionManager") -> "AuthRegistry":
        return cls(config, load_providers(config), access_store, sessions)

    @property
    def lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    # -- startup -------------------------------------------------------------------------------
    async def load_cache(self) -> None:
        self.cache = {r.user_key: r for r in await self.store.list()}
        former = [r for r in self.cache.values() if self.is_former_config_admin(r)]
        if former:
            logger.warning(
                "accounts approved by config are no longer in auth.admins; they stay approved users "
                "until an admin revokes them",
                extra={"fields": {"accounts": [f"{r.user_key} ({r.email})" for r in former]}},
            )

    # -- admin tests (section 8.4) ---------------------------------------------------------------
    def is_config_admin(self, identity: UserIdentity | None) -> bool:
        if identity is None:
            return False
        return (identity.provider in self.admin_providers and identity.email_verified
                and (identity.email or "").lower() in self.admins)

    def is_config_admin_record(self, record: AccessRecord) -> bool:
        # Records are created only from verified identities.
        return record.provider in self.admin_providers and (record.email or "").lower() in self.admins

    def is_former_config_admin(self, record: AccessRecord) -> bool:
        return (record.decided_by == "config" and record.status == AccessStatus.APPROVED
                and not self.is_config_admin_record(record))

    # -- per request (section 8.7) ----------------------------------------------------------------
    def resolve(self, session: "Session") -> tuple[UserIdentity | None, bool]:
        user = session.user
        if user is not None:
            record = self.cache.get(user.key)
            if record is None or record.status != AccessStatus.APPROVED:
                session.user = None
                user = None
        return user, self.is_config_admin(user)

    def pending_count(self) -> int:
        return sum(1 for r in self.cache.values() if r.status == AccessStatus.PENDING)

    # -- sign-in rules (section 8.3, step 5) ----------------------------------------------------
    async def complete_sign_in(self, ctx: "RequestContext", identity: UserIdentity, return_to: str) -> Response:
        old = ctx.session
        anonymous = old.user is None and old.pending_identity is None
        flows = dict(old.auth_flows) if anonymous else {}
        await self.sessions.rotate(ctx, keep_data=anonymous)
        session = ctx.session
        session.auth_flows = flows
        return_to = safe_return_to(return_to)
        registry = ctx.registry

        async with self.lock:
            record = self.cache.get(identity.key)
            if record is not None and (record.email != identity.email or record.name != identity.name):
                await self.store.update_profile(identity.key, identity.email, identity.name)
                record = await self._refresh(identity.key)

            if self.is_config_admin(identity):
                record = await self.store.approve_from_config(identity)
                self.cache[identity.key] = record
                await self._signed_in(session, identity)
                return RedirectResponse(return_to, status_code=303)
            if record is not None and record.status == AccessStatus.APPROVED:
                await self._signed_in(session, identity)
                return RedirectResponse(return_to, status_code=303)
            if record is None:
                if self.pending_count() >= self.max_pending:
                    logger.warning("access request refused: pending requests at the limit")
                    return RedirectResponse(registry.url_for("rhc.auth.denied", reason="closed"), status_code=303)
                record = await self.store.create_request(identity)
                self.cache[identity.key] = record
                logger.info("access requested", extra={"fields": {"user_key": identity.key}})
            if record.status == AccessStatus.PENDING:
                session.pending_identity = identity
                session.return_to = return_to
                return RedirectResponse(registry.url_for("rhc.auth.pending"), status_code=303)
            # rejected or revoked: no identity in the session
            return RedirectResponse(registry.url_for("rhc.auth.denied"), status_code=303)

    async def _refresh(self, user_key: str) -> AccessRecord | None:
        """Write-through: the cache always holds exactly what the store holds."""
        record = await self.store.get(user_key)
        if record is None:
            self.cache.pop(user_key, None)
        else:
            self.cache[user_key] = record
        return record

    async def _signed_in(self, session: "Session", identity: UserIdentity) -> None:
        session.user = identity
        session.pending_identity = None
        session.return_to = None
        await self.store.touch_login(identity.key)
        await self._refresh(identity.key)
        logger.info("signed in", extra={"fields": {"user_key": identity.key}})

    async def check_pending(self, ctx: "RequestContext") -> Response | None:
        """The pending page's re-check (section 8.3, step 7). None means: show the page."""
        session = ctx.session
        registry = ctx.registry
        home = registry.url_for(self.config.app.home_rhc)
        identity = session.pending_identity
        if identity is None:
            target = home if ctx.user is not None else registry.url_for("rhc.auth.signin")
            return RedirectResponse(target, status_code=303)
        record = self.cache.get(identity.key)
        if record is not None and record.status == AccessStatus.APPROVED:
            return_to = session.return_to or home
            await self.sessions.rotate(ctx, keep_data=True)
            await self._signed_in(ctx.session, identity)
            ctx.user = identity
            ctx.is_admin = self.is_config_admin(identity)
            return RedirectResponse(safe_return_to(return_to), status_code=303)
        if record is None or record.status in (AccessStatus.REJECTED, AccessStatus.REVOKED):
            session.pending_identity = None
            session.return_to = None
            return RedirectResponse(registry.url_for("rhc.auth.denied"), status_code=303)
        return None

    # -- admin decisions (section 8.5) -------------------------------------------------------------
    async def decide(self, user_key: str, action: str, actor: str, note: str | None) -> AccessRecord:
        if action not in TRANSITIONS:
            raise Conflict(f"unknown action {action!r}")
        async with self.lock:
            record = self.cache.get(user_key)
            if record is None:
                raise NotFound(f"No access record for {user_key}")
            if action in ("reject", "revoke") and self.is_config_admin_record(record):
                raise Conflict("managed in configuration")
            allowed_from, to_status = TRANSITIONS[action]
            if record.status not in allowed_from:
                raise Conflict(f"cannot {action} an account that is {record.status.value}")
            updated = await self.store.set_status(user_key, to_status, actor, note)
            self.cache[user_key] = updated
        if action in ("reject", "revoke"):
            deleted = await self.sessions.store.delete_for_user(user_key)
            logger.info("sessions deleted", extra={"fields": {"user_key": user_key, "count": deleted}})
        logger.info("access decision", extra={"fields": {"user_key": user_key, "action": action, "actor": actor}})
        return updated
