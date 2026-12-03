"""Google OR-Tools CP-SAT adapter for pure integer / binary linear models.

The adapter implements the same `SolverAdapter` contract as HiGHS and returns RAW solver output
only; the orchestrator's independent MILP verifier decides what that output is worth. It solves a
model only when `convert_to_cpsat` proves the exact integer representation is safe; otherwise it
returns a FAILED response (code INVALID_REQUEST, raw status ``CONVERSION_UNSUPPORTED``) carrying the
stable reason code. It never relaxes, rounds or approximates the problem.

Status mapping (metadata only; the verifier never trusts it)
-----------------------------------------------------------
  OPTIMAL        -> FINISHED / OPTIMAL (optimal within the configured gap limits, solver-reported)
  FEASIBLE       -> TIMED_OUT / TIME_LIMIT with the incumbent (the only limit set is time)
  INFEASIBLE     -> FINISHED / INFEASIBLE (an integer-infeasibility claim has no exact certificate)
  UNKNOWN        -> TIMED_OUT / TIME_LIMIT when the budget was used up, else FINISHED / OTHER
  MODEL_INVALID  -> FAILED / SOLVER_ERROR (the solver's own validation text is kept)

Reported values are converted back to the original units exactly: objective =
``solver_objective / objective_scale + offset`` and likewise the dual bound. Both include the
offset and are in the minimization form, the convention the HiGHS adapter uses, so the existing
sense-aware metadata check applies unchanged. The relative and absolute MIP gap options of the
request are applied as CP-SAT's gap limits (the absolute one in scaled units), mirroring how the
HiGHS adapter applies them; the solver may therefore stop with a proven gap inside those limits.
"""

from __future__ import annotations

import importlib.metadata
import math
import threading
import time
from collections.abc import Callable
from fractions import Fraction
from typing import Any, Final

from qorvexa.contracts.solver_runtime import SolverTermination
from qorvexa.solver_fabric.cpsat_conversion import CpSatModel, CpSatUnsupported, convert_to_cpsat
from qorvexa.solver_fabric.worker_contract import (
    MAX_RAW_TEXT,
    ProblemClass,
    SolverAdapter,
    WorkerFailure,
    WorkerFailureCode,
    WorkerRequest,
    WorkerResponse,
    WorkerStatus,
)

SOLVER_NAME: Final = "CP-SAT"
_BUDGET_USED_FRACTION: Final = 0.9  # UNKNOWN after this much of the budget counts as a time limit


def _base(request: WorkerRequest, **fields: Any) -> WorkerResponse:
    return WorkerResponse(
        contract_version=request.contract_version,
        request_id=request.request_id,
        model_sha256=request.model_sha256,
        ir_sha256=request.ir_sha256,
        solver_name=SOLVER_NAME,
        **fields,
    )


def _failure(
    request: WorkerRequest,
    code: WorkerFailureCode,
    raw_status: str,
    message: str,
    termination: SolverTermination = SolverTermination.NOT_RUN,
    version: str = "",
    diagnostics: dict[str, str] | None = None,
) -> WorkerResponse:
    return _base(
        request,
        status=WorkerStatus.FAILED,
        termination=termination,
        raw_solver_status=raw_status,
        solver_version=version,
        failure=WorkerFailure(code=code, message=message[:MAX_RAW_TEXT]),
        diagnostics=diagnostics or {},
    )


def _from_int(value: float, model: CpSatModel) -> float | None:
    """Solver objective/bound (scaled integer units) -> original units, or None if not finite."""
    if not math.isfinite(value):
        return None
    out = float(Fraction(value) / model.objective_scale + model.offset)
    return out if math.isfinite(out) else None


def solve_with_cpsat(
    request: WorkerRequest,
    on_solver: Callable[[Any], None] | None = None,
    was_cancelled: Callable[[], bool] | None = None,
) -> WorkerResponse:
    """Solve an integer/binary linear request with CP-SAT. Never raises for solver outcomes.

    ``on_solver`` receives the solver object right before the search starts (so a supervisor can
    call ``stop_search``); ``was_cancelled`` is asked after the search to label an interrupted run.
    """
    try:
        from ortools.sat.python import cp_model
    except ImportError as exc:
        return _failure(
            request,
            WorkerFailureCode.UNAVAILABLE,
            "NOT_INSTALLED",
            f"ortools is not available: {exc}",
        )

    version = ""
    try:
        version = importlib.metadata.version("ortools")
        ir = request.problem.to_lowered()
        converted = convert_to_cpsat(ir)
        if isinstance(converted, CpSatUnsupported):
            return _failure(
                request,
                WorkerFailureCode.INVALID_REQUEST,
                "CONVERSION_UNSUPPORTED",
                str(converted),
                version=version,
                diagnostics={
                    "conversion_status": "UNSUPPORTED",
                    "conversion_code": converted.code,
                    "conversion_detail": converted.detail[:500],
                },
            )
        model = converted
        options = request.options

        cp = cp_model.CpModel()
        xs = [
            cp.new_bool_var(f"x{j}")
            if model.is_boolean[j]
            else cp.new_int_var(model.lower[j], model.upper[j], f"x{j}")
            for j in range(model.num_variables)
        ]
        for row in model.rows:
            expr = cp_model.LinearExpr.WeightedSum([xs[j] for j in row.columns], row.coefficients)
            if row.lower is not None and row.lower == row.upper:
                cp.add(expr == row.lower)
            else:
                lo = cp_model.INT_MIN if row.lower is None else row.lower
                hi = cp_model.INT_MAX if row.upper is None else row.upper
                cp.add_linear_constraint(expr, lo, hi)
        cp.minimize(cp_model.LinearExpr.WeightedSum(xs, model.objective))

        invalid = cp.validate()
        if invalid:
            return _failure(
                request,
                WorkerFailureCode.SOLVER_ERROR,
                "MODEL_INVALID",
                f"CP-SAT rejected the model: {invalid}",
                SolverTermination.OTHER,
                version,
                {"conversion_status": "OK"},
            )

        solver = cp_model.CpSolver()
        p = solver.parameters
        p.max_time_in_seconds = max(0.0001, float(options.time_limit_seconds))
        p.num_workers = int(options.threads)
        p.random_seed = int(options.random_seed)
        p.cp_model_presolve = bool(options.presolve)
        p.relative_gap_limit = float(options.mip_relative_gap)
        p.absolute_gap_limit = float(options.mip_absolute_gap) * model.objective_scale
        p.log_search_progress = False

        if on_solver is not None:
            on_solver(solver)
        t0 = time.perf_counter()
        status = solver.solve(cp)
        runtime = max(0.0, time.perf_counter() - t0)
        raw_status = str(solver.status_name(status))

        diagnostics: dict[str, str] = {
            "problem_class": "MILP",
            "conversion_status": "OK",
            "cpsat_status": raw_status,
            "cpsat_objective_scale": str(model.objective_scale),
            "cpsat_max_row_scale": str(model.max_row_scale),
            "cpsat_max_abs_scaled_coefficient": str(model.max_abs_coefficient),
            "cpsat_tightened_row_bounds": str(model.tightened_row_bounds),
            "cpsat_num_workers": str(int(options.threads)),
            "cpsat_deterministic": "true" if int(options.threads) == 1 else "false",
            "cpsat_relative_gap_limit": repr(p.relative_gap_limit),
            "cpsat_absolute_gap_limit_scaled": repr(p.absolute_gap_limit),
            "cpsat_num_conflicts": str(solver.num_conflicts),
            "cpsat_num_branches": str(solver.num_branches),
        }

        has_solution = status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
        primal: tuple[float, ...] | None = None
        objective: float | None = None
        if has_solution:
            values = [solver.value(x) for x in xs]
            primal = tuple(float(v) for v in values)  # |v| <= 2**53: exact in binary64
            objective = _from_int(solver.objective_value, model)
        bound_raw = solver.best_objective_bound if has_solution else math.nan
        bound = _from_int(bound_raw, model) if has_solution else None
        if has_solution and bound is None:
            diagnostics["mip_dual_bound_raw"] = repr(float(bound_raw))

        cancelled = bool(was_cancelled and was_cancelled())
        if cancelled:
            diagnostics["cpsat_cancelled"] = "true"
        worker_status = WorkerStatus.FINISHED
        if cancelled and status != cp_model.OPTIMAL:
            termination = SolverTermination.INTERRUPTED  # stopped on request, not proven
        elif status == cp_model.OPTIMAL:
            termination = SolverTermination.OPTIMAL
        elif status == cp_model.FEASIBLE:
            termination = SolverTermination.TIME_LIMIT
            worker_status = WorkerStatus.TIMED_OUT
        elif status == cp_model.INFEASIBLE:
            termination = SolverTermination.INFEASIBLE
        elif status == cp_model.MODEL_INVALID:
            return _failure(
                request,
                WorkerFailureCode.SOLVER_ERROR,
                "MODEL_INVALID",
                "CP-SAT reported MODEL_INVALID",
                SolverTermination.OTHER,
                version,
                diagnostics,
            )
        elif runtime >= _BUDGET_USED_FRACTION * options.time_limit_seconds:
            termination = SolverTermination.TIME_LIMIT
            worker_status = WorkerStatus.TIMED_OUT
        else:
            termination = SolverTermination.OTHER

        return _base(
            request,
            status=worker_status,
            termination=termination,
            raw_solver_status=raw_status,
            solver_version=version,
            objective_value=objective,
            primal_solution=primal,
            runtime_seconds=runtime,
            diagnostics=diagnostics,
            mip_dual_bound=bound,
            incumbent_available=has_solution,
        )
    except Exception as exc:
        return _failure(
            request,
            WorkerFailureCode.SOLVER_ERROR,
            "EXCEPTION",
            f"Exception during CP-SAT solve: {type(exc).__name__}: {exc}",
            SolverTermination.NUMERICAL_ERROR,
            version,
        )


class CpSatAdapter(SolverAdapter):
    """In-process CP-SAT adapter. Declares MILP only: an LP is never handed to it, and a MILP it
    cannot represent exactly is returned as an explicit conversion failure."""

    capabilities: frozenset[ProblemClass] = frozenset({ProblemClass.MILP})

    @property
    def name(self) -> str:
        return SOLVER_NAME

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: dict[str, Any] = {}
        self._cancelled: set[str] = set()

    def solve(self, request: WorkerRequest) -> WorkerResponse:
        rid = request.request_id

        def register(solver: Any) -> None:
            with self._lock:
                self._active[rid] = solver
                stop_now = rid in self._cancelled
            if stop_now:  # cancelled before the search began: give it no time to run
                solver.parameters.max_time_in_seconds = 0.001
                solver.stop_search()

        try:
            return solve_with_cpsat(request, register, lambda: rid in self._cancelled)
        finally:
            with self._lock:
                self._active.pop(rid, None)
                self._cancelled.discard(rid)

    def cancel(self, request_id: str) -> bool:
        """Ask a running (or about-to-run) solve to stop. Thread-safe; True if one was found.

        ``stop_search`` can be lost if it lands in the instant before the search loop starts, so a
        short-lived helper repeats it until the solve returns (bounded to 5 s)."""
        with self._lock:
            self._cancelled.add(request_id)
            solver = self._active.get(request_id)
        if solver is None:
            return False
        solver.stop_search()
        threading.Thread(
            target=self._insist, args=(request_id, solver), daemon=True, name="cpsat-cancel"
        ).start()
        return True

    def forget(self, request_id: str) -> None:
        """Drop a recorded cancel for a finished request, so a late cancel cannot poison a later
        job that reuses the id. Idempotent."""
        with self._lock:
            self._cancelled.discard(request_id)

    def _insist(self, request_id: str, solver: Any) -> None:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with self._lock:
                if id(self._active.get(request_id)) != id(solver):
                    return
            solver.stop_search()
            time.sleep(0.05)
