"""One SQLite connection on one dedicated worker thread, with migrations (section 7.3).

Shared by the session store and the access store. Calls never block the event loop and
never overlap, because the executor has exactly one thread.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, TypeVar

T = TypeVar("T")

MIGRATIONS: list[str] = [
    # schema version 1
    """
    CREATE TABLE sessions (
      id_hash    TEXT PRIMARY KEY,
      user_key   TEXT,
      payload    TEXT NOT NULL,
      expires_at INTEGER NOT NULL
    ) WITHOUT ROWID;
    CREATE INDEX sessions_user_key ON sessions(user_key);
    CREATE INDEX sessions_expires_at ON sessions(expires_at);

    CREATE TABLE access_records (
      user_key      TEXT PRIMARY KEY,
      provider      TEXT NOT NULL,
      subject       TEXT NOT NULL,
      email         TEXT,
      name          TEXT,
      status        TEXT NOT NULL CHECK (status IN ('pending','approved','rejected','revoked')),
      requested_at  INTEGER NOT NULL,
      decided_at    INTEGER,
      decided_by    TEXT,
      note          TEXT,
      last_login_at INTEGER
    ) WITHOUT ROWID;
    CREATE INDEX access_records_status ON access_records(status);

    CREATE TABLE access_events (
      id          INTEGER PRIMARY KEY AUTOINCREMENT,
      user_key    TEXT NOT NULL,
      action      TEXT NOT NULL,
      from_status TEXT,
      to_status   TEXT NOT NULL,
      actor       TEXT NOT NULL,
      note        TEXT,
      at          INTEGER NOT NULL
    );
    CREATE INDEX access_events_user_key ON access_events(user_key);
    """,
]

DB_FILENAME = "framework.db"


def ensure_data_dir(data_dir: Path) -> None:
    """Create ``data_dir`` with mode 0700 if it does not exist."""
    if not data_dir.exists():
        data_dir.mkdir(parents=True, mode=0o700)


class SQLiteDatabase:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._conn: sqlite3.Connection | None = None
        self._executor: ThreadPoolExecutor | None = None
        self._users = 0

    @property
    def is_open(self) -> bool:
        return self._conn is not None

    async def open(self) -> None:
        """Open once; later calls only count users so that close() happens after the last one."""
        self._users += 1
        if self._conn is not None:
            return
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rhc-sqlite")
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(self._executor, self._open_sync)

    def _open_sync(self) -> None:
        ensure_data_dir(self.path.parent)
        if not self.path.exists():
            fd = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
            os.close(fd)
        conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        for index, script in enumerate(MIGRATIONS[version:], start=version + 1):
            conn.execute("BEGIN")
            try:
                for statement in _split_sql(script):
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version = {index}")
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                conn.close()
                raise
        self._conn = conn

    async def close(self) -> None:
        self._users = max(0, self._users - 1)
        if self._users or self._conn is None:
            return
        conn, executor = self._conn, self._executor
        self._conn = None
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(executor, conn.close)
        executor.shutdown(wait=True)
        self._executor = None

    async def call(self, fn: Callable[..., T], *args: Any) -> T:
        """Run ``fn(connection, *args)`` on the database thread."""
        if self._conn is None or self._executor is None:
            raise RuntimeError("database is not open")
        conn = self._conn
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._executor, lambda: fn(conn, *args))

    async def transaction(self, fn: Callable[..., T], *args: Any) -> T:
        """Run ``fn(connection, *args)`` inside BEGIN IMMEDIATE ... COMMIT on the database thread."""

        def run(conn: sqlite3.Connection) -> T:
            conn.execute("BEGIN IMMEDIATE")
            try:
                result = fn(conn, *args)
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
            return result

        return await self.call(run)

    async def ping(self) -> bool:
        return await self.call(lambda conn: conn.execute("SELECT 1").fetchone()[0] == 1)


def _split_sql(script: str) -> list[str]:
    return [s.strip() for s in script.split(";") if s.strip()]
