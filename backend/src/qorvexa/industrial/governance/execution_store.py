"""Append-only store of ``SolverExecutionRecord`` (component ``solver_execution``).

* One row per job id. Re-recording the identical record is a no-op; a different record for the same
  job is refused (``EXECUTION_CONFLICT``): an execution's history is never rewritten.
* SQLite triggers reject UPDATE and DELETE, so immutability does not depend on callers.
* Every load re-validates the record, recomputes its hash and, if present, re-validates the stored
  solver result; a damaged row is refused (``EXECUTION_RECORD_CORRUPT``), never repaired or trusted.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from qorvexa.contracts.solver_execution import SolverExecutionRecord
from qorvexa.contracts.solver_runtime import SolverRuntimeResult
from qorvexa.persistence.schema import Migration, migrate, utc_timestamp
from qorvexa.persistence.sqlite import DEFAULT_BUSY_TIMEOUT_MS, connect, transaction

COMPONENT = "solver_execution"
MIGRATIONS = (
    Migration(
        1,
        (
            "CREATE TABLE IF NOT EXISTS solver_executions(job_id TEXT PRIMARY KEY, "
            "model_sha256 TEXT, state TEXT NOT NULL, delivered INTEGER NOT NULL, "
            "record_sha256 TEXT NOT NULL, body TEXT NOT NULL, recorded_at TEXT NOT NULL)",
            "CREATE INDEX IF NOT EXISTS solver_executions_model ON solver_executions(model_sha256)",
            "CREATE TRIGGER IF NOT EXISTS solver_executions_no_update BEFORE UPDATE ON "
            "solver_executions BEGIN SELECT RAISE(ABORT, 'solver_executions is append-only'); END",
            "CREATE TRIGGER IF NOT EXISTS solver_executions_no_delete BEFORE DELETE ON "
            "solver_executions BEGIN SELECT RAISE(ABORT, 'solver_executions is append-only'); END",
        ),
    ),
)


class ExecutionStoreError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class SolverExecutionStore:
    def __init__(self, path: str | Path, *, busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS) -> None:
        self._path = str(path)
        self._timeout = busy_timeout_ms
        migrate(self._path, COMPONENT, MIGRATIONS, busy_timeout_ms=busy_timeout_ms)

    def append(self, record: SolverExecutionRecord) -> bool:
        """True if recorded now, False if this identical record already existed."""
        body = record.canonical_json()
        digest = record.record_sha256()
        with transaction(self._path, busy_timeout_ms=self._timeout) as c:
            row = c.execute(
                "SELECT record_sha256 FROM solver_executions WHERE job_id=?", (record.job_id,)
            ).fetchone()
            if row is not None:
                if row[0] == digest:
                    return False
                raise ExecutionStoreError(
                    "EXECUTION_CONFLICT",
                    f"job {record.job_id!r} already has a different execution record",
                )
            c.execute(
                "INSERT INTO solver_executions VALUES(?,?,?,?,?,?,?)",
                (
                    record.job_id,
                    record.model_sha256,
                    record.state.value,
                    int(record.delivered),
                    digest,
                    body,
                    utc_timestamp(),
                ),
            )
        return True

    def get(self, job_id: str) -> SolverExecutionRecord | None:
        with closing(connect(self._path, busy_timeout_ms=self._timeout)) as c:
            row = c.execute(
                "SELECT job_id, record_sha256, body, state, delivered, model_sha256 "
                "FROM solver_executions WHERE job_id=?",
                (job_id,),
            ).fetchone()
        return None if row is None else self._load(row)

    def for_model(self, model_sha256: str) -> list[SolverExecutionRecord]:
        with closing(connect(self._path, busy_timeout_ms=self._timeout)) as c:
            rows = c.execute(
                "SELECT job_id, record_sha256, body, state, delivered, model_sha256 "
                "FROM solver_executions WHERE model_sha256=? ORDER BY recorded_at, job_id",
                (model_sha256,),
            ).fetchall()
        return [self._load(r) for r in rows]

    def delivered_result(self, job_id: str) -> SolverRuntimeResult | None:
        """The verified result of a delivered execution; None for every other outcome."""
        record = self.get(job_id)
        return None if record is None or not record.delivered else record.result()

    @staticmethod
    def _load(row: Any) -> SolverExecutionRecord:
        job_id, digest, body, state, delivered, model = row
        try:
            record = SolverExecutionRecord.model_validate_json(str(body))
        except (ValidationError, ValueError) as err:
            raise ExecutionStoreError("EXECUTION_RECORD_CORRUPT", f"{job_id}: {err}") from err
        if (
            record.job_id != job_id
            or record.record_sha256() != digest
            or record.state.value != state
            or int(record.delivered) != delivered
            or record.model_sha256 != model
        ):
            raise ExecutionStoreError(
                "EXECUTION_RECORD_CORRUPT", f"{job_id}: columns disagree with the record body"
            )
        return record
