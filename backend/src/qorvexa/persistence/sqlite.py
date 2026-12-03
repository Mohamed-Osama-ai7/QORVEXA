"""One way to open SQLite and one way to write to it.

Every connection: WAL journal, ``synchronous=FULL`` (a committed transaction survives power loss,
not just a process crash), foreign keys on, and a bounded wait for locks. Every write goes through
``transaction``: ``BEGIN IMMEDIATE`` takes the write lock up front, so a read-then-write inside it
cannot be invalidated by another writer, and it either commits whole or not at all.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

log = logging.getLogger("qorvexa.persistence")

DEFAULT_BUSY_TIMEOUT_MS: Final = 10_000
SLOW_LOCK_SECONDS: Final = 0.5


class DatabaseBusyError(RuntimeError):
    """The write lock was not obtained within the busy timeout. Nothing was written."""

    code = "DATABASE_BUSY"


@dataclass(frozen=True)
class ContentionSnapshot:
    transactions: int
    slow_lock_waits: int
    busy_failures: int
    max_lock_wait_seconds: float


class _Contention:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._transactions = self._slow = self._busy = 0
        self._max = 0.0

    def waited(self, seconds: float) -> None:
        with self._lock:
            self._transactions += 1
            self._max = max(self._max, seconds)
            if seconds >= SLOW_LOCK_SECONDS:
                self._slow += 1

    def failed(self) -> None:
        with self._lock:
            self._busy += 1

    def snapshot(self) -> ContentionSnapshot:
        with self._lock:
            return ContentionSnapshot(self._transactions, self._slow, self._busy, self._max)


contention: Final = _Contention()  # process-wide counters, no data content


def is_busy(error: sqlite3.OperationalError) -> bool:
    text = str(error).lower()
    return "locked" in text or "busy" in text


def connect(
    path: str | Path, *, busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS
) -> sqlite3.Connection:
    """An autocommit connection with the durability settings applied. The caller closes it."""
    connection = sqlite3.connect(str(path), timeout=busy_timeout_ms / 1000, isolation_level=None)
    try:
        connection.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA foreign_keys=ON")
    except BaseException:
        connection.close()
        raise
    return connection


@contextmanager
def transaction(
    path: str | Path, *, busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS
) -> Iterator[sqlite3.Connection]:
    """One atomic unit of work: commits when the block succeeds, otherwise leaves no trace."""
    with closing(connect(path, busy_timeout_ms=busy_timeout_ms)) as connection:
        started = time.monotonic()
        try:
            connection.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if not is_busy(exc):
                raise
            contention.failed()
            log.error("sqlite write lock timeout database=%s", Path(path).name)
            raise DatabaseBusyError("the database is busy; nothing was written") from exc
        waited = time.monotonic() - started
        contention.waited(waited)
        if waited >= SLOW_LOCK_SECONDS:
            log.warning(
                "slow sqlite write lock database=%s wait_seconds=%.3f", Path(path).name, waited
            )
        try:
            yield connection
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise


def integrity_errors(path: str | Path) -> list[str]:
    """SQLite's own structural check, opened read-only. Empty means no problem found."""
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            rows = [r[0] for r in connection.execute("PRAGMA integrity_check").fetchall()]
    except sqlite3.DatabaseError as exc:
        return [f"unreadable: {type(exc).__name__}"]
    return [] if rows == ["ok"] else rows[:10]
