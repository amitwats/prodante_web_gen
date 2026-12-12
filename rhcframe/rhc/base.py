"""The RHC contract (sections 5.1 and 5.2)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, ClassVar, Generic, TypeVar

from pydantic import BaseModel, ValidationError
from starlette.responses import Response

from ..errors import MethodNotAllowed, error_details

if TYPE_CHECKING:
    from .context import RequestContext

ReqT = TypeVar("ReqT", bound=BaseModel)
RespT = TypeVar("RespT", bound=BaseModel)


class BaseRHC(ABC, Generic[ReqT, RespT]):
    """One request type. One instance per configured ID serves every request for that ID.

    Keep no per-request data on ``self``; request data lives in the RequestContext.
    """

    request_model: ClassVar[type[BaseModel] | None] = None  # None = no input
    response_model: ClassVar[type[BaseModel] | None] = None  # None = handle() returns a Response

    def __init__(self, rhc_id: str, settings: dict[str, Any]) -> None:
        self.rhc_id = rhc_id  # from config, never hard-coded
        self.settings = settings  # a deep copy of the entry's `settings:` block

    async def on_startup(self) -> None:
        """Open clients, warm caches."""

    async def on_shutdown(self) -> None:
        """Release resources opened in on_startup()."""

    async def before(self, ctx: "RequestContext", payload: ReqT | None) -> None:
        """Extra checks after model validation (business rules, ownership)."""

    @abstractmethod
    async def handle(self, ctx: "RequestContext", payload: ReqT | None) -> RespT | Response:
        """The request logic. Return a response model or any Starlette Response."""

    async def after(self, ctx: "RequestContext", result: RespT | Response) -> None:
        """Audit, metrics. Must not change the result."""


class HtmlRHC(BaseRHC[ReqT, BaseModel]):
    """A page: renders one template on GET and can accept the page's own form on POST."""

    template: ClassVar[str]  # e.g. "orders/new.html"
    form_model: ClassVar[type[BaseModel] | None] = None  # validates the POSTed form

    async def get_context(self, ctx: "RequestContext", payload: ReqT | None) -> dict[str, Any]:
        """Template variables for this page."""
        return {}

    async def post(self, ctx: "RequestContext", payload: ReqT | None, form: BaseModel | None) -> Response:
        """Handle the page's form. Return ctx.redirect(...) on success."""
        raise MethodNotAllowed(["GET"])

    async def handle(self, ctx: "RequestContext", payload: ReqT | None) -> Response:
        # Final: page classes override get_context() and post(), never handle().
        if ctx.request.method == "GET":
            return ctx.render(self.template, await self.get_context(ctx, payload))
        try:
            form = self.form_model.model_validate(ctx.form_data) if self.form_model else None
        except ValidationError as exc:
            context = await self.get_context(ctx, payload)
            context |= {"form_errors": error_details(exc), "form_values": ctx.form_data}
            return ctx.render(self.template, context, status_code=422)
        return await self.post(ctx, payload, form)
