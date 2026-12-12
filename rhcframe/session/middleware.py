"""Pure ASGI session middleware (section 7.4). It raises nothing: failures are logged."""

from __future__ import annotations

import logging

from starlette.datastructures import MutableHeaders
from starlette.requests import cookie_parser
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .manager import SessionManager, SessionState

logger = logging.getLogger("rhcframe.session")


class SessionMiddleware:
    def __init__(self, app: ASGIApp, manager: SessionManager) -> None:
        self.app = app
        self.manager = manager

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        cookie_value = None
        for name, value in scope.get("headers", []):
            if name == b"cookie":
                cookie_value = cookie_parser(value.decode("latin-1")).get(self.manager.cookie_name)
                if cookie_value:
                    break
        try:
            state = await self.manager.load(cookie_value)
        except Exception:
            logger.exception("session load failed; continuing with a new session")
            state = self.manager.fresh_state()
        scope_state = scope.setdefault("state", {})
        state.scope_state = scope_state
        scope_state["rhc_session"] = state
        scope_state["session"] = state.session

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                await self._commit(state, message)
            await send(message)

        await self.app(scope, receive, send_wrapper)

    async def _commit(self, state: SessionState, message: Message) -> None:
        try:
            cookies = await self.manager.commit(state, int(message["status"]))
        except Exception:
            logger.exception("session save failed")
            return
        if cookies:
            headers = MutableHeaders(scope=message)
            for value in cookies:
                headers.append("set-cookie", value)
