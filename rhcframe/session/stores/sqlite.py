"""SQLite session store (default): table ``sessions`` in ``var/framework.db``."""

from __future__ import annotations

from datetime import datetime

from ...storage.sqlite import SQLiteDatabase
from .base import SessionStore


def _epoch(dt: datetime) -> int:
    return int(dt.timestamp())


class SQLiteSessionStore(SessionStore):
    def __init__(self, db: SQLiteDatabase, settings: dict | None = None) -> None:
        self.db = db

    async def open(self) -> None:
        await self.db.open()

    async def close(self) -> None:
        await self.db.close()

    async def load(self, key: str) -> str | None:
        def run(conn):
            row = conn.execute("SELECT payload FROM sessions WHERE id_hash = ?", (key,)).fetchone()
            return row[0] if row else None

        return await self.db.call(run)

    async def create(self, key, payload, user_key, expires_at) -> None:
        await self.db.call(
            lambda conn: conn.execute(
                "INSERT OR REPLACE INTO sessions (id_hash, user_key, payload, expires_at) VALUES (?, ?, ?, ?)",
                (key, user_key, payload, _epoch(expires_at)),
            )
        )

    async def update(self, key, payload, user_key, expires_at) -> bool:
        def run(conn):
            cur = conn.execute(
                "UPDATE sessions SET payload = ?, user_key = ?, expires_at = ? WHERE id_hash = ?",
                (payload, user_key, _epoch(expires_at), key),
            )
            return cur.rowcount > 0

        return await self.db.call(run)

    async def delete(self, key: str) -> None:
        await self.db.call(lambda conn: conn.execute("DELETE FROM sessions WHERE id_hash = ?", (key,)))

    async def delete_for_user(self, user_key: str) -> int:
        return await self.db.call(
            lambda conn: conn.execute("DELETE FROM sessions WHERE user_key = ?", (user_key,)).rowcount
        )

    async def purge_expired(self, now: datetime) -> int:
        return await self.db.call(
            lambda conn: conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (_epoch(now),)).rowcount
        )
