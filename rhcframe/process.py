"""Single-process lock file and the SIGHUP handler (sections 6.7 and 10.4)."""

from __future__ import annotations

import asyncio
import fcntl
import logging
import os
import signal
from pathlib import Path
from typing import Callable

from .storage.sqlite import ensure_data_dir

logger = logging.getLogger("rhcframe.process")

LOCK_FILENAME = "rhcframe.lock"


class LockHeld(RuntimeError):
    pass


class ProcessLock:
    """``fcntl.flock(LOCK_EX | LOCK_NB)`` on ``data_dir/rhcframe.lock``, held until exit; holds the PID."""

    def __init__(self, data_dir: Path) -> None:
        self.path = Path(data_dir) / LOCK_FILENAME
        self._fd: int | None = None

    def acquire(self) -> None:
        ensure_data_dir(self.path.parent)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise LockHeld(
                f"another server process holds the lock file {self.path}; only one process may use this data_dir"
            ) from None
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
        os.fsync(fd)
        self._fd = fd

    def release(self) -> None:
        if self._fd is None:
            return
        try:
            os.ftruncate(self._fd, 0)
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)
            self._fd = None


def read_pid(data_dir: Path) -> int:
    path = Path(data_dir) / LOCK_FILENAME
    try:
        text = path.read_text().strip()
    except OSError:
        raise RuntimeError(f"cannot read {path}; is the server running?") from None
    if not text.isdigit():
        raise RuntimeError(f"{path} holds no PID; is the server running?")
    return int(text)


def install_sighup(callback: Callable[[], None]) -> bool:
    """Make SIGHUP request a reload instead of ending the process. False if it cannot be installed."""
    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGHUP, callback)
        return True
    except (ValueError, RuntimeError, NotImplementedError) as exc:  # not the main thread (e.g. tests)
        logger.warning("SIGHUP handler not installed", extra={"fields": {"reason": str(exc)}})
        return False


def remove_sighup() -> None:
    try:
        asyncio.get_running_loop().remove_signal_handler(signal.SIGHUP)
    except (ValueError, RuntimeError, NotImplementedError):
        pass
