"""SCIP (PySCIPOpt) adapter for linear MILP models through the generic worker contract.

Scope, stated plainly: the generic IR is linear, so this adapter solves **linear** mixed-integer
models (continuous, integer and binary columns). SCIP's MINLP abilities are NOT used or claimed. It
declares MILP only: it returns no LP duals or rays, so a pure LP is never routed here.

Returned values are RAW solver output; the orchestrator's exact MILP verifier decides what they are
worth (a SCIP optimum is solver-reported, never `SOLVED`). Status mapping (metadata only):
  optimal            -> FINISHED / OPTIMAL
  gaplimit           -> FINISHED / OPTIMAL (inside the configured MIP gap; raw status kept)
  infeasible         -> FINISHED / INFEASIBLE        unbounded -> UNBOUNDED
  inforunbd          -> UNBOUNDED_OR_INFEASIBLE
  timelimit          -> TIMED_OUT / TIME_LIMIT (+ incumbent)
  userinterrupt      -> INTERRUPTED                  anything else -> FINISHED / OTHER (+ incumbent)
The objective and dual bound are reported in the minimization form including the offset; the
solver's gap is not forwarded (SCIP's gap definition differs from the one the metadata check
reproduces, so the check is `UNAVAILABLE` rather than wrong).
"""

from __future__ import annotations

import importlib.metadata
import math
import time
from typing import Any, Final

from qorvexa.contracts.solver_runtime import SolverTermination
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

SOLVER_NAME: Final = "SCIP"

_TERMINATION: Final = {
    "optimal": SolverTermination.OPTIMAL,
    "gaplimit": SolverTermination.OPTIMAL,
    "infeasible": SolverTermination.INFEASIBLE,
    "unbounded": SolverTermination.UNBOUNDED,
    "inforunbd": SolverTermination.UNBOUNDED_OR_INFEASIBLE,
    "timelimit": SolverTermination.TIME_LIMIT,
    "userinterrupt": SolverTermination.INTERRUPTED,
}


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
    raw: str,
    message: str,
    termination: SolverTermination = SolverTermination.NOT_RUN,
    version: str = "",
) -> WorkerResponse:
    return _base(
        request,
        status=WorkerStatus.FAILED,
        termination=termination,
        raw_solver_status=raw,
        solver_version=version,
        failure=WorkerFailure(code=code, message=message[:MAX_RAW_TEXT]),
    )


def solve_with_scip(request: WorkerRequest) -> WorkerResponse:
    """Solve a linear MILP request with SCIP. Never raises for solver outcomes."""
    try:
        import pyscipopt
    except ImportError as exc:
        return _failure(
            request,
            WorkerFailureCode.UNAVAILABLE,
            "NOT_INSTALLED",
            f"pyscipopt is not available: {exc}",
        )
    version = ""
    try:
        version = importlib.metadata.version("pyscipopt")
        problem = request.problem
        if not problem.is_mip:
            return _failure(
                request,
                WorkerFailureCode.INVALID_REQUEST,
                "NOT_A_MILP",
                "SCIP adapter solves MILP only (a pure LP returns no duals here)",
                version=version,
            )
        assert problem.var_types is not None  # noqa: S101 - implied by is_mip
        opts = request.options
        model = pyscipopt.Model()
        model.hideOutput()
        xs = []
        for j in range(problem.num_variables):
            lo, hi = problem.col_lower[j], problem.col_upper[j]
            xs.append(
                model.addVar(
                    name=f"x{j}",
                    lb=lo,
                    ub=hi,
                    vtype={"C": "C", "I": "I", "B": "B"}[problem.var_types[j]],
                )
            )
        for i in range(problem.num_rows):
            start, stop = problem.row_start[i], problem.row_start[i + 1]
            if start == stop:
                continue
            expr = pyscipopt.quicksum(
                problem.values[k] * xs[problem.col_index[k]] for k in range(start, stop)
            )
            lo, hi = problem.row_lower[i], problem.row_upper[i]
            if lo is not None and hi is not None and lo == hi:
                model.addCons(expr == lo)
            else:
                if lo is not None:
                    model.addCons(expr >= lo)
                if hi is not None:
                    model.addCons(expr <= hi)
        model.setObjective(
            pyscipopt.quicksum(problem.cost[j] * xs[j] for j in range(problem.num_variables)),
            "minimize",
        )
        if problem.offset:
            model.addObjoffset(problem.offset)
        model.setParam("limits/time", max(0.0001, float(opts.time_limit_seconds)))
        model.setParam("limits/gap", float(opts.mip_relative_gap))
        model.setParam("limits/absgap", float(opts.mip_absolute_gap))
        model.setParam("randomization/randomseedshift", int(opts.random_seed))
        model.setParam("numerics/feastol", float(opts.primal_feasibility_tolerance))
        if not opts.presolve:
            model.setPresolve(pyscipopt.SCIP_PARAMSETTING.OFF)  # type: ignore[attr-defined]

        t0 = time.perf_counter()
        model.optimize()
        runtime = max(0.0, time.perf_counter() - t0)
        raw = str(model.getStatus())
        termination = _TERMINATION.get(raw, SolverTermination.OTHER)

        has_solution = model.getNSols() > 0
        primal: tuple[float, ...] | None = None
        objective: float | None = None
        diagnostics: dict[str, str] = {
            "problem_class": "MILP",
            "scip_status": raw,
            "scip_nodes": str(model.getNNodes()),
            "scip_threads": "1",
        }
        if has_solution:
            sol = model.getBestSol()
            assert sol is not None  # noqa: S101 - getNSols() > 0
            values = [float(sol[x]) for x in xs]
            if all(math.isfinite(v) for v in values):
                primal = tuple(values)
                objective = float(model.getSolObjVal(sol))
                if not math.isfinite(objective):
                    objective = None
        bound: float | None = None
        raw_bound = float(model.getDualbound())
        if math.isfinite(raw_bound):
            bound = raw_bound
        else:
            diagnostics["mip_dual_bound_raw"] = repr(raw_bound)

        status = (
            WorkerStatus.TIMED_OUT
            if termination is SolverTermination.TIME_LIMIT
            else WorkerStatus.FINISHED
        )
        return _base(
            request,
            status=status,
            termination=termination,
            raw_solver_status=raw,
            solver_version=version,
            objective_value=objective,
            primal_solution=primal,
            runtime_seconds=runtime,
            diagnostics=diagnostics,
            mip_dual_bound=bound,
            mip_node_count=int(model.getNNodes()),
            incumbent_available=primal is not None,
        )
    except Exception as exc:
        return _failure(
            request,
            WorkerFailureCode.SOLVER_ERROR,
            "EXCEPTION",
            f"Exception during SCIP solve: {type(exc).__name__}: {exc}",
            SolverTermination.NUMERICAL_ERROR,
            version,
        )


class ScipAdapter(SolverAdapter):
    """In-process SCIP adapter for linear MILP (see module docstring for scope)."""

    capabilities: frozenset[ProblemClass] = frozenset({ProblemClass.MILP})

    @property
    def name(self) -> str:
        return SOLVER_NAME

    def solve(self, request: WorkerRequest) -> WorkerResponse:
        return solve_with_scip(request)
