"""Access store interface. Every status change writes the record and its event together."""

from __future__ import annotations

from abc import ABC, abstractmethod

from ...session.models import UserIdentity
from .models import AccessEvent, AccessRecord, AccessStatus


class AccessStore(ABC):
    async def open(self) -> None:
        """Called once in the lifespan startup."""

    async def close(self) -> None:
        """Called once in the lifespan shutdown."""

    @abstractmethod
    async def get(self, user_key: str) -> AccessRecord | None: ...

    @abstractmethod
    async def create_request(self, identity: UserIdentity) -> AccessRecord: ...

    @abstractmethod
    async def approve_from_config(self, identity: UserIdentity) -> AccessRecord: ...

    @abstractmethod
    async def set_status(self, user_key: str, status: AccessStatus, actor: str, note: str | None) -> AccessRecord: ...

    @abstractmethod
    async def update_profile(self, user_key: str, email: str | None, name: str | None) -> None: ...

    @abstractmethod
    async def touch_login(self, user_key: str) -> None: ...

    @abstractmethod
    async def list(self, status: AccessStatus | None = None) -> list[AccessRecord]: ...

    @abstractmethod
    async def count(self, status: AccessStatus) -> int: ...

    @abstractmethod
    async def events(self, user_key: str) -> list[AccessEvent]: ...
