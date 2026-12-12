"""Immutable RHC registry, one per generation (section 6.5)."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Iterator, Literal, Mapping
from urllib.parse import urlencode

from ..config.models import Access, RHCConfig
from ..errors import NotFound, UnknownRHC
from .base import BaseRHC


@dataclass(frozen=True, slots=True)
class RegistryEntry:
    rhc_id: str
    rhc: BaseRHC
    kind: Literal["api", "page"]  # "page" when the class derives from HtmlRHC
    methods: frozenset[str]  # resolved: entry, file default, or default by kind
    access: Access  # resolved: entry, file default, or auth.default_access
    timeout_seconds: float
    builtin: bool
    config: RHCConfig | None  # None for built-ins
    fingerprint: str = ""  # config + source digest, used to report changed IDs on reload


def build_url(prefix: str, rhc_id: str, query: Mapping[str, Any]) -> str:
    url = f"{prefix}/{rhc_id}"
    params = {k: v for k, v in query.items() if v is not None}
    if params:
        url += "?" + urlencode(params, doseq=True)
    return url


class RHCRegistry:
    def __init__(self, generation: int, entries: Mapping[str, RegistryEntry], prefix: str = "/rhc") -> None:
        self.generation = generation
        self.entries: Mapping[str, RegistryEntry] = MappingProxyType(dict(entries))
        self.prefix = prefix
        self._in_flight = 0
        self._idle = asyncio.Event()
        self._idle.set()
        self._openapi: dict[str, Any] | None = None

    def get(self, rhc_id: str) -> RegistryEntry:
        try:
            return self.entries[rhc_id]
        except KeyError:
            raise NotFound(f"No request handler named {rhc_id!r}") from None

    def __contains__(self, rhc_id: str) -> bool:
        return rhc_id in self.entries

    def url_for(self, rhc_id: str, **query: Any) -> str:
        if rhc_id not in self.entries:
            raise UnknownRHC(f"url_for: unknown RHC id {rhc_id!r}")
        return build_url(self.prefix, rhc_id, query)

    def user_entries(self) -> list[RegistryEntry]:
        return [e for e in self.entries.values() if not e.builtin]

    @property
    def in_flight(self) -> int:
        return self._in_flight

    @contextmanager
    def track_request(self) -> Iterator[None]:
        self._in_flight += 1
        self._idle.clear()
        try:
            yield
        finally:
            self._in_flight -= 1
            if self._in_flight == 0:
                self._idle.set()

    async def wait_idle(self, timeout: float) -> bool:
        if self._in_flight == 0:
            return True
        try:
            async with asyncio.timeout(timeout):
                await self._idle.wait()
            return True
        except TimeoutError:
            return False

    def openapi(self, title: str) -> dict[str, Any]:
        if self._openapi is None:
            from .openapi import build_openapi

            self._openapi = build_openapi(self, title)
        return self._openapi
