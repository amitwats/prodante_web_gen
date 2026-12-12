"""Google sign-in: OpenID Connect authorization-code flow with PKCE (section 8.2).

Flow state lives in the framework session (``Session.auth_flows``). Authlib's HTTPX OAuth client
does the code exchange; ``joserfc`` checks the ID token. Nothing is fetched at startup.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import time
import warnings
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import urlencode

from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet
from starlette.responses import RedirectResponse, Response

from ...errors import AuthenticationFailed, LoginCancelled
from ...session.models import AuthFlowState, UserIdentity, utcnow
from ..base import AuthProvider

try:  # Authlib 1.9 prefers httpx2 (same API) and falls back to httpx; use the one it uses.
    import httpx2 as httpx
except ImportError:  # pragma: no cover - depends on the installed packages
    import httpx  # type: ignore[no-redef]

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from authlib.integrations.httpx_client import AsyncOAuth2Client

if TYPE_CHECKING:
    from ...rhc.context import RequestContext

logger = logging.getLogger("rhcframe.auth.google")

DEFAULT_ISSUER = "https://accounts.google.com"
ACCEPTED_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
DISCOVERY_TTL = 24 * 3600
JWKS_TTL = 3600
FLOW_LIFETIME = timedelta(minutes=10)
MAX_FLOWS = 5
HTTP_TIMEOUT = 10.0
LEEWAY = 60
#: The small allow-list of extra claims kept on UserIdentity.claims (never tokens).
CLAIM_ALLOW_LIST = ("hd", "locale")

ClientFactory = Callable[..., AsyncOAuth2Client]


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _jwt_header(token: str) -> dict[str, Any]:
    try:
        segment = token.split(".", 1)[0]
        padded = segment + "=" * (-len(segment) % 4)
        header = json.loads(base64.urlsafe_b64decode(padded))
    except Exception:
        raise AuthenticationFailed("Malformed ID token") from None
    if not isinstance(header, dict):
        raise AuthenticationFailed("Malformed ID token")
    return header


class GoogleOIDCProvider(AuthProvider):
    display_name = "Google"

    def __init__(self, provider_id: str, settings: dict[str, Any], redirect_uri: str,
                 client_factory: ClientFactory | None = None) -> None:
        super().__init__(provider_id, settings, redirect_uri)
        try:
            self.client_id: str = str(settings["client_id"])
            self.client_secret: str = str(settings["client_secret"])
        except KeyError as exc:
            raise ValueError(f"setting {exc.args[0]!r} is required") from None
        if not self.client_id or not self.client_secret:
            raise ValueError("client_id and client_secret must not be empty")
        self.issuer: str = str(settings.get("issuer", DEFAULT_ISSUER)).rstrip("/")
        scopes = settings.get("scopes", "openid email profile")
        self.scopes: str = " ".join(scopes) if isinstance(scopes, list) else str(scopes)
        self._client_factory: ClientFactory = client_factory or AsyncOAuth2Client
        self._client: AsyncOAuth2Client | None = None
        self._discovery: dict[str, Any] | None = None
        self._discovery_at = 0.0
        self._jwks: KeySet | None = None
        self._jwks_at = 0.0

    # -- outbound HTTP -----------------------------------------------------------------------------
    @property
    def client(self) -> AsyncOAuth2Client:
        if self._client is None:
            self._client = self._client_factory(
                client_id=self.client_id,
                client_secret=self.client_secret,
                redirect_uri=self.redirect_uri,
                timeout=HTTP_TIMEOUT,
            )
        return self._client

    async def on_shutdown(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _get_json(self, url: str) -> dict[str, Any]:
        try:
            response = await self.client.request("GET", url, withhold_token=True)
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise AuthenticationFailed(f"Could not reach the identity provider ({type(exc).__name__})") from None
        if not isinstance(data, dict):
            raise AuthenticationFailed("Unexpected response from the identity provider")
        return data

    async def discovery(self) -> dict[str, Any]:
        if self._discovery is None or time.monotonic() - self._discovery_at > DISCOVERY_TTL:
            self._discovery = await self._get_json(f"{self.issuer}/.well-known/openid-configuration")
            self._discovery_at = time.monotonic()
        return self._discovery

    async def jwks(self, force: bool = False) -> KeySet:
        if force or self._jwks is None or time.monotonic() - self._jwks_at > JWKS_TTL:
            doc = await self.discovery()
            data = await self._get_json(doc["jwks_uri"])
            try:
                self._jwks = KeySet.import_key_set(data)  # type: ignore[arg-type]
            except Exception:
                raise AuthenticationFailed("Invalid JWKS from the identity provider") from None
            self._jwks_at = time.monotonic()
        return self._jwks

    # -- begin_login -------------------------------------------------------------------------------
    async def begin_login(self, ctx: "RequestContext", return_to: str) -> Response:
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        now = utcnow()
        flows = {k: f for k, f in ctx.session.auth_flows.items() if now - f.created_at < FLOW_LIFETIME}
        newest = sorted(flows.items(), key=lambda item: item[1].created_at, reverse=True)[: MAX_FLOWS - 1]
        flows = dict(newest)
        flows[state] = AuthFlowState(provider=self.id, nonce=nonce, code_verifier=verifier,
                                     return_to=return_to, created_at=now)
        ctx.session.auth_flows = flows
        doc = await self.discovery()
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": self.scopes,
            "state": state,
            "nonce": nonce,
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
        return RedirectResponse(f"{doc['authorization_endpoint']}?{urlencode(params)}", status_code=302)

    # -- complete_login ----------------------------------------------------------------------------
    async def complete_login(self, ctx: "RequestContext") -> tuple[UserIdentity, str]:
        query = ctx.request.query_params
        flows = dict(ctx.session.auth_flows)
        state = query.get("state") or ""
        flow = flows.pop(state, None) if state else None
        ctx.session.auth_flows = flows  # state is single-use
        if query.get("error"):
            raise LoginCancelled()
        if flow is None or flow.provider != self.id or utcnow() - flow.created_at >= FLOW_LIFETIME:
            raise AuthenticationFailed("Unknown or expired sign-in attempt")
        code = query.get("code")
        if not code:
            raise AuthenticationFailed("Missing authorization code")

        doc = await self.discovery()
        try:
            token = await self.client.fetch_token(
                doc["token_endpoint"], grant_type="authorization_code", code=code,
                code_verifier=flow.code_verifier, redirect_uri=self.redirect_uri,
            )
        except Exception as exc:
            raise AuthenticationFailed(f"Code exchange failed ({type(exc).__name__})") from None
        finally:
            self.client.token = None  # discard access and refresh tokens
        id_token = token.get("id_token") if isinstance(token, dict) else None
        if not id_token:
            raise AuthenticationFailed("No ID token in the token response")
        claims = await self.verify_id_token(id_token, flow.nonce)

        verified = claims.get("email_verified")
        if not (verified is True or verified == "true"):
            raise AuthenticationFailed("Email address not verified by the identity provider")
        email = claims.get("email")
        if not isinstance(email, str) or not email:
            raise AuthenticationFailed("No email address in the ID token")
        identity = UserIdentity(
            provider=self.id,
            subject=str(claims["sub"]),
            email=email.lower(),
            email_verified=True,
            name=claims.get("name"),
            picture_url=claims.get("picture"),
            claims={k: claims[k] for k in CLAIM_ALLOW_LIST if k in claims},
        )
        return identity, flow.return_to

    async def verify_id_token(self, id_token: str, nonce: str) -> dict[str, Any]:
        header = _jwt_header(id_token)
        if header.get("alg") != "RS256":
            raise AuthenticationFailed("ID token must be signed with RS256")
        keys = await self.jwks()
        kid = header.get("kid")
        if kid and not any(k.kid == kid for k in keys.keys):
            keys = await self.jwks(force=True)  # re-fetched once for an unknown key ID
        try:
            decoded = jwt.decode(id_token, keys, algorithms=["RS256"])
        except (JoseError, ValueError) as exc:
            raise AuthenticationFailed(f"ID token signature invalid ({type(exc).__name__})") from None
        registry = jwt.JWTClaimsRegistry(
            leeway=LEEWAY,
            iss={"essential": True, "values": list(ACCEPTED_ISSUERS)},
            aud={"essential": True, "value": self.client_id},
            exp={"essential": True},
            iat={"essential": True},
            sub={"essential": True},
            nonce={"essential": True, "value": nonce},
        )
        try:
            registry.validate(decoded.claims)
        except (JoseError, ValueError) as exc:
            raise AuthenticationFailed(f"ID token claims invalid ({type(exc).__name__})") from None
        return dict(decoded.claims)
