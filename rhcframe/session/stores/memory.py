"""In-memory session store for development and tests. Lost on restart."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .base import SessionStore


@dataclass
class _Row:
    payload: str
    user_key: str | None
    expires_at: datetime


class MemorySessionStore(SessionStore):
    def __init__(self, settings: dict | None = None) -> None:
        self.rows: dict[str, _Row] = {}

    async def load(self, key: str) -> str | None:
        row = self.rows.get(key)
        return row.payload if row else None

    async def create(self, key, payload, user_key, expires_at) -> None:
        self.rows[key] = _Row(payload, user_key, expires_at)

    async def update(self, key, payload, user_key, expires_at) -> bool:
        if key not in self.rows:
            return False
        self.rows[key] = _Row(payload, user_key, expires_at)
        return True

    async def delete(self, key: str) -> None:
        self.rows.pop(key, None)

    async def delete_for_user(self, user_key: str) -> int:
        doomed = [k for k, row in self.rows.items() if row.user_key == user_key]
        for k in doomed:
            del self.rows[k]
        return len(doomed)

    async def purge_expired(self, now: datetime) -> int:
        doomed = [k for k, row in self.rows.items() if row.expires_at <= now]
        for k in doomed:
            del self.rows[k]
        return len(doomed)
