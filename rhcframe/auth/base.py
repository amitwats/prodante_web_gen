"""Sign-in provider interface (section 8.1). New mechanisms implement this; the core is unchanged."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

from starlette.responses import Response

from ..session.models import UserIdentity

if TYPE_CHECKING:
    from ..rhc.context import RequestContext


class AuthProvider(ABC):
    id: str  # from config, e.g. "google"
    display_name: str = "Sign in"  # shown on the sign-in page

    def __init__(self, provider_id: str, settings: dict[str, Any], redirect_uri: str) -> None:
        self.id = provider_id
        self.settings = dict(settings)
        self.redirect_uri = redirect_uri

    async def on_startup(self) -> None:
        """Optional: open clients. No network access is needed at startup."""

    async def on_shutdown(self) -> None:
        """Optional: close clients."""

    @abstractmethod
    async def begin_login(self, ctx: "RequestContext", return_to: str) -> Response:
        """Store flow state in ctx.session.auth_flows and redirect to the identity provider."""

    @abstractmethod
    async def complete_login(self, ctx: "RequestContext") -> tuple[UserIdentity, str]:
        """Validate the callback. Return the verified identity and the flow's return_to,
        or raise AuthenticationFailed / LoginCancelled."""

    async def logout(self, ctx: "RequestContext") -> Response | None:
        """Optional provider-side sign-out; None = local sign-out only."""
        return None
