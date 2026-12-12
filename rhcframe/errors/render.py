"""Turn any exception into a JSON envelope or an HTML error page (section 9.3)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from ..security.redirects import safe_return_to
from .exceptions import (
    ApprovalPending,
    AuthenticationRequired,
    HandlerTimeout,
    RHCError,
    ValidationFailed,
)

if TYPE_CHECKING:
    from ..rhc.context import RequestContext
    from ..rhc.registry import RegistryEntry

logger = logging.getLogger("rhcframe.errors")


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", None) or "-"


def wants_html(request: Request, entry: "RegistryEntry | None", ctx: "RequestContext | None") -> bool:
    if entry is not None and entry.kind == "page":
        return True
    if ctx is not None and ctx.is_form_post:
        return True
    if entry is None:
        return "text/html" in request.headers.get("accept", "")
    return False


def normalise(exc: BaseException, request: Request) -> RHCError:
    if isinstance(exc, ValidationError):
        return ValidationFailed.from_pydantic(exc)
    if isinstance(exc, RHCError):
        if isinstance(exc, HandlerTimeout):
            logger.warning("handler timed out", extra={"fields": {"status": 504}})
        elif exc.status_code >= 500:
            logger.error("request failed: %s", exc.code, exc_info=exc)
        return exc
    logger.error("unhandled exception", exc_info=exc)
    return RHCError()  # 500, details only in logs


def json_error(err: RHCError, request_id: str) -> JSONResponse:
    body: dict[str, Any] = {
        "error": {
            "code": err.code,
            "message": err.message,
            "request_id": request_id,
            "details": err.details,
        }
    }
    return JSONResponse(body, status_code=err.status_code, headers=err.headers)


def render_error(exc: BaseException, request: Request, entry: "RegistryEntry | None",
                 ctx: "RequestContext | None" = None) -> Response:
    runtime = getattr(request.app.state, "rhc", None)
    err = normalise(exc, request)
    request_id = _request_id(request)
    if runtime is None or not wants_html(request, entry, ctx):
        return json_error(err, request_id)

    registry = ctx.registry if ctx is not None else runtime.reloader.current
    if isinstance(err, AuthenticationRequired) and "rhc.auth.signin" in registry:
        query = {}
        if request.method == "GET":
            target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
            query["return_to"] = safe_return_to(target)
        return RedirectResponse(registry.url_for("rhc.auth.signin", **query), status_code=303)
    if isinstance(err, ApprovalPending) and "rhc.auth.pending" in registry:
        return RedirectResponse(registry.url_for("rhc.auth.pending"), status_code=303)
    return html_error(runtime, request, err, request_id, registry, ctx)


def html_error(runtime: Any, request: Request, err: RHCError, request_id: str, registry: Any,
               ctx: "RequestContext | None") -> Response:
    try:
        session = ctx.session if ctx is not None else request.state.session
        variables = runtime.renderer.standard_context(
            user=ctx.user if ctx else None,
            is_admin=ctx.is_admin if ctx else False,
            session=session,
            url_for=registry.url_for,
            request_id=request_id,
            consume_flash=False,  # an error page does not use up the user's messages
        )
        variables.update(status=err.status_code, code=err.code, message=err.message, details=err.details)
        html = runtime.renderer.render("rhc/error.html", variables)
        return HTMLResponse(html, status_code=err.status_code, headers=err.headers)
    except Exception:
        logger.exception("error page failed to render")
        text = f"<!doctype html><title>Error {err.status_code}</title><h1>Error {err.status_code}</h1>" \
               f"<p>Request ID: {request_id}</p>"
        return HTMLResponse(text, status_code=err.status_code, headers=err.headers)
