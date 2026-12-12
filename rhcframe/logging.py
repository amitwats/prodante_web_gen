"""Structured JSON logging with a request-scoped context (section 9.6).

Never logged: query strings, request or response bodies, cookies, tokens, session IDs, CSRF
tokens and secret config values. Callers pass structured values through ``extra={"fields": ...}``.
"""

from __future__ import annotations

import contextvars
import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("rhc_request_id", default=None)
rhc_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("rhc_rhc_id", default=None)

_HANDLER_NAME = "rhcframe-json"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        request_id = getattr(record, "request_id", None) or request_id_var.get()
        rhc_id = getattr(record, "rhc_id", None) or rhc_id_var.get()
        if request_id:
            data["request_id"] = request_id
        if rhc_id:
            data["rhc_id"] = rhc_id
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            for key, value in fields.items():
                data.setdefault(key, value)
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, default=str)


def configure_logging(level: int = logging.INFO) -> None:
    """Install the JSON handler on the root logger once. Safe to call repeatedly."""
    root = logging.getLogger()
    if not any(getattr(h, "name", None) == _HANDLER_NAME for h in root.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.set_name(_HANDLER_NAME)
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)
    if root.level == logging.NOTSET or root.level > level:
        root.setLevel(level)
    # httpx logs full request URLs at INFO; uvicorn's access log prints query strings.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").disabled = True
    logging.getLogger("watchfiles").setLevel(logging.WARNING)


class RequestLoggerAdapter(logging.LoggerAdapter):
    """Pre-tagged with request_id and rhc_id for ``ctx.logger``."""

    def process(self, msg: Any, kwargs: Any) -> tuple[Any, Any]:
        extra = dict(kwargs.get("extra") or {})
        extra.setdefault("request_id", self.extra.get("request_id"))
        extra.setdefault("rhc_id", self.extra.get("rhc_id"))
        kwargs["extra"] = extra
        return msg, kwargs


def request_logger(request_id: str, rhc_id: str) -> RequestLoggerAdapter:
    return RequestLoggerAdapter(logging.getLogger("rhcframe.rhc"), {"request_id": request_id, "rhc_id": rhc_id})
