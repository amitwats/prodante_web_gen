"""The single ``{prefix}/{rhc_id}`` endpoint (section 6.6).

Steps: lookup, method, user, guard, body, CSRF, validation, before + handle (time-limited),
after, result. One error path around all of them, inside both middleware layers.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from ..errors import HandlerTimeout, MethodNotAllowed
from ..errors.render import render_error
from ..logging import request_logger, rhc_id_var
from ..security import csrf
from ..security.headers import apply_default_headers
from ..session.manager import get_state
from .context import RequestContext
from .payload import MULTIPART_TYPE, URLENCODED_TYPE, Body, query_dict, read_body, validate_model
from .registry import RegistryEntry, RHCRegistry

if TYPE_CHECKING:
    from ..app_factory import Runtime

logger = logging.getLogger("rhcframe.dispatcher")

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class ContractViolation(Exception):
    """handle() returned something that is neither a Response nor its response_model."""


class Dispatcher:
    def __init__(self, runtime: "Runtime") -> None:
        self.runtime = runtime

    async def __call__(self, request: Request) -> Response:
        rhc_id = request.path_params.get("rhc_id", "")
        registry = self.runtime.reloader.current  # read once; fixed for this request
        request.state.rhc_id = rhc_id
        request.state.generation = registry.generation
        token = rhc_id_var.set(rhc_id)
        try:
            with registry.track_request():  # lets a reload wait for in-flight work
                response = await self._dispatch(request, rhc_id, registry)
        finally:
            rhc_id_var.reset(token)
        return apply_default_headers(response)

    async def _dispatch(self, request: Request, rhc_id: str, registry: RHCRegistry) -> Response:
        rt = self.runtime
        entry: RegistryEntry | None = None
        ctx: RequestContext | None = None
        try:
            entry = registry.get(rhc_id)  # 1. NotFound
            if request.method not in entry.methods:  # 2. 405 with Allow
                raise MethodNotAllowed(entry.methods)
            ctx = self.build_context(request, entry, registry)  # 3. user + approval
            rt.guard.check(entry, ctx)  # 4. access level, before any body is read
            body = await read_body(request, rt.config.app.max_body_bytes)  # 5. 400 / 413 / 415
            ctx.files = body.files
            if request.method in UNSAFE_METHODS:  # 6. CSRF
                csrf.check(ctx.session, request.headers, body.fields if body.is_form else None)
            if body.is_form:
                body.fields.pop(csrf.FORM_FIELD, None)
                ctx.form_data = body.fields
            payload = self.validate_inputs(entry, request, body)  # 7. 422
            limit = asyncio.timeout(entry.timeout_seconds)
            try:
                async with limit:  # 8. before + handle
                    await entry.rhc.before(ctx, payload)
                    result = await entry.rhc.handle(ctx, payload)
            except TimeoutError:
                if limit.expired():
                    raise HandlerTimeout(entry.timeout_seconds) from None
                raise  # the handler's own TimeoutError takes the normal 500 path
            await self.run_after(entry, ctx, result)  # 9. errors logged only
            return self.render_result(result, entry)  # 10. model -> JSON
        except Exception as exc:  # 11. one error path
            return render_error(exc, request, entry, ctx)

    def build_context(self, request: Request, entry: RegistryEntry, registry: RHCRegistry) -> RequestContext:
        rt = self.runtime
        session = get_state(request).session
        user, is_admin = rt.auth.resolve(session)
        request.state.user_key = user.key if user else None
        request_id = getattr(request.state, "request_id", "-")
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        return RequestContext(
            request_id=request_id,
            rhc_id=entry.rhc_id,
            request=request,
            session=session,
            user=user,
            is_admin=is_admin,
            services=rt.services,
            registry=registry,
            logger=request_logger(request_id, entry.rhc_id),
            is_form_post=content_type in (URLENCODED_TYPE, MULTIPART_TYPE),
            runtime=rt,
        )

    @staticmethod
    def validate_inputs(entry: RegistryEntry, request: Request, body: Body) -> Any:
        query = query_dict(request)
        model = type(entry.rhc).request_model
        if entry.kind == "page":
            return validate_model(model, query)  # form fields are validated by HtmlRHC.handle()
        if model is None:
            return None
        merged = {**query, **body.fields}  # the body wins on a clash
        return validate_model(model, merged)

    @staticmethod
    async def run_after(entry: RegistryEntry, ctx: RequestContext, result: Any) -> None:
        try:
            await entry.rhc.after(ctx, result)
        except Exception:
            ctx.logger.exception("after() failed; the response is unchanged")

    @staticmethod
    def render_result(result: Any, entry: RegistryEntry) -> Response:
        if isinstance(result, Response):
            return result
        model = type(entry.rhc).response_model
        if model is not None and isinstance(result, model):
            return JSONResponse(result.model_dump(mode="json"))
        got = type(result).__name__ if not isinstance(result, BaseModel) else type(result).__name__
        raise ContractViolation(
            f"{type(entry.rhc).__name__}.handle() returned {got}; expected a Response or its response_model"
        )
