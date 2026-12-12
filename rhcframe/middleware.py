"""Request ID and per-request summary logging, outermost ASGI layer (section 9.1)."""

from __future__ import annotations

import json
import logging
import re
import time
import uuid

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .logging import request_id_var, rhc_id_var

logger = logging.getLogger("rhcframe.request")

REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9-]{8,64}$")
HEADER = "X-Request-ID"


class RequestIdMiddleware:
    """Takes a valid X-Request-ID or makes a UUID4, echoes it, and writes one log line per request.

    The logged path never includes the query string. It raises nothing: if anything below fails
    before a response starts, it answers 500 with the request ID in the header and body.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = None
        for name, value in scope.get("headers", []):
            if name == b"x-request-id":
                incoming = value.decode("latin-1")
                break
        request_id = incoming if incoming and REQUEST_ID_PATTERN.match(incoming) else str(uuid.uuid4())
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status = 500
        response_started = False

        async def send_wrapper(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = int(message["status"])
                MutableHeaders(scope=message)[HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            logger.exception("unhandled exception outside the dispatcher")
            if not response_started:
                status = 500
                body = json.dumps({"error": {"code": "internal_error", "message": "Internal server error",
                                             "request_id": request_id, "details": []}}).encode()
                await send({"type": "http.response.start", "status": 500, "headers": [
                    (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                    (HEADER.lower().encode(), request_id.encode()), (b"cache-control", b"no-store")]})
                await send({"type": "http.response.body", "body": body})
        finally:
            logger.info("request", extra={"fields": {
                "request_id": request_id,
                "rhc_id": state.get("rhc_id"),
                "method": scope.get("method"),
                "path": scope.get("path"),  # never the query string
                "status": status,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                "user_key": state.get("user_key"),
                "generation": state.get("generation"),
            }})
            request_id_var.reset(token)
            rhc_id_var.set(None)
