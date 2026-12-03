"""SQLite persistence for governed planning sessions (one database file per tenant).

Everything loaded is re-verified; writes use optimistic heads. Every change goes through a
``GovernanceUnit``, one SQLite transaction in which the change, its audit event (outbox), any
idempotency record and the related evidence are committed together or not at all.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from qorvexa.industrial.decision_intelligence.explanation import DecisionBrief
from qorvexa.industrial.formulation import Entry, FormulationError, Ledger
from qorvexa.industrial.governance.decisions import (
    DecisionError,
    DecisionHistory,
    DecisionRecord,
)
from qorvexa.industrial.tenancy import tenant_database
from qorvexa.persistence import outbox
from qorvexa.persistence.schema import Migration, migrate
from qorvexa.persistence.sqlite import DEFAULT_BUSY_TIMEOUT_MS, connect, transaction

COMPONENT = "governance"

MIGRATIONS = (
    Migration(
        1,
        (
            "CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, title TEXT NOT NULL, "
            "created_by TEXT NOT NULL, created_at TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS ledger_entries(session_id TEXT NOT NULL, "
            "seq INTEGER NOT NULL, body TEXT NOT NULL, recorded_at TEXT NOT NULL, "
            "PRIMARY KEY(session_id, seq))",
            "CREATE TABLE IF NOT EXISTS briefs(session_id TEXT NOT NULL, "
            "brief_sha256 TEXT NOT NULL, formulation_record_sha256 TEXT NOT NULL, "
            "created_by TEXT NOT NULL, created_at TEXT NOT NULL, body TEXT NOT NULL, "
            "PRIMARY KEY(session_id, brief_sha256))",
            "CREATE TABLE IF NOT EXISTS decisions(session_id TEXT NOT NULL, "
            "seq INTEGER NOT NULL, body TEXT NOT NULL, PRIMARY KEY(session_id, seq))",
        ),
    ),
    Migration(
        2,
        (
            "CREATE TABLE IF NOT EXISTS executions(session_id TEXT NOT NULL, "
            "brief_sha256 TEXT NOT NULL, body TEXT NOT NULL, "
            "PRIMARY KEY(session_id, brief_sha256))",
            "CREATE TABLE IF NOT EXISTS outcomes(session_id TEXT NOT NULL, "
            "seq INTEGER NOT NULL, body TEXT NOT NULL, PRIMARY KEY(session_id, seq))",
        ),
    ),
    Migration(
        3,
        (
            *outbox.STATEMENTS,
            "CREATE TABLE IF NOT EXISTS idempotency(operation TEXT NOT NULL, "
            "session_id TEXT NOT NULL, key TEXT NOT NULL, request_sha256 TEXT NOT NULL, "
            "response TEXT NOT NULL, created_at TEXT NOT NULL, "
            "PRIMARY KEY(operation, session_id, key))",
            "CREATE TABLE IF NOT EXISTS understanding(session_id TEXT NOT NULL, "
            "factory_id TEXT NOT NULL, body TEXT NOT NULL, updated_at TEXT NOT NULL, "
            "PRIMARY KEY(session_id, factory_id))",
        ),
    ),
    # The inputs of a brief (scenario specs, decision config, raw solver results, the business
    # policy in force): what approval needs to verify the brief again. Briefs saved before this
    # version have no row and are therefore not approvable (EVIDENCE_UNAVAILABLE).
    Migration(
        4,
        (
            "CREATE TABLE IF NOT EXISTS brief_evidence(session_id TEXT NOT NULL, "
            "brief_sha256 TEXT NOT NULL, body TEXT NOT NULL, "
            "PRIMARY KEY(session_id, brief_sha256))",
        ),
    ),
)


class StoreError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Remembered:
    request_sha256: str
    response: str


def _require(c: sqlite3.Connection, sid: str) -> None:
    if c.execute("SELECT 1 FROM sessions WHERE id=?", (sid,)).fetchone() is None:
        raise StoreError("UNKNOWN_SESSION", sid)


def _remembered(c: sqlite3.Connection, operation: str, sid: str, key: str) -> Remembered | None:
    row = c.execute(
        "SELECT request_sha256, response FROM idempotency "
        "WHERE operation=? AND session_id=? AND key=?",
        (operation, sid, key),
    ).fetchone()
    return None if row is None else Remembered(row[0], row[1])


class GovernanceUnit:
    """The writes available inside one transaction. Obtain it from ``SqliteStore``."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._c = connection

    def create_session(self, sid: str, title: str, created_by: str, now: str) -> None:
        try:
            self._c.execute("INSERT INTO sessions VALUES(?,?,?,?)", (sid, title, created_by, now))
        except sqlite3.IntegrityError as exc:
            raise StoreError("SESSION_EXISTS", sid) from exc

    def save_ledger(self, sid: str, ledger: Ledger, expected_head: str, now: str) -> None:
        """Append the entries beyond the stored prefix; fails if the stored head moved."""
        _require(self._c, sid)
        row = self._c.execute(
            "SELECT body FROM ledger_entries WHERE session_id=? ORDER BY seq DESC LIMIT 1",
            (sid,),
        ).fetchone()
        stored = Entry.model_validate_json(row[0]).entry_sha256 if row else "0" * 64
        if stored != expected_head:
            raise StoreError("STALE_HEAD", "ledger changed since it was read")
        n = self._c.execute(
            "SELECT COUNT(*) FROM ledger_entries WHERE session_id=?", (sid,)
        ).fetchone()[0]
        for e in ledger.entries[n:]:
            self._c.execute(
                "INSERT INTO ledger_entries VALUES(?,?,?,?)",
                (sid, e.seq, e.model_dump_json(), now),
            )

    def save_brief(
        self, sid: str, brief: DecisionBrief, formulation_sha: str, created_by: str, now: str
    ) -> None:
        _require(self._c, sid)
        self._c.execute(
            "INSERT OR IGNORE INTO briefs VALUES(?,?,?,?,?,?)",
            (sid, brief.brief_sha256, formulation_sha, created_by, now, brief.model_dump_json()),
        )

    def save_brief_evidence(self, sid: str, brief_sha: str, body: str) -> None:
        """Keep the inputs of a brief. The first ones saved stay: an identical brief solved again
        never rewrites what its approval will be verified against."""
        _require(self._c, sid)
        self._c.execute(
            "INSERT OR IGNORE INTO brief_evidence VALUES(?,?,?)", (sid, brief_sha, body)
        )

    def require_ledger_head(self, sid: str, expected_head: str) -> None:
        """Fail, inside this transaction, unless the facts are exactly as they were verified.

        Every ledger write is a ``save_ledger`` in its own immediate transaction, so while this
        unit holds the write lock the head cannot move: what is checked here is what is committed.
        """
        _require(self._c, sid)
        row = self._c.execute(
            "SELECT body FROM ledger_entries WHERE session_id=? ORDER BY seq DESC LIMIT 1",
            (sid,),
        ).fetchone()
        stored = Entry.model_validate_json(row[0]).entry_sha256 if row else "0" * 64
        if stored != expected_head:
            raise StoreError("STALE_HEAD", "the facts changed after this approval was verified")

    def save_executions(self, sid: str, brief_sha: str, body: str) -> None:
        _require(self._c, sid)
        # REPLACE keeps "latest run" last: rowid order is the order of the latest solves
        self._c.execute("INSERT OR REPLACE INTO executions VALUES(?,?,?)", (sid, brief_sha, body))

    def save_history(self, sid: str, history: DecisionHistory, expected_head: str) -> None:
        _require(self._c, sid)
        rows: Sequence[tuple[str]] = self._c.execute(
            "SELECT body FROM decisions WHERE session_id=? ORDER BY seq", (sid,)
        ).fetchall()
        stored = DecisionRecord.model_validate_json(rows[-1][0]).record_sha256 if rows else "0" * 64
        if stored != expected_head:
            raise StoreError("STALE_HEAD", "decision history changed since it was read")
        for r in history.records[len(rows) :]:
            self._c.execute(
                "INSERT INTO decisions VALUES(?,?,?)", (sid, r.seq, r.model_dump_json())
            )

    def append_outcome(self, sid: str, build: Callable[[int], str]) -> str:
        _require(self._c, sid)
        last = self._c.execute(
            "SELECT COALESCE(MAX(seq),0) FROM outcomes WHERE session_id=?", (sid,)
        ).fetchone()[0]
        body = build(last + 1)
        self._c.execute("INSERT INTO outcomes VALUES(?,?,?)", (sid, last + 1, body))
        return body

    def save_understanding(self, sid: str, factory_id: str, body: str, now: str) -> None:
        _require(self._c, sid)
        self._c.execute(
            "INSERT OR REPLACE INTO understanding VALUES(?,?,?,?)", (sid, factory_id, body, now)
        )

    def emit(self, event: outbox.OutboxEvent) -> None:
        outbox.enqueue(self._c, event)

    def remembered(self, operation: str, sid: str, key: str) -> Remembered | None:
        return _remembered(self._c, operation, sid, key)

    def remember(
        self, operation: str, sid: str, key: str, request_sha: str, response: str, now: str
    ) -> None:
        try:
            self._c.execute(
                "INSERT INTO idempotency VALUES(?,?,?,?,?,?)",
                (operation, sid, key, request_sha, response, now),
            )
        except sqlite3.IntegrityError as exc:
            raise StoreError("DUPLICATE_REQUEST", "this request was already applied") from exc


class SqliteStore:
    def __init__(self, path: str | Path, *, busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS) -> None:
        self._path = str(path)
        self._timeout = busy_timeout_ms
        migrate(self._path, COMPONENT, MIGRATIONS, busy_timeout_ms=busy_timeout_ms)
        self._partitions: dict[str, SqliteStore] = {}

    @property
    def path(self) -> Path:
        return Path(self._path)

    @property
    def busy_timeout_ms(self) -> int:
        return self._timeout

    def scoped(self, tenant_id: str) -> SqliteStore:
        """The store holding only ``tenant_id``'s rows ("" = this unscoped store)."""
        if not tenant_id:
            return self
        found = self._partitions.get(tenant_id)
        if found is None:
            found = SqliteStore(
                tenant_database(self._path, tenant_id), busy_timeout_ms=self._timeout
            )
            self._partitions[tenant_id] = found
        return found

    def _conn(self) -> sqlite3.Connection:
        return connect(self._path, busy_timeout_ms=self._timeout)

    @contextmanager
    def unit_of_work(self) -> Iterator[GovernanceUnit]:
        with transaction(self._path, busy_timeout_ms=self._timeout) as connection:
            yield GovernanceUnit(connection)

    # ---- single-change conveniences
    def create_session(self, sid: str, title: str, created_by: str, now: str) -> None:
        with self.unit_of_work() as unit:
            unit.create_session(sid, title, created_by, now)

    def save_ledger(self, sid: str, ledger: Ledger, expected_head: str, now: str) -> None:
        with self.unit_of_work() as unit:
            unit.save_ledger(sid, ledger, expected_head, now)

    def save_brief(
        self, sid: str, brief: DecisionBrief, formulation_sha: str, created_by: str, now: str
    ) -> None:
        with self.unit_of_work() as unit:
            unit.save_brief(sid, brief, formulation_sha, created_by, now)

    def save_history(self, sid: str, history: DecisionHistory, expected_head: str) -> None:
        with self.unit_of_work() as unit:
            unit.save_history(sid, history, expected_head)

    # ---- reads
    def list_sessions(self) -> list[tuple[str, str, str, str]]:
        """(id, title, created_by, created_at) of this partition's sessions, newest first."""
        with closing(self._conn()) as c:
            return c.execute(
                "SELECT id, title, created_by, created_at FROM sessions ORDER BY created_at DESC"
            ).fetchall()

    def load_ledger(self, sid: str) -> Ledger:
        with closing(self._conn()) as c:
            _require(c, sid)
            rows = c.execute(
                "SELECT body FROM ledger_entries WHERE session_id=? ORDER BY seq", (sid,)
            ).fetchall()
        ledger = Ledger(tuple(Entry.model_validate_json(r[0]) for r in rows))
        ledger.verify()  # raises FormulationError(LEDGER_TAMPERED)
        return ledger

    def get_brief(self, sid: str, brief_sha: str) -> tuple[DecisionBrief, str, str]:
        with closing(self._conn()) as c:
            _require(c, sid)
            row = c.execute(
                "SELECT body, formulation_record_sha256, created_by FROM briefs "
                "WHERE session_id=? AND brief_sha256=?",
                (sid, brief_sha),
            ).fetchone()
        if row is None:
            raise StoreError("UNKNOWN_BRIEF", brief_sha)
        return DecisionBrief.model_validate_json(row[0]), row[1], row[2]

    def load_history(self, sid: str) -> DecisionHistory:
        with closing(self._conn()) as c:
            _require(c, sid)
            rows = c.execute(
                "SELECT body FROM decisions WHERE session_id=? ORDER BY seq", (sid,)
            ).fetchall()
        h = DecisionHistory(tuple(DecisionRecord.model_validate_json(r[0]) for r in rows))
        h.verify()
        return h

    def get_brief_evidence(self, sid: str, brief_sha: str) -> str | None:
        with closing(self._conn()) as c:
            _require(c, sid)
            row = c.execute(
                "SELECT body FROM brief_evidence WHERE session_id=? AND brief_sha256=?",
                (sid, brief_sha),
            ).fetchone()
        return None if row is None else str(row[0])

    def latest_executions(self, sid: str) -> tuple[str, str] | None:
        """(brief_sha256, execution evidence JSON) of the most recent decision run."""
        with closing(self._conn()) as c:
            _require(c, sid)
            row = c.execute(
                "SELECT brief_sha256, body FROM executions WHERE session_id=? "
                "ORDER BY rowid DESC LIMIT 1",
                (sid,),
            ).fetchone()
        return None if row is None else (row[0], row[1])

    def load_outcomes(self, sid: str) -> list[str]:
        with closing(self._conn()) as c:
            _require(c, sid)
            rows = c.execute(
                "SELECT body FROM outcomes WHERE session_id=? ORDER BY seq", (sid,)
            ).fetchall()
        return [r[0] for r in rows]

    def load_understanding(self, sid: str, factory_id: str | None = None) -> str | None:
        """The stored understanding of a session (latest factory when none is named)."""
        query = "SELECT body FROM understanding WHERE session_id=?"
        args: tuple[str, ...] = (sid,)
        if factory_id is not None:
            query, args = query + " AND factory_id=?", (sid, factory_id)
        with closing(self._conn()) as c:
            _require(c, sid)
            row = c.execute(query + " ORDER BY rowid DESC LIMIT 1", args).fetchone()
        return None if row is None else str(row[0])

    def remembered(self, operation: str, sid: str, key: str) -> Remembered | None:
        with closing(self._conn()) as c:
            return _remembered(c, operation, sid, key)


__all__ = [
    "COMPONENT",
    "MIGRATIONS",
    "DecisionError",
    "FormulationError",
    "GovernanceUnit",
    "Remembered",
    "SqliteStore",
    "StoreError",
]
