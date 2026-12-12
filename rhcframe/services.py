"""Application services (database, API clients) injected into RHCs (section 9.5)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

logger = logging.getLogger("rhcframe.services")

Hook = Callable[[], Awaitable[None]]


@dataclass
class _Registered:
    service: Any
    startup: Hook | None
    shutdown: Hook | None


class ServiceContainer:
    def __init__(self) -> None:
        self._services: dict[str, _Registered] = {}
        self._started: list[str] = []

    def register(self, name: str, service: Any, *, startup: Hook | None = None,
                 shutdown: Hook | None = None) -> None:
        self._services[name] = _Registered(service, startup, shutdown)

    def get(self, name: str) -> Any:
        try:
            return self._services[name].service
        except KeyError:
            raise LookupError(f"no service registered under {name!r}") from None

    def __contains__(self, name: str) -> bool:
        return name in self._services

    def names(self) -> list[str]:
        return list(self._services)

    async def startup(self) -> None:
        for name, reg in self._services.items():
            if reg.startup is not None:
                await reg.startup()
            self._started.append(name)

    async def shutdown(self) -> None:
        for name in reversed(self._started):
            reg = self._services.get(name)
            if reg is not None and reg.shutdown is not None:
                try:
                    await reg.shutdown()
                except Exception:
                    logger.exception("service shutdown failed", extra={"fields": {"service": name}})
        self._started.clear()
