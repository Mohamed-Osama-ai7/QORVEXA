"""Durable execution records: only verified deliverable states carry a result; history is immutable.

Runs are real (gated engines over real HiGHS from test_sf_execution): a delivered record holds
a genuinely verified ``SolverRuntimeResult``.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from qorvexa.contracts.solver_execution import (
    CancelToken,
    ExecutionState,
    SolverExecutionRecord,
)
from qorvexa.contracts.solver_runtime import SolverTermination
from qorvexa.industrial.governance.execution_store import (
    COMPONENT,
    ExecutionStoreError,
    SolverExecutionStore,
)
from qorvexa.persistence.schema import versions
from qorvexa.solver_fabric.adaptive_orchestrator import AdaptiveOrchestrator, Budget
from qorvexa.solver_fabric.execution import SolverAdmission
from qorvexa.solver_fabric.execution_record import execution_record
from qorvexa.solver_fabric.worker_contract import WorkerResponse, WorkerStatus
from tests.test_sf_adaptive import fake_registry, orch
from tests.test_sf_execution import Gated, single, spec_json


@pytest.fixture
def store(tmp_path: Path) -> SolverExecutionStore:
    return SolverExecutionStore(tmp_path / "exec.db")


def delivered_record(job: str = "j1") -> SolverExecutionRecord:
    out = single(Gated(), cancellable=False).solve_json(spec_json(), job)
    rec = execution_record(out, job, 30.0)
    assert rec.delivered, rec
    return rec


class TestRecordInvariants:
    def test_a_delivered_run_carries_its_verified_result(self) -> None:
        rec = delivered_record()
        assert rec.state in (ExecutionState.FEASIBLE, ExecutionState.OPTIMAL)
        assert rec.result_json and rec.result_sha256 and rec.model_sha256
        assert rec.result() is not None and rec.engine == "Gated"
        assert rec.attempts and rec.attempts[0].engine == "Gated"

    def test_cancelled_before_start_is_recorded_without_a_result(self) -> None:
        tok = CancelToken()
        tok.cancel("x")
        out = single(Gated(), cancellable=False).solve_json(spec_json(), "c1", cancel=tok)
        rec = execution_record(out, "c1", 30.0)
        assert rec.state is ExecutionState.CANCELLED
        assert not rec.delivered and rec.result_json is None
        assert rec.termination_cause == "CANCELLED"

    def test_cancel_winning_at_delivery_keeps_the_audit_trail_but_no_result(self) -> None:
        class CancelAtDelivery(AdaptiveOrchestrator):
            def _finish(self, *a: Any, **kw: Any) -> Any:
                kw["token"].cancel("at delivery")
                return super()._finish(*a, **kw)

        reg = fake_registry([("Gated", Gated(), 5, False)])
        racing = CancelAtDelivery(reg, None, orch("Gated", registry=reg).config)
        out = racing.solve_json(spec_json(), "c2", cancel=CancelToken())
        rec = execution_record(out, "c2", 30.0)
        assert rec.state is ExecutionState.CANCELLED and not rec.delivered
        assert rec.result_json is None and len(rec.attempts) == 1  # it ran; nothing is delivered

    def test_a_late_result_is_recorded_as_discarded_with_no_result(self) -> None:
        eng = Gated(delay=1.3)
        out = single(eng, cancellable=False, budget=Budget(0.5, 1, 0.0)).solve_json(
            spec_json(), "late"
        )
        rec = execution_record(out, "late", 0.5)
        assert rec.state is ExecutionState.TIME_LIMIT and not rec.delivered
        assert rec.result_json is None and rec.discarded == ("Gated:LATE",)

    def test_an_admission_rejection_is_recorded_as_resource_limit(self) -> None:
        adm = SolverAdmission(1, 0)
        assert adm.acquire()  # capacity already used
        reg = fake_registry([("Gated", Gated(), 5, False)])
        o = AdaptiveOrchestrator(reg, None, orch("Gated", registry=reg).config, adm)
        rec = execution_record(o.solve_json(spec_json(), "full"), "full", 30.0)
        assert rec.state is ExecutionState.RESOURCE_LIMIT and not rec.delivered
        assert rec.stop_reason == "ADMISSION_REJECTED"

    def test_a_verified_incumbent_at_time_limit_is_delivered_as_feasible(self) -> None:
        def as_time_limit(resp: WorkerResponse) -> WorkerResponse:
            return resp.model_copy(
                update={
                    "status": WorkerStatus.TIMED_OUT,
                    "termination": SolverTermination.TIME_LIMIT,
                }
            )

        out = single(Gated(transform=as_time_limit), cancellable=False).solve_json(
            spec_json(), "inc"
        )
        rec = execution_record(out, "inc", 30.0)
        assert rec.state is ExecutionState.FEASIBLE and rec.delivered and rec.result_json

    @pytest.mark.parametrize(
        "bad",
        [
            {"state": ExecutionState.CANCELLED},  # a result on a cancelled run
            {"state": ExecutionState.TIME_LIMIT},
            {"state": ExecutionState.ERROR},
            {"delivered": False},  # a result on an undelivered run
            {"result_sha256": "0" * 64},  # hash does not match
            {"model_sha256": None},  # not bound to a model
            {"result_json": '{"not": "a result"}'},
        ],
    )
    def test_a_result_cannot_be_attached_unless_it_is_a_verified_delivered_state(
        self, bad: dict[str, Any]
    ) -> None:
        good = delivered_record().model_dump()
        with pytest.raises(ValidationError):
            SolverExecutionRecord(**{**good, **bad})

    @pytest.mark.parametrize(
        "bad",
        [
            {"delivered": True, "result_json": None, "result_sha256": None},
            {"state": ExecutionState.CANCELLED, "delivered": True},
            {"result_sha256": "a" * 64},
        ],
    )
    def test_inconsistent_undelivered_records_are_refused(self, bad: dict[str, Any]) -> None:
        base = {
            "job_id": "x",
            "state": ExecutionState.TIME_LIMIT,
            "stop_reason": "BUDGET_EXHAUSTED",
            "elapsed_seconds": 1.0,
            "budget_seconds": 1.0,
        }
        SolverExecutionRecord(**base)  # the plain audit record is fine
        with pytest.raises(ValidationError):
            SolverExecutionRecord(**{**base, **bad})


class TestStore:
    def test_round_trip_survives_a_restart(self, tmp_path: Path) -> None:
        path = tmp_path / "restart.db"
        rec = delivered_record("r1")
        assert SolverExecutionStore(path).append(rec) is True
        reopened = SolverExecutionStore(path)  # a new process would do exactly this
        assert reopened.get("r1") == rec
        assert reopened.delivered_result("r1") == rec.result()
        assert [r.job_id for r in reopened.for_model(rec.model_sha256 or "")] == ["r1"]
        assert versions(path)[COMPONENT] == 1

    def test_identical_record_is_idempotent_and_a_different_one_conflicts(
        self, store: SolverExecutionStore
    ) -> None:
        rec = delivered_record("i1")
        assert store.append(rec) is True and store.append(rec) is False
        other = rec.model_copy(update={"elapsed_seconds": rec.elapsed_seconds + 1})
        with pytest.raises(ExecutionStoreError) as err:
            store.append(other)
        assert err.value.code == "EXECUTION_CONFLICT"

    def test_cancelled_run_is_stored_but_yields_no_result(
        self, store: SolverExecutionStore
    ) -> None:
        tok = CancelToken()
        tok.cancel("x")
        out = single(Gated(), cancellable=False).solve_json(spec_json(), "k1", cancel=tok)
        store.append(execution_record(out, "k1", 30.0))
        stored = store.get("k1")
        assert stored is not None and stored.state is ExecutionState.CANCELLED
        assert store.delivered_result("k1") is None
        assert store.get("nope") is None and store.delivered_result("nope") is None

    def test_rows_cannot_be_updated_or_deleted(
        self, store: SolverExecutionStore, tmp_path: Path
    ) -> None:
        store.append(delivered_record("a1"))
        conn = sqlite3.connect(tmp_path / "exec.db")
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("UPDATE solver_executions SET state='OPTIMAL'")
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("DELETE FROM solver_executions")
        conn.close()

    def test_a_tampered_row_is_refused_not_trusted(
        self, store: SolverExecutionStore, tmp_path: Path
    ) -> None:
        rec = delivered_record("t1")
        store.append(rec)
        conn = sqlite3.connect(tmp_path / "exec.db")
        conn.execute("DROP TRIGGER solver_executions_no_update")  # an attacker with file access
        body = rec.canonical_json().replace('"elapsed_seconds":', '"elapsed_seconds":9')
        conn.execute("UPDATE solver_executions SET body=?", (body,))
        conn.commit()
        conn.close()
        with pytest.raises(ExecutionStoreError) as err:
            store.get("t1")
        assert err.value.code == "EXECUTION_RECORD_CORRUPT"

    def test_a_state_column_that_disagrees_with_the_body_is_refused(
        self, store: SolverExecutionStore, tmp_path: Path
    ) -> None:
        store.append(delivered_record("t2"))
        conn = sqlite3.connect(tmp_path / "exec.db")
        conn.execute("DROP TRIGGER solver_executions_no_update")
        conn.execute("UPDATE solver_executions SET state='CANCELLED'")
        conn.commit()
        conn.close()
        with pytest.raises(ExecutionStoreError):
            store.get("t2")

    def test_a_body_that_violates_the_invariants_is_refused_on_load(
        self, store: SolverExecutionStore, tmp_path: Path
    ) -> None:
        store.append(delivered_record("t3"))
        conn = sqlite3.connect(tmp_path / "exec.db")
        conn.execute("DROP TRIGGER solver_executions_no_update")
        conn.execute(
            'UPDATE solver_executions SET body=replace(body, \'"state":"FEASIBLE"\', '
            '\'"state":"CANCELLED"\')'
        )
        conn.execute(
            'UPDATE solver_executions SET body=replace(body, \'"state":"OPTIMAL"\', '
            '\'"state":"CANCELLED"\')'
        )
        conn.commit()
        conn.close()
        with pytest.raises(ExecutionStoreError) as err:
            store.get("t3")
        assert err.value.code == "EXECUTION_RECORD_CORRUPT"

    def test_concurrent_recording_of_one_job_has_exactly_one_writer(
        self, store: SolverExecutionStore
    ) -> None:
        rec = delivered_record("cc")
        wins: list[bool] = []
        errors: list[Exception] = []

        def go() -> None:
            try:
                wins.append(store.append(rec))
            except Exception as err:
                errors.append(err)

        threads = [threading.Thread(target=go) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        assert not errors and wins.count(True) == 1 and wins.count(False) == 7

    def test_migration_drift_is_refused(self, tmp_path: Path) -> None:
        from qorvexa.industrial.governance import execution_store as mod
        from qorvexa.persistence.schema import Migration, SchemaError

        path = tmp_path / "drift.db"
        SolverExecutionStore(path)
        changed = (Migration(1, ("CREATE TABLE IF NOT EXISTS other(x INTEGER)",)),)
        with pytest.raises(SchemaError) as err:
            mod.migrate(str(path), mod.COMPONENT, changed)
        assert err.value.code == "SCHEMA_DRIFT"
