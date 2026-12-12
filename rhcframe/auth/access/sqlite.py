"""SQLite access store (default): tables ``access_records`` and ``access_events``."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from ...session.models import UserIdentity, utcnow
from ...storage.sqlite import SQLiteDatabase
from .models import ACTION_FOR_STATUS, AccessEvent, AccessRecord, AccessStatus
from .store import AccessStore

_COLUMNS = ("user_key, provider, subject, email, name, status, requested_at, decided_at, decided_by, note, "
            "last_login_at")


def _epoch(dt: datetime | None) -> int | None:
    return int(dt.timestamp()) if dt is not None else None


def _dt(value: int | None) -> datetime | None:
    return datetime.fromtimestamp(value, timezone.utc) if value is not None else None


def _record(row: sqlite3.Row) -> AccessRecord:
    return AccessRecord(
        user_key=row["user_key"], provider=row["provider"], subject=row["subject"], email=row["email"],
        name=row["name"], status=AccessStatus(row["status"]), requested_at=_dt(row["requested_at"]),
        decided_at=_dt(row["decided_at"]), decided_by=row["decided_by"], note=row["note"],
        last_login_at=_dt(row["last_login_at"]),
    )


def _get(conn: sqlite3.Connection, user_key: str) -> AccessRecord | None:
    row = conn.execute(f"SELECT {_COLUMNS} FROM access_records WHERE user_key = ?", (user_key,)).fetchone()
    return _record(row) if row else None


def _event(conn, user_key, action, from_status, to_status, actor, note, at) -> None:
    conn.execute(
        "INSERT INTO access_events (user_key, action, from_status, to_status, actor, note, at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (user_key, action, from_status.value if from_status else None, to_status.value, actor, note, _epoch(at)),
    )


class SQLiteAccessStore(AccessStore):
    def __init__(self, db: SQLiteDatabase, settings: dict | None = None) -> None:
        self.db = db

    async def open(self) -> None:
        await self.db.open()

    async def close(self) -> None:
        await self.db.close()

    async def get(self, user_key: str) -> AccessRecord | None:
        return await self.db.call(_get, user_key)

    async def create_request(self, identity: UserIdentity) -> AccessRecord:
        def run(conn):
            now = utcnow()
            conn.execute(
                "INSERT INTO access_records (user_key, provider, subject, email, name, status, requested_at) "
                "VALUES (?, ?, ?, ?, ?, 'pending', ?)",
                (identity.key, identity.provider, identity.subject, identity.email, identity.name, _epoch(now)),
            )
            _event(conn, identity.key, "request", None, AccessStatus.PENDING, identity.key, None, now)
            return _get(conn, identity.key)

        return await self.db.transaction(run)

    async def approve_from_config(self, identity: UserIdentity) -> AccessRecord:
        def run(conn):
            now = utcnow()
            existing = _get(conn, identity.key)
            if existing is not None and existing.status == AccessStatus.APPROVED:
                return existing
            if existing is None:
                conn.execute(
                    "INSERT INTO access_records (user_key, provider, subject, email, name, status, requested_at, "
                    "decided_at, decided_by) VALUES (?, ?, ?, ?, ?, 'approved', ?, ?, 'config')",
                    (identity.key, identity.provider, identity.subject, identity.email, identity.name,
                     _epoch(now), _epoch(now)),
                )
            else:
                conn.execute(
                    "UPDATE access_records SET status = 'approved', decided_at = ?, decided_by = 'config', "
                    "note = NULL WHERE user_key = ?",
                    (_epoch(now), identity.key),
                )
            _event(conn, identity.key, "config_approve", existing.status if existing else None,
                   AccessStatus.APPROVED, "config", None, now)
            return _get(conn, identity.key)

        return await self.db.transaction(run)

    async def set_status(self, user_key, status, actor, note) -> AccessRecord:
        def run(conn):
            now = utcnow()
            existing = _get(conn, user_key)
            if existing is None:
                raise KeyError(user_key)
            conn.execute(
                "UPDATE access_records SET status = ?, decided_at = ?, decided_by = ?, note = ? WHERE user_key = ?",
                (status.value, _epoch(now), actor, note, user_key),
            )
            _event(conn, user_key, ACTION_FOR_STATUS[status], existing.status, status, actor, note, now)
            return _get(conn, user_key)

        return await self.db.transaction(run)

    async def update_profile(self, user_key, email, name) -> None:
        await self.db.call(lambda conn: conn.execute(
            "UPDATE access_records SET email = ?, name = ? WHERE user_key = ?", (email, name, user_key)))

    async def touch_login(self, user_key) -> None:
        await self.db.call(lambda conn: conn.execute(
            "UPDATE access_records SET last_login_at = ? WHERE user_key = ?", (_epoch(utcnow()), user_key)))

    async def list(self, status=None) -> list[AccessRecord]:
        def run(conn):
            if status is None:
                rows = conn.execute(f"SELECT {_COLUMNS} FROM access_records ORDER BY requested_at").fetchall()
            else:
                rows = conn.execute(f"SELECT {_COLUMNS} FROM access_records WHERE status = ? ORDER BY requested_at",
                                    (AccessStatus(status).value,)).fetchall()
            return [_record(r) for r in rows]

        return await self.db.call(run)

    async def count(self, status) -> int:
        return await self.db.call(lambda conn: conn.execute(
            "SELECT COUNT(*) FROM access_records WHERE status = ?", (AccessStatus(status).value,)).fetchone()[0])

    async def events(self, user_key) -> list[AccessEvent]:
        def run(conn):
            rows = conn.execute(
                "SELECT user_key, action, from_status, to_status, actor, note, at FROM access_events "
                "WHERE user_key = ? ORDER BY id", (user_key,)).fetchall()
            return [AccessEvent(user_key=r["user_key"], action=r["action"],
                                from_status=AccessStatus(r["from_status"]) if r["from_status"] else None,
                                to_status=AccessStatus(r["to_status"]), actor=r["actor"], note=r["note"],
                                at=_dt(r["at"])) for r in rows]

        return await self.db.call(run)
