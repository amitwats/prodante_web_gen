"""Built-in admin and operations RHCs (section 8.6): access, decide, reload, docs, openapi, health."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field, field_validator
from starlette.responses import JSONResponse, Response

from ..auth.access.models import AccessStatus
from ..auth.handlers import BuiltinMixin
from ..rhc.base import BaseRHC, HtmlRHC

if TYPE_CHECKING:
    from ..rhc.context import RequestContext

logger = logging.getLogger("rhcframe.admin")

STATUS_ORDER = [AccessStatus.PENDING, AccessStatus.APPROVED, AccessStatus.REJECTED, AccessStatus.REVOKED]


class AccessPage(BuiltinMixin, HtmlRHC):
    """Lists accounts by status, pending first, with each account's events."""

    template = "rhc/admin_access.html"

    async def get_context(self, ctx: "RequestContext", payload: None) -> dict[str, Any]:
        auth = self.runtime.auth
        records = sorted(auth.cache.values(), key=lambda r: r.requested_at)
        groups = []
        for status in STATUS_ORDER:
            rows = []
            for record in (r for r in records if r.status == status):
                rows.append({
                    "record": record,
                    "events": await auth.store.events(record.user_key),
                    "config_admin": auth.is_config_admin_record(record),
                    "former_config_admin": auth.is_former_config_admin(record),
                })
            groups.append({"status": status.value, "rows": rows})
        return {"groups": groups, "pending_count": auth.pending_count(), "max_pending": auth.max_pending}


class DecideRequest(BaseModel):
    user_key: str = Field(min_length=3, max_length=300)
    action: Literal["approve", "reject", "revoke"]
    note: str | None = Field(None, max_length=500)

    @field_validator("note", mode="before")
    @classmethod
    def _blank_is_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value.strip() if isinstance(value, str) else value


class DecideAccess(BuiltinMixin, BaseRHC):
    """Applies approve, reject or revoke to one user_key; flashes the result; redirects back."""

    request_model = DecideRequest

    async def handle(self, ctx: "RequestContext", payload: DecideRequest) -> Response:
        actor = ctx.require_user().email or ctx.require_user().key
        record = await self.runtime.auth.decide(payload.user_key, payload.action, actor, payload.note)
        past = {"approve": "approved", "reject": "rejected", "revoke": "revoked"}[payload.action]
        ctx.flash(f"{record.email or record.user_key} {past}", "success")
        return ctx.redirect("rhc.admin.access")


class ReloadPage(BuiltinMixin, HtmlRHC):
    """Registry generation, last reload result and any 'restart required' notice; POST reloads."""

    template = "rhc/admin_reload.html"

    async def get_context(self, ctx: "RequestContext", payload: None) -> dict[str, Any]:
        reloader = self.runtime.reloader
        return {
            "generation": reloader.current.generation,
            "serving_generation": ctx.registry.generation,
            "mode": self.runtime.config.app.hot_reload,
            "last_report": reloader.last_report,
            "restart_required": reloader.restart_required,
            "user_ids": sorted(e.rhc_id for e in reloader.current.user_entries()),
        }

    async def post(self, ctx: "RequestContext", payload: None, form: BaseModel | None) -> Response:
        reloader = self.runtime.reloader
        if self.runtime.config.app.hot_reload == "off":
            logger.warning("reload refused: app.hot_reload is off")
            ctx.flash("Hot reload is off; restart the server to apply changes.", "warning")
            return ctx.redirect(self.rhc_id)
        report = await reloader.reload_now("admin")
        if report.ok:
            ctx.flash(f"Reloaded: generation {report.generation}", "success")
        else:
            ctx.flash("Reload failed; the previous version is still serving.", "error")
        return ctx.redirect(self.rhc_id)


class DocsPage(BuiltinMixin, HtmlRHC):
    """API documentation for the current generation."""

    template = "rhc/docs.html"

    async def get_context(self, ctx: "RequestContext", payload: None) -> dict[str, Any]:
        doc = ctx.registry.openapi(self.runtime.config.app.name)
        operations = []
        for path, item in doc["paths"].items():
            for method, op in item.items():
                operations.append({
                    "path": path, "method": method.upper(), "summary": op.get("summary", ""),
                    "description": op.get("description", ""), "access": op.get("x-rhc-access", ""),
                    "kind": op.get("x-rhc-kind", ""),
                    "request": json.dumps(op.get("requestBody") or op.get("parameters") or None, indent=2),
                    "response": json.dumps(op.get("responses", {}).get("200", {}), indent=2),
                })
        schemas = {name: json.dumps(schema, indent=2) for name, schema in doc["components"]["schemas"].items()}
        return {"operations": operations, "schemas": schemas, "generation": ctx.registry.generation}


class OpenAPIDoc(BuiltinMixin, BaseRHC):
    """The OpenAPI document as JSON."""

    async def handle(self, ctx: "RequestContext", payload: None) -> Response:
        return JSONResponse(ctx.registry.openapi(self.runtime.config.app.name))


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    generation: int


class Health(BuiltinMixin, BaseRHC):
    """Runs SELECT 1 on the database and returns {status, generation}."""

    response_model = HealthResponse

    async def handle(self, ctx: "RequestContext", payload: None) -> Any:
        status: Literal["ok", "degraded"] = "ok"
        db = self.runtime.database
        if db is not None:
            try:
                if not await db.ping():
                    status = "degraded"
            except Exception:
                logger.exception("health check: database ping failed")
                status = "degraded"
        result = HealthResponse(status=status, generation=ctx.registry.generation)
        if status != "ok":
            return JSONResponse(result.model_dump(), status_code=503)
        return result
