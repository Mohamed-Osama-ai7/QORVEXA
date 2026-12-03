"""Timeout, cancellation and resource governance of the adaptive fabric.

Scripted engines wrap the *real* in-process HiGHS (so a result that is delivered is a genuinely
verified one) and are held at deterministic gates (``threading.Event``). No test depends on a race
that can resolve either way: the only wall-clock dependence is a deadline that is exceeded by a
margin of at least 0.7 s. Real adapters (CP-SAT cooperative cancel, isolated HiGHS hard kill, SCIP
time limit only) are exercised at the end.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from qorvexa.contracts.solver_execution import (
    CancelToken,
    ExecutionState,
    state_of_result,
)
from qorvexa.contracts.solver_runtime import MathOutcome, SolverTermination
from qorvexa.industrial.lot_sizing import PlanStatus
from qorvexa.industrial.lot_sizing.formulation import formulate
from qorvexa.industrial.lot_sizing.solve import solve_lot_sizing
from qorvexa.solver_fabric.adaptive_orchestrator import (
    AdaptiveOrchestrator,
    Budget,
)
from qorvexa.solver_fabric.adaptive_selector import ExecutionMode
from qorvexa.solver_fabric.engine_registry import EngineRegistry
from qorvexa.solver_fabric.execution import SolverAdmission
from qorvexa.solver_fabric.highs_adapter import solve_with_highs
from qorvexa.solver_fabric.worker_contract import (
    LP_AND_MILP,
    WorkerFailure,
    WorkerFailureCode,
    WorkerRequest,
    WorkerResponse,
    WorkerStatus,
)
from tests.test_lot_sizing import capacitated
from tests.test_sf_adaptive import fake_registry, hard_integer_doc, needs_scip, orch


def spec_json() -> str:
    return formulate(capacitated(1), stochastic=False).spec_json


class Gated:
    """Real HiGHS behind a gate. ``cancel`` is cooperative: it releases the gate and the solve
    reports CANCELLED instead of a result. ``transform`` edits the real response (e.g. to look
    like a time-limit stop)."""

    capabilities = LP_AND_MILP

    def __init__(
        self,
        name: str = "Gated",
        *,
        gated: bool = False,
        delay: float = 0.0,
        boom: bool = False,
        transform: Any = None,
    ) -> None:
        self._name = name
        self.entered = threading.Event()
        self.release = threading.Event()
        if not gated:
            self.release.set()
        self.delay, self.boom, self.transform = delay, boom, transform
        self.calls = 0
        self.active = 0
        self.peak = 0
        self.cancel_calls: list[str] = []
        self._cancelled: set[str] = set()
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        return self._name

    def solve(self, request: WorkerRequest) -> WorkerResponse:
        with self._lock:
            self.calls += 1
            self.active += 1
            self.peak = max(self.peak, self.active)
        self.entered.set()
        try:
            assert self.release.wait(20), "test gate was never released"
            if request.request_id in self._cancelled:
                return WorkerResponse(
                    request_id=request.request_id,
                    model_sha256=request.model_sha256,
                    ir_sha256=request.ir_sha256,
                    status=WorkerStatus.FAILED,
                    termination=SolverTermination.INTERRUPTED,
                    raw_solver_status="CANCELLED",
                    solver_name=self._name,
                    failure=WorkerFailure(code=WorkerFailureCode.SOLVER_ERROR, message="cancelled"),
                )
            if self.delay:
                time.sleep(self.delay)
            if self.boom:
                raise RuntimeError("engine blew up")
            resp = solve_with_highs(request)
            return self.transform(resp) if self.transform else resp
        finally:
            with self._lock:
                self.active -= 1

    def cancel(self, request_id: str) -> bool:
        self.cancel_calls.append(request_id)
        self._cancelled.add(request_id)
        self.release.set()
        return True


def run_in_thread(fn: Any) -> tuple[threading.Thread, list[Any]]:
    box: list[Any] = []
    t = threading.Thread(target=lambda: box.append(fn()), daemon=True)
    t.start()
    return t, box


def single(engine: Gated, *, cancellable: bool, **kw: Any) -> AdaptiveOrchestrator:
    reg = fake_registry([(engine.name, engine, 5, cancellable)])
    return orch(engine.name, registry=reg, **kw)


# ============================================================================ token and admission
class TestCancelToken:
    def test_repeated_cancellation_is_idempotent_and_reports_who_won(self) -> None:
        tok = CancelToken()
        assert tok.cancel("first") is True
        assert tok.cancel("second") is False
        assert tok.cancel("third") is False
        assert tok.is_cancelled and tok.reason == "first"

    def test_cancel_after_delivery_is_too_late(self) -> None:
        tok = CancelToken()
        assert tok.seal() is True
        assert tok.cancel() is False
        assert not tok.is_cancelled

    def test_seal_after_cancel_fails(self) -> None:
        tok = CancelToken()
        tok.cancel()
        assert tok.seal() is False

    def test_deadline_helpers(self) -> None:
        past = CancelToken(time.monotonic() - 1)
        assert past.expired() and (past.remaining() or 0) < 0
        assert not CancelToken().expired() and CancelToken().remaining() is None


class TestAdmission:
    def test_capacity_is_enforced_and_released(self) -> None:
        adm = SolverAdmission(2, 0)
        assert adm.acquire() and adm.acquire()
        assert adm.acquire() is False  # exhausted: rejected, never blocked
        adm.release()
        assert adm.acquire() is True
        adm.release()
        adm.release()
        assert adm.running == 0

    def test_queued_waiter_gets_the_slot_when_it_frees(self) -> None:
        adm = SolverAdmission(1, 1)
        assert adm.acquire()
        got: list[bool] = []
        t = threading.Thread(target=lambda: got.append(adm.acquire(5.0)))
        t.start()
        while adm.queued == 0:
            time.sleep(0.005)
        assert adm.acquire(5.0) is False  # the single queue place is taken
        adm.release()
        t.join(5)
        assert got == [True] and adm.running == 1

    def test_queue_wait_is_bounded_by_the_deadline_and_by_cancellation(self) -> None:
        adm = SolverAdmission(1, 1)
        assert adm.acquire()
        t0 = time.perf_counter()
        assert adm.acquire(0.15) is False
        assert time.perf_counter() - t0 < 2.0
        tok = CancelToken()
        threading.Timer(0.1, tok.cancel).start()
        assert adm.acquire(10.0, tok) is False

    def test_slot_context_releases_on_exception(self) -> None:
        adm = SolverAdmission(1, 0)
        with pytest.raises(RuntimeError), adm.slot() as got:
            assert got
            raise RuntimeError("x")
        assert adm.running == 0

    def test_invalid_configuration_is_refused(self) -> None:
        with pytest.raises(ValueError):
            SolverAdmission(0)


# ================================================================================ state mapping
def fake_result(
    outcome: MathOutcome,
    term: SolverTermination,
    meta: dict[str, str] | None = None,
    primal: tuple[float, ...] | None = None,
) -> Any:
    return SimpleNamespace(
        outcome=outcome, solver_termination=term, metadata=meta or {}, primal_solution=primal
    )


class TestStateMapping:
    @pytest.mark.parametrize(
        ("result", "state"),
        [
            (fake_result(MathOutcome.SOLVED, SolverTermination.OPTIMAL), ExecutionState.OPTIMAL),
            (
                fake_result(MathOutcome.INFEASIBLE, SolverTermination.INFEASIBLE),
                ExecutionState.INFEASIBLE,
            ),
            (
                fake_result(MathOutcome.UNBOUNDED, SolverTermination.UNBOUNDED),
                ExecutionState.UNBOUNDED,
            ),
            (
                fake_result(MathOutcome.UNKNOWN, SolverTermination.TIME_LIMIT),
                ExecutionState.TIME_LIMIT,
            ),
            (
                fake_result(MathOutcome.UNKNOWN, SolverTermination.SUPERVISOR_KILLED),
                ExecutionState.TIME_LIMIT,
            ),
            (
                fake_result(MathOutcome.UNKNOWN, SolverTermination.INTERRUPTED),
                ExecutionState.CANCELLED,
            ),
            (
                fake_result(MathOutcome.FAILED, SolverTermination.MEMORY_LIMIT),
                ExecutionState.RESOURCE_LIMIT,
            ),
            (fake_result(MathOutcome.FAILED, SolverTermination.CRASHED), ExecutionState.ERROR),
            (fake_result(MathOutcome.UNKNOWN, SolverTermination.OTHER), ExecutionState.UNKNOWN),
            (None, ExecutionState.ERROR),
        ],
    )
    def test_mapping(self, result: Any, state: ExecutionState) -> None:
        assert state_of_result(result) is state

    def test_a_verified_incumbent_at_time_limit_is_feasible_never_optimal(self) -> None:
        r = fake_result(
            MathOutcome.UNKNOWN,
            SolverTermination.TIME_LIMIT,
            {"incumbent_verification": "VERIFIED_EXACT"},
            (1.0,),
        )
        assert state_of_result(r) is ExecutionState.FEASIBLE

    def test_an_unverified_incumbent_does_not_raise_the_state(self) -> None:
        r = fake_result(
            MathOutcome.UNKNOWN,
            SolverTermination.TIME_LIMIT,
            {"incumbent_verification": "REFUTED"},
            (1.0,),
        )
        assert state_of_result(r) is ExecutionState.TIME_LIMIT


# ===================================================================== orchestrator governance
class TestBeforeStart:
    def test_cancellation_before_dispatch_never_reaches_the_engine(self) -> None:
        eng = Gated()
        tok = CancelToken()
        tok.cancel("before")
        out = single(eng, cancellable=True).solve_json(spec_json(), "c0", cancel=tok)
        assert eng.calls == 0
        assert out.execution_state is ExecutionState.CANCELLED
        assert out.best is None and out.result is None and not out.is_feasible
        assert out.stop_reason.startswith("CANCELLED")

    def test_zero_budget_never_reaches_the_engine(self) -> None:
        eng = Gated()
        out = single(eng, cancellable=False, budget=Budget(0.0, 1)).solve_json(spec_json(), "t0")
        assert eng.calls == 0
        assert out.execution_state is ExecutionState.TIME_LIMIT
        assert out.best is None and out.stop_reason.startswith("DEADLINE_")

    def test_a_deadline_propagated_by_the_caller_shortens_the_budget(self) -> None:
        eng = Gated()
        tok = CancelToken(time.monotonic() - 0.001)  # already expired
        out = single(eng, cancellable=False, budget=Budget(60.0, 1)).solve_json(
            spec_json(), "t1", cancel=tok
        )
        assert eng.calls == 0 and out.execution_state is ExecutionState.TIME_LIMIT


class TestDuringSolve:
    def test_cancellation_during_solving_reaches_a_cancellable_engine(self) -> None:
        eng = Gated(gated=True)
        tok = CancelToken()
        o = single(eng, cancellable=True)
        t, box = run_in_thread(lambda: o.solve_json(spec_json(), "dur", cancel=tok))
        assert eng.entered.wait(20)
        assert tok.cancel("mid-solve") is True
        t.join(20)
        assert not t.is_alive()
        out = box[0]
        assert eng.cancel_calls == ["dur"]
        assert out.execution_state is ExecutionState.CANCELLED
        assert out.best is None and out.result is None

    def test_a_result_finishing_after_cancel_on_a_non_cancellable_engine_is_discarded(self) -> None:
        eng = Gated(gated=True)  # not cancellable: it will finish with a genuine verified result
        tok = CancelToken()
        o = single(eng, cancellable=False)
        t, box = run_in_thread(lambda: o.solve_json(spec_json(), "late", cancel=tok))
        assert eng.entered.wait(20)
        tok.cancel("mid-solve")
        eng.release.set()  # the engine now completes normally
        t.join(30)
        out = box[0]
        assert eng.cancel_calls == []  # nothing to forward to
        assert out.execution_state is ExecutionState.CANCELLED
        assert out.best is None and out.result is None
        assert out.discarded == ("Gated:CANCELLED",)

    def test_cancel_wins_a_race_against_delivery(self) -> None:
        class CancelAtDelivery(AdaptiveOrchestrator):
            def _finish(self, *a: Any, **kw: Any) -> Any:  # cancel lands right before sealing
                kw["token"].cancel("at delivery")
                return super()._finish(*a, **kw)

        eng = Gated()
        reg = fake_registry([("Gated", eng, 5, False)])
        base = orch("Gated", registry=reg)
        racing = CancelAtDelivery(reg, None, base.config)
        out = racing.solve_json(spec_json(), "race", cancel=CancelToken())
        assert eng.calls == 1
        assert out.execution_state is ExecutionState.CANCELLED
        assert out.best is None and out.result is None
        assert len(out.attempts) == 1  # audit trail only; nothing is deliverable

    def test_delivery_wins_a_race_against_cancel(self) -> None:
        eng = Gated()
        tok = CancelToken()
        out = single(eng, cancellable=False).solve_json(spec_json(), "won", cancel=tok)
        assert out.is_feasible and out.best is not None
        assert tok.cancel("too late") is False  # sealed at delivery
        assert not tok.is_cancelled
        assert out.execution_state in (ExecutionState.FEASIBLE, ExecutionState.OPTIMAL)

    def test_repeated_cancel_of_a_cancelled_run_stays_cancelled(self) -> None:
        eng = Gated(gated=True)
        tok = CancelToken()
        o = single(eng, cancellable=True)
        t, box = run_in_thread(lambda: o.solve_json(spec_json(), "rep", cancel=tok))
        assert eng.entered.wait(20)
        results = [tok.cancel() for _ in range(5)]
        t.join(20)
        assert results == [True, False, False, False, False]
        assert box[0].execution_state is ExecutionState.CANCELLED
        assert eng.cancel_calls == ["rep"]  # forwarded exactly once


class TestDeadline:
    def test_a_result_after_the_hard_deadline_is_stale_and_never_adopted(self) -> None:
        eng = Gated(delay=1.3)
        out = single(eng, cancellable=False, budget=Budget(0.5, 1, 0.0)).solve_json(
            spec_json(), "stale"
        )
        assert eng.calls == 1
        assert out.best is None and out.result is None and not out.is_feasible
        assert out.execution_state is ExecutionState.TIME_LIMIT
        assert out.discarded == ("Gated:LATE",)

    def test_verification_time_inside_the_grace_is_still_adopted(self) -> None:
        eng = Gated(delay=0.6)
        out = single(eng, cancellable=False, budget=Budget(0.5, 1, 5.0)).solve_json(
            spec_json(), "grace"
        )
        assert out.is_feasible and out.discarded == ()

    def test_a_verified_incumbent_at_time_limit_is_feasible_not_optimal(self) -> None:
        def as_time_limit(resp: WorkerResponse) -> WorkerResponse:
            assert resp.primal_solution is not None
            return resp.model_copy(
                update={
                    "status": WorkerStatus.TIMED_OUT,
                    "termination": SolverTermination.TIME_LIMIT,
                    "raw_solver_status": "TIME_LIMIT",
                }
            )

        eng = Gated(transform=as_time_limit)
        out = single(eng, cancellable=False).solve_json(spec_json(), "inc")
        assert out.is_feasible and out.execution_state is ExecutionState.FEASIBLE
        meta = out.result.metadata
        assert meta["incumbent_verification"].startswith("VERIFIED")
        assert meta["optimality_independently_verified"] == "false"
        assert out.result.outcome is not MathOutcome.SOLVED

    def test_an_unverified_incumbent_at_time_limit_is_refused(self) -> None:
        def corrupt(resp: WorkerResponse) -> WorkerResponse:
            assert resp.primal_solution is not None
            return resp.model_copy(
                update={
                    "status": WorkerStatus.TIMED_OUT,
                    "termination": SolverTermination.TIME_LIMIT,
                    "primal_solution": tuple(0.0 for _ in resp.primal_solution),
                }
            )

        eng = Gated(transform=corrupt)
        out = single(eng, cancellable=False).solve_json(spec_json(), "bad")
        assert not out.is_feasible and out.objective is None
        assert out.execution_state is not ExecutionState.FEASIBLE
        assert out.result is not None
        assert out.result.metadata.get("incumbent_verification") != "VERIFIED_EXACT"

    def test_a_response_bound_to_another_model_is_refused_as_stale(self) -> None:
        def stale(resp: WorkerResponse) -> WorkerResponse:
            return resp.model_copy(update={"model_sha256": "f" * 64})

        eng = Gated(transform=stale)
        out = single(eng, cancellable=False).solve_json(spec_json(), "hash")
        assert not out.is_feasible and out.execution_state is ExecutionState.ERROR

    def test_time_limit_without_incumbent_reports_time_limit(self) -> None:
        def stopped(resp: WorkerResponse) -> WorkerResponse:
            return resp.model_copy(
                update={
                    "status": WorkerStatus.TIMED_OUT,
                    "termination": SolverTermination.TIME_LIMIT,
                    "primal_solution": None,
                    "objective_value": None,
                    "incumbent_available": False,
                }
            )

        out = single(Gated(transform=stopped), cancellable=False).solve_json(spec_json(), "nl")
        assert not out.is_feasible and out.execution_state is ExecutionState.TIME_LIMIT


class TestResources:
    def test_engine_exception_is_an_error_and_releases_everything(self) -> None:
        adm = SolverAdmission(1, 0)
        eng = Gated(boom=True)
        reg = fake_registry([("Gated", eng, 5, True)])
        base = orch("Gated", registry=reg)
        o = AdaptiveOrchestrator(reg, None, base.config, adm)
        out = o.solve_json(spec_json(), "boom", cancel=CancelToken())
        assert out.execution_state is ExecutionState.ERROR and not out.is_feasible
        assert adm.running == 0
        assert not [t for t in threading.enumerate() if t.name.startswith("cancel-watch")]
        again = o.solve_json(spec_json(), "boom2")  # the slot really was freed
        assert again.stop_reason != "ADMISSION_REJECTED"

    def test_memory_limit_termination_is_a_resource_limit(self) -> None:
        def oom(resp: WorkerResponse) -> WorkerResponse:
            return WorkerResponse(
                request_id=resp.request_id,
                model_sha256=resp.model_sha256,
                ir_sha256=resp.ir_sha256,
                status=WorkerStatus.FAILED,
                termination=SolverTermination.MEMORY_LIMIT,
                solver_name="Gated",
                failure=WorkerFailure(code=WorkerFailureCode.MEMORY_LIMIT, message="oom"),
            )

        out = single(Gated(transform=oom), cancellable=False).solve_json(spec_json(), "oom")
        assert out.execution_state is ExecutionState.RESOURCE_LIMIT and not out.is_feasible

    def test_saturated_admission_rejects_without_touching_the_engine(self) -> None:
        adm = SolverAdmission(1, 0)
        eng = Gated(gated=True)
        reg = fake_registry([("Gated", eng, 5, False)])
        o = AdaptiveOrchestrator(reg, None, orch("Gated", registry=reg).config, adm)
        t, box = run_in_thread(lambda: o.solve_json(spec_json(), "first"))
        assert eng.entered.wait(20)
        rejected = o.solve_json(spec_json(), "second")
        assert rejected.stop_reason == "ADMISSION_REJECTED"
        assert rejected.execution_state is ExecutionState.RESOURCE_LIMIT
        assert rejected.best is None and eng.calls == 1
        eng.release.set()
        t.join(30)
        assert box[0].is_feasible and adm.running == 0
        third = o.solve_json(spec_json(), "third")
        assert third.is_feasible  # capacity returned

    def test_concurrent_solves_never_exceed_the_configured_limit(self) -> None:
        adm = SolverAdmission(2, 8)
        eng = Gated(delay=0.05)
        reg = fake_registry([("Gated", eng, 5, False)])
        o = AdaptiveOrchestrator(reg, None, orch("Gated", registry=reg).config, adm)
        threads = [run_in_thread(lambda i=i: o.solve_json(spec_json(), f"c{i}")) for i in range(6)]
        for t, _ in threads:
            t.join(60)
        outs = [b[0] for _, b in threads]
        assert all(x.is_feasible for x in outs)
        assert eng.peak <= 2 and adm.peak_running <= 2 and adm.running == 0

    def test_queued_job_that_is_cancelled_while_waiting_never_runs(self) -> None:
        adm = SolverAdmission(1, 1)
        eng = Gated(gated=True)
        reg = fake_registry([("Gated", eng, 5, False)])
        o = AdaptiveOrchestrator(reg, None, orch("Gated", registry=reg).config, adm)
        t1, _b1 = run_in_thread(lambda: o.solve_json(spec_json(), "holder"))
        assert eng.entered.wait(20)
        tok = CancelToken()
        t2, b2 = run_in_thread(lambda: o.solve_json(spec_json(), "waiter", cancel=tok))
        while adm.queued == 0:
            time.sleep(0.005)
        tok.cancel("while queued")
        t2.join(20)
        assert b2[0].execution_state is ExecutionState.CANCELLED and eng.calls == 1
        eng.release.set()
        t1.join(30)
        assert adm.running == 0 and adm.queued == 0


class TestPortfolio:
    def test_cancel_returns_promptly_even_if_one_engine_cannot_stop(self) -> None:
        coop, stuck = Gated("Coop", gated=True), Gated("Stuck", gated=True)
        reg = fake_registry([("Coop", coop, 5, True), ("Stuck", stuck, 6, False)])
        o = orch(
            None,
            registry=reg,
            mode=ExecutionMode.PARALLEL_PORTFOLIO,
            portfolio_size=2,
            budget=Budget(60.0, 2),
        )
        tok = CancelToken()
        t0 = time.perf_counter()
        t, box = run_in_thread(lambda: o.solve_json(spec_json(), "pf", cancel=tok))
        assert coop.entered.wait(20) and stuck.entered.wait(20)
        tok.cancel("portfolio")
        t.join(10)
        elapsed = time.perf_counter() - t0
        out = box[0]
        assert not t.is_alive() and elapsed < 10  # not blocked behind the engine that cannot stop
        assert out.execution_state is ExecutionState.CANCELLED and out.best is None
        assert "Stuck" in out.abandoned  # reported, never silently dropped
        assert coop.cancel_calls and not stuck.cancel_calls
        stuck.release.set()  # let the abandoned thread finish; its result must go nowhere
        time.sleep(0.5)
        assert out.best is None

    def test_deadline_in_a_portfolio_discards_a_late_finisher(self) -> None:
        slow = Gated("Slow", delay=1.5)
        reg = fake_registry([("Slow", slow, 5, False)])
        o = orch(
            None,
            registry=reg,
            mode=ExecutionMode.PARALLEL_PORTFOLIO,
            portfolio_size=2,
            budget=Budget(0.4, 2, 0.0),
        )
        out = o.solve_json(spec_json(), "pfd")
        assert out.best is None or out.best.engine != "Slow"
        assert out.execution_state in (ExecutionState.TIME_LIMIT, ExecutionState.FEASIBLE)


class TestNoPersistenceOrApprovalAfterCancel:
    def test_lot_sizing_makes_no_plan_from_a_cancelled_solve(self) -> None:
        tok = CancelToken()
        tok.cancel("operator stopped the run")

        class CancelledPort:
            def solve_json(self, raw: bytes | str, job_id: str | None = None) -> Any:
                from qorvexa.solver_fabric.planning import planning_orchestrator

                return planning_orchestrator().solve_json(raw, job_id, cancel=tok)

        r = solve_lot_sizing(capacitated(1), solver=CancelledPort())
        assert r.status == PlanStatus.NO_VERIFIED_PLAN
        assert r.recommendation is None

    def test_default_registry_keeps_hard_cancel_off_for_in_process_highs(self) -> None:
        reg = EngineRegistry.default()
        assert reg.spec("HiGHS").cancellable is False  # in-process: time limit only
        assert reg.spec("CP-SAT").cancellable is True
        assert reg.spec("SCIP").cancellable is False
        assert EngineRegistry.default(isolate_highs=True).spec("HiGHS").cancellable is True


# =================================================================================== real engines
class TestRealEngines:
    def test_cpsat_cooperative_cancel_through_the_orchestrator(self) -> None:
        o = orch("CP-SAT", budget=Budget(60.0, 1))
        tok = CancelToken()
        threading.Timer(0.6, lambda: tok.cancel("real cp-sat")).start()
        t0 = time.perf_counter()
        out = o.solve_json(hard_integer_doc(), "rcp", cancel=tok)
        assert time.perf_counter() - t0 < 30  # a 60 s budget was not consumed
        assert out.execution_state is ExecutionState.CANCELLED
        assert out.best is None and out.result is None

    def test_isolated_highs_cancel_kills_the_worker_process(self) -> None:
        reg = EngineRegistry.default(isolate_highs=True)
        adapter = reg.instance("HiGHS")
        o = orch("HiGHS", registry=reg, budget=Budget(120.0, 1))
        tok = CancelToken()
        t0 = time.perf_counter()
        t, box = run_in_thread(lambda: o.solve_json(hard_integer_doc(), "rhi", cancel=tok))
        proc = None
        for _ in range(4000):  # wait until the worker process exists
            with adapter._lock:
                if adapter._active:
                    proc = next(iter(adapter._active.values()))[0]
                    break
            time.sleep(0.005)
        assert proc is not None, "worker process never started"
        time.sleep(0.3)
        assert tok.cancel("hard cancel") is True
        t.join(60)
        assert not t.is_alive() and time.perf_counter() - t0 < 60
        assert proc.poll() is not None  # the worker is really dead
        out = box[0]
        assert out.execution_state is ExecutionState.CANCELLED and out.best is None
        assert adapter._active == {} and adapter._cancelled == set()

    def test_isolated_highs_cancel_before_start_never_spawns_a_worker(self) -> None:
        from qorvexa.solver_fabric.highs_adapter import HighsAdapter

        adapter = HighsAdapter()
        assert adapter.cancel("nothing-running") is False  # remembered for a start that follows
        assert "nothing-running" in adapter._cancelled
        adapter.forget("nothing-running")
        assert adapter._cancelled == set()
        assert HighsAdapter(in_process=True).cancel("x") is False  # cannot be interrupted

    @needs_scip
    def test_scip_has_a_time_limit_but_no_interrupt_so_cancel_only_discards(self) -> None:
        reg = EngineRegistry.default()
        assert not hasattr(reg.instance("SCIP"), "cancel")
        o = orch("SCIP", budget=Budget(2.0, 1))
        tok = CancelToken()
        threading.Timer(0.3, lambda: tok.cancel("scip")).start()
        t0 = time.perf_counter()
        out = o.solve_json(hard_integer_doc(), "rsc", cancel=tok)
        # SCIP cannot be stopped mid-solve: the call returns only when SCIP's own limit is hit.
        assert time.perf_counter() - t0 < 30
        assert out.execution_state is ExecutionState.CANCELLED and out.best is None

    @needs_scip
    def test_scip_time_limit_is_honoured_without_a_cancel(self) -> None:
        o = orch("SCIP", budget=Budget(1.5, 1))
        t0 = time.perf_counter()
        out = o.solve_json(hard_integer_doc(), "rsl")
        assert time.perf_counter() - t0 < 30
        assert out.execution_state is not ExecutionState.OPTIMAL
