"""Per-generation OpenAPI document: one path per RHC with its models (section 6.6)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import BaseModel
from pydantic.json_schema import models_json_schema

if TYPE_CHECKING:
    from .registry import RHCRegistry

REF_TEMPLATE = "#/components/schemas/{model}"

ERROR_SCHEMA = {
    "type": "object",
    "properties": {
        "error": {
            "type": "object",
            "properties": {
                "code": {"type": "string"},
                "message": {"type": "string"},
                "request_id": {"type": "string"},
                "details": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["code", "message", "request_id", "details"],
        }
    },
}


def _query_parameters(schema: dict[str, Any]) -> list[dict[str, Any]]:
    required = set(schema.get("required", []))
    return [
        {"name": name, "in": "query", "required": name in required, "schema": prop}
        for name, prop in schema.get("properties", {}).items()
    ]


def build_openapi(registry: "RHCRegistry", title: str) -> dict[str, Any]:
    models: set[type[BaseModel]] = set()
    for entry in registry.entries.values():
        cls = type(entry.rhc)
        for attr in ("request_model", "response_model", "form_model"):
            model = getattr(cls, attr, None)
            if isinstance(model, type) and issubclass(model, BaseModel):
                models.add(model)
    ordered = sorted(models, key=lambda m: (m.__module__, m.__qualname__))
    keyed = [(m, "validation") for m in ordered]
    refs, defs = models_json_schema(keyed, ref_template=REF_TEMPLATE) if keyed else ({}, {"$defs": {}})
    schemas: dict[str, Any] = dict(defs.get("$defs", {}))
    schemas["ErrorEnvelope"] = ERROR_SCHEMA

    def ref(model: type[BaseModel] | None) -> dict[str, Any] | None:
        if model is None:
            return None
        return refs.get((model, "validation"))

    def inline(model: type[BaseModel]) -> dict[str, Any]:
        r = ref(model) or {}
        name = r.get("$ref", "").rsplit("/", 1)[-1]
        return schemas.get(name, {})

    paths: dict[str, Any] = {}
    for rhc_id in sorted(registry.entries):
        entry = registry.entries[rhc_id]
        cls = type(entry.rhc)
        request_model = getattr(cls, "request_model", None)
        response_model = getattr(cls, "response_model", None)
        form_model = getattr(cls, "form_model", None)
        description = (entry.config.description if entry.config and entry.config.description
                       else (cls.__doc__ or "").strip())
        item: dict[str, Any] = {}
        for method in sorted(entry.methods):
            op: dict[str, Any] = {
                "operationId": f"{rhc_id}.{method.lower()}",
                "summary": rhc_id,
                "description": description,
                "x-rhc-kind": entry.kind,
                "x-rhc-access": entry.access,
                "responses": {
                    "default": {"description": "Error", "content": {
                        "application/json": {"schema": {"$ref": REF_TEMPLATE.format(model="ErrorEnvelope")}}}},
                },
            }
            if entry.kind == "page":
                op["responses"]["200"] = {"description": "HTML page", "content": {"text/html": {}}}
                if request_model is not None:
                    op["parameters"] = _query_parameters(inline(request_model))
                if method != "GET" and form_model is not None:
                    op["requestBody"] = {"content": {"application/x-www-form-urlencoded": {"schema": ref(form_model)}}}
            else:
                if response_model is not None:
                    op["responses"]["200"] = {"description": "OK",
                                              "content": {"application/json": {"schema": ref(response_model)}}}
                else:
                    op["responses"]["200"] = {"description": "Response defined by the handler"}
                if request_model is not None:
                    if method == "GET" or method == "DELETE":
                        op["parameters"] = _query_parameters(inline(request_model))
                    else:
                        op["requestBody"] = {"content": {
                            "application/json": {"schema": ref(request_model)},
                            "application/x-www-form-urlencoded": {"schema": ref(request_model)},
                        }}
            item[method.lower()] = op
        paths[f"{registry.prefix}/{rhc_id}"] = item

    return {
        "openapi": "3.1.0",
        "info": {"title": title, "version": f"generation {registry.generation}"},
        "paths": paths,
        "components": {"schemas": schemas},
    }
