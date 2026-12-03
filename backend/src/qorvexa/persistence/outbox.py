"""Transactional outbox: how a change in one database reliably reaches another.

The event is inserted by the **same transaction** as the change it describes, so neither can exist
without the other. Delivery happens afterwards and may be repeated (crash between delivering and
marking), so the receiver must be idempotent on ``event_id``. A failed delivery stays pending with
its attempt count; nothing is ever discarded.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from qorvexa.persistence.schema import utc_timestamp
from qorvexa.persistence.sqlite import DEFAULT_BUSY_TIMEOUT_MS, connect, transaction

log = logging.getLogger("qorvexa.persistence.outbox")

STATEMENTS = (
    "CREATE TABLE IF NOT EXISTS outbox(seq INTEGER PRIMARY KEY AUTOINCREMENT, "
    "event_id TEXT NOT NULL UNIQUE, payload TEXT NOT NULL, created_at TEXT NOT NULL, "
    "attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, delivered_at TEXT)",
    "CREATE INDEX IF NOT EXISTS outbox_pending ON outbox(delivered_at, seq)",
)


@dataclass(frozen=True)
class OutboxEvent:
    event_id: str
    payload: Mapping[str, object]


@dataclass(frozen=True)
class OutboxStatus:
    pending: int
    failing: int  # pending after at least one failed attempt
    oldest_pending_at: str | None
    delivered: int


def enqueue(connection: sqlite3.Connection, event: OutboxEvent) -> None:
    """Must be called inside the transaction that makes the change."""
    if not connection.in_transaction:
        raise RuntimeError("outbox events must be written inside the change's transaction")
    connection.execute(
        "INSERT INTO outbox(event_id, payload, created_at) VALUES(?,?,?)",
        (event.event_id, json.dumps(dict(event.payload), sort_keys=True), utc_timestamp()),
    )


def deliver_pending(
    path: str | Path,
    deliver: Callable[[OutboxEvent], None],
    *,
    limit: int = 100,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
) -> tuple[int, int]:
    """Deliver in order; stop at the first failure so order is kept. Returns (sent, failed)."""
    with closing(connect(path, busy_timeout_ms=busy_timeout_ms)) as connection:
        rows = connection.execute(
            "SELECT event_id, payload FROM outbox WHERE delivered_at IS NULL ORDER BY seq LIMIT ?",
            (limit,),
        ).fetchall()
    sent = 0
    for event_id, payload in rows:
        try:
            deliver(OutboxEvent(event_id, json.loads(payload)))
        except Exception as exc:  # any failure keeps the event pending
            with transaction(path, busy_timeout_ms=busy_timeout_ms) as connection:
                connection.execute(
                    "UPDATE outbox SET attempts=attempts+1, last_error=? WHERE event_id=?",
                    (type(exc).__name__, event_id),  # the type only: messages may carry data
                )
            log.error("outbox delivery failed event_id=%s error=%s", event_id, type(exc).__name__)
            return sent, 1
        with transaction(path, busy_timeout_ms=busy_timeout_ms) as connection:
            connection.execute(
                "UPDATE outbox SET delivered_at=?, attempts=attempts+1, last_error=NULL "
                "WHERE event_id=? AND delivered_at IS NULL",
                (utc_timestamp(), event_id),
            )
        sent += 1
    return sent, 0


def status(path: str | Path, *, busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS) -> OutboxStatus:
    with closing(connect(path, busy_timeout_ms=busy_timeout_ms)) as connection:
        pending, failing, oldest = connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(attempts > 0),0), MIN(created_at) "
            "FROM outbox WHERE delivered_at IS NULL"
        ).fetchone()
        delivered = connection.execute(
            "SELECT COUNT(*) FROM outbox WHERE delivered_at IS NOT NULL"
        ).fetchone()[0]
    return OutboxStatus(int(pending), int(failing), oldest, int(delivered))
