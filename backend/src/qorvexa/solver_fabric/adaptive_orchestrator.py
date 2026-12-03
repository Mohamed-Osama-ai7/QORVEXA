"""Execution orchestration across engines: single, sequential fallback, bounded parallel portfolio.

Every attempt is a complete run of the existing `LPOrchestrator` pinned to one engine, so every
returned candidate passes the same independent verification (exact bounds, rows, integrality,
recomputed objective and offset, sense-aware metadata check). Nothing here trusts a solver.

* Budget: one wall-clock deadline for the whole job. Each attempt's solver time limit is
  ``min(configured limit, remaining budget)``; no attempt starts after the deadline.
* SINGLE (default): run the first selected engine only.
* SEQUENTIAL_FALLBACK: move to the next engine only after an execution FAILURE (recorded). A time
  limit without a verified incumbent moves on only if ``sequential_on_time_limit`` is set, and then
  only inside the remaining budget. A verified incumbent or decisive result always stops the chain.
* PARALLEL_PORTFOLIO: at most ``Budget.max_parallel`` engines run in threads under the same
  deadline. The first DECISIVE result cancels the others (engines that support it are interrupted;
  the rest are abandoned and end at their own, budget-bounded time limit). The best verified
  feasible result seen is kept.
* Result choice: a verified incumbent beats everything; among incumbents the better objective in
  the model's sense wins, ties go to the stronger status, then the faster run. A verified incumbent
  also refutes any "infeasible" claim from another engine (recorded as a conflict).
LP relaxation solves needed for infeasibility certificates are always sent to HiGHS when available.
"""

from __future__ import annotations

import dataclasses
import threading
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Final

from qorvexa.contracts.solver_execution import CancelToken, ExecutionState, state_of_result
from qorvexa.contracts.solver_runtime import MathOutcome
from qorvexa.problem_ir.canonical_lp import LoweredLP, lower_ranged_lp
from qorvexa.problem_ir.encoding_a import build_model_from_derived
from qorvexa.problem_ir.lp_intake import derive_problem_forms
from qorvexa.problem_ir.raw_ingress import parse_problem_spec_json
from qorvexa.solver_fabric.adaptive_selector import (
    ExecutionMode,
    SelectionPlan,
    SelectionPolicy,
    plan_selection,
)
from qorvexa.solver_fabric.engine_registry import EngineRegistry, ProblemKind
from qorvexa.solver_fabric.execution import SolverAdmission
from qorvexa.solver_fabric.orchestrator import (
    COMPILE_ERRORS,
    LPOrchestrator,
    OrchestrationOutcome,
    OrchestratorConfig,
)
from qorvexa.solver_fabric.performance_history import PerformanceHistory
from qorvexa.solver_fabric.problem_features import ProblemFeatures, analyze, typed_kind
from qorvexa.solver_fabric.typed_engines import solve_min_cost_flow, solve_qp, solve_routing
from qorvexa.solver_fabric.typed_problems import (
    MinCostFlowProblem,
    ProblemError,
    QuadraticProblem,
    RoutingProblem,
    TypedResult,
)
from qorvexa.solver_fabric.worker_contract import (
    LP_AND_MILP,
    ProblemClass,
    SolverAdapter,
    WorkerRequest,
    WorkerResponse,
    adapter_capabilities,
)

CANCEL_GRACE_SECONDS: Final = 2.0


class Verdict(IntEnum):
    """Strength of one attempt's verified outcome (higher is better)."""

    FAILED = 0
    NO_SOLUTION = 1
    FEASIBLE = 2  # verified incumbent, optimality not claimed
    DECISIVE = 3  # verified incumbent proven within the gap by the solver, or a certificate


@dataclass(frozen=True)
class Budget:
    """``deadline_seconds`` is the solve budget. A result that is verified and adopted later than
    ``deadline_seconds + late_grace_seconds`` is stale and discarded (the grace covers compilation
    and independent verification that run after the solver's own time limit)."""

    deadline_seconds: float = 60.0
    max_parallel: int = 2
    late_grace_seconds: float = CANCEL_GRACE_SECONDS


@dataclass(frozen=True)
class AdaptiveConfig:
    policy: SelectionPolicy = field(default_factory=SelectionPolicy)
    budget: Budget = field(default_factory=Budget)
    orchestrator: OrchestratorConfig = field(default_factory=OrchestratorConfig)
    sequential_on_time_limit: bool = False


@dataclass(frozen=True)
class Attempt:
    engine: str
    job_id: str
    outcome: OrchestrationOutcome
    verdict: Verdict
    runtime_seconds: float
    objective: float | None
    sense: str | None
    note: str = ""


@dataclass(frozen=True)
class AdaptiveOutcome:
    plan: SelectionPlan | None
    attempts: tuple[Attempt, ...]
    best: Attempt | None
    stop_reason: str
    elapsed_seconds: float
    abandoned: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    compile_outcome: OrchestrationOutcome | None = None  # set when the model was rejected
    # "", CANCELLED, DEADLINE_EXPIRED or ADMISSION_REJECTED: why there is no normal verdict
    termination_cause: str = ""
    discarded: tuple[str, ...] = ()  # "<engine>:<reason>" for results refused as late/cancelled

    @property
    def result(self) -> Any:
        if self.best is not None:
            return self.best.outcome.result
        return self.compile_outcome.result if self.compile_outcome is not None else None

    # ---- PlanningSolverOutcome (qorvexa.contracts.solver_port): read-only views of the above
    @property
    def model_sha256(self) -> str | None:
        if self.best is not None:
            return self.best.outcome.model_sha256
        return self.compile_outcome.model_sha256 if self.compile_outcome is not None else None

    @property
    def engine(self) -> str | None:
        return None if self.best is None else self.best.engine

    @property
    def objective(self) -> float | None:
        return None if self.best is None else self.best.objective

    @property
    def is_feasible(self) -> bool:
        return self.best is not None and self.best.verdict >= Verdict.FEASIBLE

    @property
    def selection_reason(self) -> str | None:
        return None if self.plan is None else self.plan.reason

    @property
    def candidate_engines(self) -> tuple[str, ...]:
        return () if self.plan is None else tuple(self.plan.candidates)

    @property
    def rejected_engines(self) -> tuple[tuple[str, str], ...]:
        return () if self.plan is None else tuple(sorted(self.plan.rejected.items()))

    @property
    def execution_state(self) -> ExecutionState:
        if self.best is not None:
            return state_of_result(self.best.outcome.result)
        cause = self.termination_cause
        if cause == "CANCELLED":
            return ExecutionState.CANCELLED
        if cause == "DEADLINE_EXPIRED":
            return ExecutionState.TIME_LIMIT
        if cause == "ADMISSION_REJECTED":
            return ExecutionState.RESOURCE_LIMIT
        if self.stop_reason == "MODEL_REJECTED":
            return ExecutionState.ERROR
        if self.attempts:
            return state_of_result(self.attempts[-1].outcome.result)
        return ExecutionState.UNKNOWN


@dataclass(frozen=True)
class TypedOutcome:
    plan: SelectionPlan
    result: TypedResult | None


class _Pinned:
    """One engine for the model, HiGHS for the LP relaxation solves certificates need."""

    def __init__(self, engine: SolverAdapter, name: str, lp: SolverAdapter | None) -> None:
        self._engine, self._name, self._lp = engine, name, lp

    @property
    def name(self) -> str:
        return self._name

    @property
    def capabilities(self) -> frozenset[ProblemClass]:
        caps = set(adapter_capabilities(self._engine))
        if self._lp is not None:
            caps |= adapter_capabilities(self._lp)
        return frozenset(caps)

    def solve(self, request: WorkerRequest) -> WorkerResponse:
        if not request.problem.is_mip and self._lp is not None:
            return self._lp.solve(request)
        return self._engine.solve(request)


class _NoEngine:
    name = "none"
    capabilities = LP_AND_MILP

    def solve(self, request: WorkerRequest) -> WorkerResponse:  # pragma: no cover - never reached
        raise RuntimeError("no engine")


def classify(outcome: OrchestrationOutcome) -> tuple[Verdict, float | None, str | None, str]:
    r = outcome.result
    if r is None or r.outcome is MathOutcome.FAILED:
        return Verdict.FAILED, None, None, (r.failure_details or "failed") if r else "no result"
    md = r.metadata
    sense = md.get("objective_sense")
    if r.outcome is MathOutcome.SOLVED:
        return Verdict.DECISIVE, r.objective_value, sense, "independently certified optimal"
    if r.outcome is MathOutcome.INFEASIBLE:
        return Verdict.DECISIVE, None, sense, "infeasibility certified"
    verified = (
        md.get("incumbent_verification") in ("VERIFIED_EXACT", "VERIFIED_NUMERICAL")
        and r.primal_solution is not None
    )
    if verified and md.get("milp_status") == "SOLVER_REPORTED_WITHIN_GAP":
        return (
            Verdict.DECISIVE,
            r.objective_value,
            sense,
            "solver-reported optimal, incumbent verified",
        )
    if verified:
        return Verdict.FEASIBLE, r.objective_value, sense, md.get("milp_status", "feasible")
    return Verdict.NO_SOLUTION, None, sense, md.get("milp_status", "no verified solution")


def _better(a: Attempt, b: Attempt) -> bool:
    """True if attempt ``a`` should replace ``b`` as the retained result."""
    a_inc, b_inc = a.objective is not None, b.objective is not None
    if a_inc != b_inc:
        return a_inc
    if a_inc and b_inc:
        assert a.objective is not None and b.objective is not None  # noqa: S101
        if a.objective != b.objective:
            maximize = (a.sense or b.sense or "minimize").lower().startswith("max")
            return a.objective > b.objective if maximize else a.objective < b.objective
    if a.verdict != b.verdict:
        return a.verdict > b.verdict
    return a.runtime_seconds < b.runtime_seconds


class AdaptiveOrchestrator:
    def __init__(
        self,
        registry: EngineRegistry | None = None,
        history: PerformanceHistory | None = None,
        config: AdaptiveConfig | None = None,
        admission: SolverAdmission | None = None,
    ) -> None:
        self.registry = registry or EngineRegistry.default()
        self.history = history
        self.config = config or AdaptiveConfig()
        self.admission = admission  # None = unbounded (back-compatible default)

    # ------------------------------------------------------------------ generic (linear IR)
    def solve_json(
        self, raw: bytes | str, job_id: str | None = None, *, cancel: CancelToken | None = None
    ) -> AdaptiveOutcome:
        started = time.perf_counter()
        try:
            spec = parse_problem_spec_json(raw, self.config.orchestrator.ingress_limits)
        except COMPILE_ERRORS:
            out = LPOrchestrator(_NoEngine(), self.config.orchestrator).solve_json(raw, job_id)
            return AdaptiveOutcome(
                None, (), None, "MODEL_REJECTED", time.perf_counter() - started, compile_outcome=out
            )
        return self.solve_spec(spec, job_id, _started=started, cancel=cancel)

    def solve_spec(
        self,
        spec: Any,
        job_id: str | None = None,
        _started: float | None = None,
        cancel: CancelToken | None = None,
    ) -> AdaptiveOutcome:
        started = _started if _started is not None else time.perf_counter()
        cfg = self.config
        token = cancel or CancelToken()
        jid = job_id or f"job-{int(started * 1e6) & 0xFFFFFFFF:x}"
        deadline = started + cfg.budget.deadline_seconds
        caller_left = token.remaining()
        if caller_left is not None:  # a deadline propagated by the caller can only shorten ours
            deadline = min(deadline, time.perf_counter() + caller_left)
        early = self._gate(token, deadline, started, "BEFORE_START")
        if early is not None:
            return early
        try:
            ir = self._compile(spec)
        except COMPILE_ERRORS:
            out = LPOrchestrator(_NoEngine(), cfg.orchestrator).solve_spec(spec, jid)
            return AdaptiveOutcome(
                None, (), None, "MODEL_REJECTED", time.perf_counter() - started, compile_outcome=out
            )
        feats = analyze(ir)
        plan = plan_selection(feats.kind, feats.family, self.registry, cfg.policy, self.history, ir)
        if plan.is_rejection:
            return AdaptiveOutcome(
                plan, (), None, f"SELECTION_REJECTED:{plan.reason}", time.perf_counter() - started
            )
        early = self._gate(token, deadline, started, "BEFORE_DISPATCH", plan)
        if early is not None:
            return early
        admitted = True
        if self.admission is not None:
            wait_s = max(0.0, deadline - time.perf_counter())
            admitted = self.admission.acquire(wait_s, token)
        if not admitted:
            if token.is_cancelled:
                return self._cancelled_outcome(plan, started, "BEFORE_DISPATCH")
            return AdaptiveOutcome(
                plan,
                (),
                None,
                "ADMISSION_REJECTED",
                time.perf_counter() - started,
                termination_cause="ADMISSION_REJECTED",
            )
        try:
            if plan.mode is ExecutionMode.PARALLEL_PORTFOLIO and len(plan.candidates) > 1:
                return self._parallel(spec, jid, plan, started, deadline, token)
            return self._sequential(spec, jid, plan, started, deadline, token)
        finally:
            if self.admission is not None:
                self.admission.release()

    def _gate(
        self,
        token: CancelToken,
        deadline: float,
        started: float,
        where: str,
        plan: SelectionPlan | None = None,
    ) -> AdaptiveOutcome | None:
        """Refuse to start work that is already cancelled or already out of time."""
        if token.is_cancelled:
            return self._cancelled_outcome(plan, started, where)
        if deadline - time.perf_counter() <= 0:
            return AdaptiveOutcome(
                plan,
                (),
                None,
                f"DEADLINE_{where}",
                time.perf_counter() - started,
                termination_cause="DEADLINE_EXPIRED",
            )
        return None

    @staticmethod
    def _cancelled_outcome(
        plan: SelectionPlan | None, started: float, where: str, attempts: tuple[Attempt, ...] = ()
    ) -> AdaptiveOutcome:
        return AdaptiveOutcome(
            plan,
            attempts,
            None,  # nothing from a cancelled run is delivered, whatever it had verified
            f"CANCELLED_{where}",
            time.perf_counter() - started,
            termination_cause="CANCELLED",
        )

    def features(self, spec: Any) -> ProblemFeatures:
        return analyze(self._compile(spec))

    def _compile(self, spec: Any) -> LoweredLP:
        lim = self.config.orchestrator
        derived = derive_problem_forms(spec, lim.intake_limits)
        model = build_model_from_derived(derived, lim.model_limits)
        ir, _ = lower_ranged_lp(model)
        return ir

    def _run(
        self,
        engine: str,
        spec: Any,
        job_id: str,
        remaining: float,
        token: CancelToken | None = None,
    ) -> Attempt:
        t0 = time.perf_counter()
        cfg = self.config.orchestrator
        limit = max(0.001, min(cfg.solver_options.time_limit_seconds, remaining))
        opts = cfg.solver_options.model_copy(update={"time_limit_seconds": limit})
        lp = (
            self.registry.instance("HiGHS")
            if "HiGHS" in self.registry.names() and self.registry.spec("HiGHS").available
            else None
        )
        instance = self.registry.instance(engine)
        pinned = _Pinned(instance, engine, lp)
        stop_watch = threading.Event()
        watcher = self._start_cancel_watch(engine, instance, job_id, token, stop_watch)
        try:
            out = LPOrchestrator(pinned, dataclasses.replace(cfg, solver_options=opts)).solve_spec(
                spec, job_id
            )
        finally:
            stop_watch.set()
            if watcher is not None:
                watcher.join(timeout=1.0)
            forget: Callable[[str], None] | None = getattr(instance, "forget", None)
            if forget is not None:
                forget(job_id)  # drop a cancel request that raced with completion
        verdict, objective, sense, note = classify(out)
        return Attempt(
            engine, job_id, out, verdict, time.perf_counter() - t0, objective, sense, note
        )

    def _start_cancel_watch(
        self,
        engine: str,
        instance: Any,
        job_id: str,
        token: CancelToken | None,
        stop: threading.Event,
    ) -> threading.Thread | None:
        """Forward a caller's cancel to an engine that can stop (cooperatively or by kill)."""
        cancel: Callable[[str], bool] | None = getattr(instance, "cancel", None)
        if token is None or cancel is None or not self.registry.spec(engine).cancellable:
            return None

        def watch() -> None:
            while not stop.is_set():
                if token.wait(0.02):
                    if not stop.is_set():
                        cancel(job_id)
                    return

        thread = threading.Thread(target=watch, daemon=True, name=f"cancel-watch-{engine}")
        thread.start()
        return thread

    @staticmethod
    def _refusal(token: CancelToken, hard_deadline: float) -> str | None:
        """None if a finished attempt may be adopted, else why it is refused (cancelled or late)."""
        if token.is_cancelled:
            return "CANCELLED"
        if time.perf_counter() > hard_deadline:
            return "LATE"
        return None

    def _sequential(
        self,
        spec: Any,
        jid: str,
        plan: SelectionPlan,
        started: float,
        deadline: float,
        token: CancelToken,
    ) -> AdaptiveOutcome:
        attempts: list[Attempt] = []
        discarded: list[str] = []
        cause = ""
        stop = "CANDIDATES_EXHAUSTED"
        hard = deadline + self.config.budget.late_grace_seconds
        for i, engine in enumerate(plan.candidates):
            if token.is_cancelled:
                stop, cause = "CANCELLED", "CANCELLED"
                break
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                stop = "BUDGET_EXHAUSTED"
                cause = "DEADLINE_EXPIRED"
                break
            att = self._run(
                engine,
                spec,
                f"{jid}:{engine}"[:128] if len(plan.candidates) > 1 else jid,
                remaining,
                token,
            )
            why = self._refusal(token, hard)
            if why is not None:
                discarded.append(f"{engine}:{why}")
                stop = cause = "CANCELLED" if why == "CANCELLED" else "DEADLINE_EXPIRED"
                break
            attempts.append(att)
            if att.verdict >= Verdict.DECISIVE:
                stop = "DECISIVE"
                break
            if att.verdict is Verdict.FEASIBLE:
                stop = "FEASIBLE_ACCEPTED"
                break
            if att.verdict is Verdict.NO_SOLUTION and not self.config.sequential_on_time_limit:
                stop = "NO_SOLUTION_NOT_RETRIED"
                break
            if i + 1 == len(plan.candidates):
                stop = "CANDIDATES_EXHAUSTED"
        return self._finish(
            plan, attempts, stop, started, token=token, cause=cause, discarded=discarded
        )

    def _parallel(
        self,
        spec: Any,
        jid: str,
        plan: SelectionPlan,
        started: float,
        deadline: float,
        token: CancelToken,
    ) -> AdaptiveOutcome:
        members = list(plan.candidates)[: max(1, self.config.budget.max_parallel)]
        attempts: list[Attempt] = []
        abandoned: list[str] = []
        discarded: list[str] = []
        cause = ""
        stop = "ALL_FINISHED"
        hard = deadline + self.config.budget.late_grace_seconds
        pool = ThreadPoolExecutor(max_workers=len(members), thread_name_prefix="qorvexa-portfolio")
        remaining0 = max(0.001, deadline - time.perf_counter())
        futures = {
            pool.submit(self._run, e, spec, f"{jid}:{e}"[:128], remaining0, token): e
            for e in members
        }
        pending = set(futures)

        def adopt(done_set: Any) -> None:
            nonlocal stop, cause
            for f in done_set:
                att = f.result()
                why = self._refusal(token, hard)
                if why is None:
                    attempts.append(att)
                else:
                    discarded.append(f"{att.engine}:{why}")
                    stop = cause = "CANCELLED" if why == "CANCELLED" else "DEADLINE_EXPIRED"

        try:
            while pending:
                if token.is_cancelled:
                    stop = cause = "CANCELLED"
                    self._cancel(pending, futures, jid)
                    break
                left = hard - time.perf_counter()
                if left <= 0:
                    stop, cause = "BUDGET_EXHAUSTED", "DEADLINE_EXPIRED"
                    self._cancel(pending, futures, jid)  # stop what can stop; report the rest
                    break
                done, pending = wait(pending, timeout=min(left, 0.05), return_when=FIRST_COMPLETED)
                adopt(done)
                if token.is_cancelled:
                    continue
                if any(a.verdict >= Verdict.DECISIVE for a in attempts):
                    stop = "DECISIVE"
                    cause = ""
                    self._cancel(pending, futures, jid)
                    done2, pending = wait(pending, timeout=CANCEL_GRACE_SECONDS)
                    adopt(done2)
                    break
        finally:
            for f in pending:
                abandoned.append(futures[f])
            pool.shutdown(wait=False, cancel_futures=True)
        return self._finish(
            plan,
            attempts,
            stop,
            started,
            tuple(abandoned),
            token=token,
            cause=cause,
            discarded=discarded,
        )

    def _cancel(self, pending: Any, futures: dict[Any, str], jid: str) -> None:
        for f in pending:
            engine = futures[f]
            adapter = self.registry.instance(engine)
            cancel: Callable[[str], bool] | None = getattr(adapter, "cancel", None)
            if self.registry.spec(engine).cancellable and cancel is not None:
                cancel(f"{jid}:{engine}"[:128])

    def _finish(
        self,
        plan: SelectionPlan,
        attempts: list[Attempt],
        stop: str,
        started: float,
        abandoned: tuple[str, ...] = (),
        token: CancelToken | None = None,
        cause: str = "",
        discarded: list[str] | None = None,
    ) -> AdaptiveOutcome:
        if token is not None and not token.seal():
            # Cancel won the race against delivery: deliver nothing, however much was verified.
            out = self._cancelled_outcome(plan, started, "AT_DELIVERY", tuple(attempts))
            return dataclasses.replace(out, abandoned=abandoned, discarded=tuple(discarded or ()))
        best: Attempt | None = None
        for a in attempts:
            if best is None or _better(a, best):
                best = a
        conflicts: list[str] = []
        if best is not None and best.objective is not None:
            for a in attempts:
                if (
                    a.outcome.result is not None
                    and a.outcome.result.outcome is MathOutcome.INFEASIBLE
                ):
                    conflicts.append(
                        f"{a.engine} certified infeasible but {best.engine} verified a solution"
                    )
        return AdaptiveOutcome(
            plan,
            tuple(attempts),
            best,
            stop,
            time.perf_counter() - started,
            abandoned,
            tuple(conflicts),
            termination_cause=cause,
            discarded=tuple(discarded or ()),
        )

    # --------------------------------------------------------------------------- typed problems
    def solve_typed(
        self,
        problem: MinCostFlowProblem | RoutingProblem | QuadraticProblem,
        preference: str | None = None,
        improve_seconds: float = 0.0,
        time_limit_seconds: float = 10.0,
    ) -> TypedOutcome:
        kind = typed_kind(problem)
        policy = SelectionPolicy(preference=preference)
        plan = plan_selection(kind, kind.value, self.registry, policy, self.history)
        if plan.is_rejection:
            return TypedOutcome(plan, None)
        try:
            if kind is ProblemKind.MIN_COST_FLOW:
                assert isinstance(problem, MinCostFlowProblem)  # noqa: S101
                result = solve_min_cost_flow(problem)
            elif kind is ProblemKind.ROUTING:
                assert isinstance(problem, RoutingProblem)  # noqa: S101
                result = solve_routing(problem, improve_seconds)
            else:
                assert isinstance(problem, QuadraticProblem)  # noqa: S101
                result = solve_qp(problem, time_limit_seconds)
        except ProblemError as err:
            return TypedOutcome(
                dataclasses.replace(
                    plan, reason="PROBLEM_REJECTED", detail=str(err), candidates=()
                ),
                None,
            )
        return TypedOutcome(plan, result)


_lock = threading.Lock()  # reserved for shared mutable state if the registry grows any
