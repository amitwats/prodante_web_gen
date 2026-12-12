"""The per-request object handed to every RHC (section 5.3)."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, TypeVar

from starlette.datastructures import UploadFile
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from ..errors import AuthenticationRequired
from ..session.models import FlashMessage, Session, UserIdentity

if TYPE_CHECKING:
    from ..services import ServiceContainer
    from .registry import RHCRegistry

T = TypeVar("T")


@dataclass(slots=True)
class RequestContext:
    request_id: str  # also in logs, response header and error bodies
    rhc_id: str
    request: Request  # raw Starlette request (headers, client IP)
    session: Session  # loaded by SessionMiddleware; mutations are saved
    user: UserIdentity | None  # approved user, or None
    is_admin: bool  # see section 8.4
    services: "ServiceContainer"  # application services (database, API clients)
    registry: "RHCRegistry"  # the generation serving this request
    logger: logging.LoggerAdapter  # pre-tagged with request_id and rhc_id
    form_data: dict[str, Any] = field(default_factory=dict)  # parsed form fields, without csrf_token
    files: dict[str, UploadFile] = field(default_factory=dict)  # multipart file parts
    is_form_post: bool = False  # body was urlencoded or multipart
    runtime: Any = field(default=None, repr=False)  # framework internals (renderer, auth, sessions)

    def require_user(self) -> UserIdentity:
        if self.user is None:
            raise AuthenticationRequired()
        return self.user

    def url_for(self, rhc_id: str, **query: Any) -> str:
        """``{prefix}/{rhc_id}?...``; raises UnknownRHC if this generation has no such ID."""
        return self.registry.url_for(rhc_id, **query)

    def redirect(self, rhc_id: str, **query: Any) -> Response:
        return RedirectResponse(self.url_for(rhc_id, **query), status_code=303)

    def flash(self, message: str, level: str = "info") -> None:
        self.session.flash = [*self.session.flash, FlashMessage(level=level, text=message)]

    def render(self, template: str, context: dict[str, Any], status_code: int = 200) -> Response:
        if self.runtime is None or getattr(self.runtime, "renderer", None) is None:
            raise RuntimeError("this RequestContext has no template renderer")
        return self.runtime.renderer.render_page(self, template, context, status_code)

    async def run_blocking(self, fn: Callable[..., T], *args: Any) -> T:
        """Run blocking or CPU-heavy work in a worker thread (cannot be cancelled once started)."""
        return await asyncio.to_thread(fn, *args)
