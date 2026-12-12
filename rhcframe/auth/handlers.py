"""Built-in sign-in RHCs (section 8.6): sign-in, login, callback, pending, denied, logout, me."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel
from starlette.responses import JSONResponse, RedirectResponse, Response

from ..errors import AuthenticationFailed, LoginCancelled
from ..rhc.base import BaseRHC, HtmlRHC
from ..security.redirects import safe_return_to

if TYPE_CHECKING:
    from ..app_factory import Runtime
    from ..rhc.context import RequestContext
    from .base import AuthProvider

logger = logging.getLogger("rhcframe.auth")


class BuiltinMixin:
    """Built-ins get the framework runtime; they are created once and shared by every generation."""

    def __init__(self, rhc_id: str, settings: dict[str, Any], *, runtime: "Runtime") -> None:
        super().__init__(rhc_id, settings)  # type: ignore[call-arg]
        self.runtime = runtime


class ReturnToQuery(BaseModel):
    return_to: str | None = None


class SignInPage(BuiltinMixin, HtmlRHC):
    """Sign-in page listing enabled providers; a signed-in user is sent home."""

    template = "rhc/signin.html"
    request_model = ReturnToQuery

    async def handle(self, ctx: "RequestContext", payload: ReturnToQuery | None) -> Response:
        if ctx.user is not None:
            return ctx.redirect(self.runtime.config.app.home_rhc)
        return_to = safe_return_to(payload.return_to if payload else None)
        providers = [
            {"id": p.id, "name": p.display_name,
             "url": ctx.url_for(f"rhc.auth.{p.id}.login", return_to=return_to)}
            for p in self.runtime.auth.providers.values()
        ]
        return ctx.render(self.template, {"providers": providers, "return_to": return_to})


class ProviderLogin(BuiltinMixin, BaseRHC):
    """Starts sign-in with one provider."""

    request_model = ReturnToQuery

    def __init__(self, rhc_id: str, settings: dict[str, Any], *, runtime: "Runtime",
                 provider: "AuthProvider") -> None:
        super().__init__(rhc_id, settings, runtime=runtime)
        self.provider = provider

    async def handle(self, ctx: "RequestContext", payload: ReturnToQuery | None) -> Response:
        return_to = safe_return_to(payload.return_to if payload else None)
        return await self.provider.begin_login(ctx, return_to)


class ProviderCallback(BuiltinMixin, BaseRHC):
    """Completes sign-in and applies the approval rules of section 8.3.

    A GET that changes state: inherent in the OAuth redirect, protected by state, nonce and PKCE.
    """

    def __init__(self, rhc_id: str, settings: dict[str, Any], *, runtime: "Runtime",
                 provider: "AuthProvider") -> None:
        super().__init__(rhc_id, settings, runtime=runtime)
        self.provider = provider

    async def handle(self, ctx: "RequestContext", payload: None) -> Response:
        try:
            identity, return_to = await self.provider.complete_login(ctx)
        except LoginCancelled:
            ctx.flash("Sign-in cancelled", "warning")
            return ctx.redirect("rhc.auth.signin")
        except AuthenticationFailed as exc:
            logger.warning("sign-in failed", extra={"fields": {"provider": self.provider.id, "reason": exc.message}})
            return ctx.render("rhc/error.html", {
                "status": 401, "code": exc.code, "message": "Sign-in failed. Please try again.",
                "details": [], "show_signin": True,
            }, status_code=401)
        return await self.runtime.auth.complete_sign_in(ctx, identity, return_to)


class PendingPage(BuiltinMixin, HtmlRHC):
    """'Request sent' page; re-checks approval on each visit."""

    template = "rhc/pending.html"

    async def handle(self, ctx: "RequestContext", payload: None) -> Response:
        redirect = await self.runtime.auth.check_pending(ctx)
        if redirect is not None:
            return redirect
        return ctx.render(self.template, {"pending_identity": ctx.session.pending_identity})


class DeniedQuery(BaseModel):
    reason: str | None = None


class DeniedPage(BuiltinMixin, HtmlRHC):
    """Access-denied page; reason=closed shows 'requests closed'."""

    template = "rhc/denied.html"
    request_model = DeniedQuery

    async def get_context(self, ctx: "RequestContext", payload: DeniedQuery | None) -> dict[str, Any]:
        return {"closed": bool(payload and payload.reason == "closed")}


class Logout(BuiltinMixin, BaseRHC):
    """Destroys the session; redirects to the sign-in page."""

    async def handle(self, ctx: "RequestContext", payload: None) -> Response:
        provider_response = None
        user = ctx.user or ctx.session.pending_identity
        if user is not None and user.provider in self.runtime.auth.providers:
            provider_response = await self.runtime.auth.providers[user.provider].logout(ctx)
        await self.runtime.sessions.destroy(ctx)
        if user is not None:
            logger.info("signed out", extra={"fields": {"user_key": user.key}})
        return provider_response or RedirectResponse(ctx.url_for("rhc.auth.signin"), status_code=303)


class Me(BuiltinMixin, BaseRHC):
    """Returns {email, name, picture_url, is_admin} or null."""

    async def handle(self, ctx: "RequestContext", payload: None) -> Response:
        if ctx.user is None:
            return JSONResponse(None)
        return JSONResponse({"email": ctx.user.email, "name": ctx.user.name,
                             "picture_url": ctx.user.picture_url, "is_admin": ctx.is_admin})
