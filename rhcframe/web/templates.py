"""Jinja2 environment and page rendering (sections 5.2 and 9.4)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from jinja2 import ChoiceLoader, Environment, FileSystemLoader, StrictUndefined, TemplateNotFound, select_autoescape
from starlette.responses import HTMLResponse

from ..session.manager import get_state

if TYPE_CHECKING:
    from ..rhc.context import RequestContext
    from ..session.models import Session, UserIdentity

FRAMEWORK_TEMPLATES = Path(__file__).parent / "templates"
FRAMEWORK_STATIC = Path(__file__).parent / "static"


class TemplateRenderer:
    """App templates first, the framework's built-in templates second (so apps can restyle them)."""

    def __init__(self, app_templates: Path | None, *, auto_reload: bool, app_name: str = "",
                 prefix: str = "/rhc") -> None:
        loaders = []
        if app_templates is not None:
            loaders.append(FileSystemLoader(str(app_templates)))
        loaders.append(FileSystemLoader(str(FRAMEWORK_TEMPLATES)))
        self.env = Environment(
            loader=ChoiceLoader(loaders),
            autoescape=select_autoescape(enabled_extensions=("html", "htm", "xml"), default_for_string=True),
            undefined=StrictUndefined,
            auto_reload=auto_reload,
            trim_blocks=True,
            lstrip_blocks=True,
        )
        self.env.globals["app_name"] = app_name
        self.env.globals["rhc_prefix"] = prefix

    def exists(self, name: str) -> bool:
        try:
            self.env.loader.get_source(self.env, name)  # type: ignore[union-attr]
            return True
        except TemplateNotFound:
            return False

    def render(self, name: str, context: dict[str, Any]) -> str:
        return self.env.get_template(name).render(context)

    @staticmethod
    def standard_context(
        *,
        user: "UserIdentity | None",
        is_admin: bool,
        session: "Session",
        url_for: Callable[..., str],
        request_id: str,
        consume_flash: bool,
    ) -> dict[str, Any]:
        flash = list(session.flash)
        if consume_flash and flash:
            session.flash = []
        return {
            "user": user,
            "is_admin": is_admin,
            "csrf_token": session.csrf_token,
            "flash": flash if consume_flash else [],
            "url_for": url_for,
            "session": session,
            "request_id": request_id,
            "form_errors": [],
            "form_values": {},
        }

    def render_page(self, ctx: "RequestContext", template: str, context: dict[str, Any],
                    status_code: int = 200) -> HTMLResponse:
        variables = self.standard_context(
            user=ctx.user, is_admin=ctx.is_admin, session=ctx.session, url_for=ctx.url_for,
            request_id=ctx.request_id, consume_flash=True,
        )
        variables.update(context)
        html = self.render(template, variables)
        try:
            get_state(ctx.request).rendered = True  # an anonymous session is stored once it renders a page
        except (KeyError, AttributeError):
            pass
        return HTMLResponse(html, status_code=status_code)
