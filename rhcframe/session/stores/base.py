"""Session store interface (section 7.3). The store sees only JSON strings and hashed keys."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime


class SessionStore(ABC):
    async def open(self) -> None:
        """Called once in the lifespan startup."""

    async def close(self) -> None:
        """Called once in the lifespan shutdown."""

    @abstractmethod
    async def load(self, key: str) -> str | None: ...

    @abstractmethod
    async def create(self, key: str, payload: str, user_key: str | None, expires_at: datetime) -> None: ...

    @abstractmethod
    async def update(self, key: str, payload: str, user_key: str | None, expires_at: datetime) -> bool:
        """False when no such row exists; an update never creates a row."""

    @abstractmethod
    async def delete(self, key: str) -> None: ...

    @abstractmethod
    async def delete_for_user(self, user_key: str) -> int: ...

    @abstractmethod
    async def purge_expired(self, now: datetime) -> int: ...
