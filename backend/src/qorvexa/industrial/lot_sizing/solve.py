"""Lot-sizing execution pipeline (advisory only; nothing here acts on equipment).

    validated problem -> method selection -> formulation -> engine selection + execution (Solver
    Fabric) -> independent plan verification against the domain data -> KPIs -> recommendation that
    always requires human approval.

The Solver Fabric already verifies each engine's answer against the compiled model; this module adds
a second, independent check against the industrial data (``verify.py``). A plan is recommended only
when both hold and the recomputed cost matches the solver's objective.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Final

from qorvexa.contracts.solver_port import PlanningSolverOutcome, PlanningSolverPort
from qorvexa.contracts.solver_runtime import SolverRuntimeResult
from qorvexa.industrial.lot_sizing.formulation import LotSizingFormulation, VarKind, formulate
from qorvexa.industrial.lot_sizing.methods import Method, MethodDecision, select_method
from qorvexa.industrial.lot_sizing.model import LotSizingProblem
from qorvexa.industrial.lot_sizing.verify import PlanVerification, ProductionPlan, verify_plan

OBJECTIVE_MATCH_TOL: Final = 1e-6  # relative, between the solver objective and the recomputed cost


class PlanStatus:
    VERIFIED_PLAN = "VERIFIED_PLAN"  # feasible on the domain data, cost recomputed and matching
    REFUSED = "REFUSED"  # method could not represent the model; nothing was solved
    INFEASIBLE_REPORTED = "INFEASIBLE_REPORTED"  # solver/fabric reports no feasible plan
    NO_VERIFIED_PLAN = (
        "NO_VERIFIED_PLAN"  # anything else: failure, timeout without incumbent, mismatch
    )


@dataclass(frozen=True)
class Recommendation:
    summary: tuple[str, ...]
    requires_human_approval: bool = True  # always: QORVEXA is advisory and never actuates
    actuation: None = None


@dataclass(frozen=True)
class PlanningResult:
    problem_id: str
    status: str
    method: MethodDecision
    formulation: LotSizingFormulation | None
    engine: str | None
    engine_selection_reason: str | None
    engine_candidates: tuple[str, ...]
    rejected_engines: tuple[tuple[str, str], ...]
    solver_outcome: str | None  # the fabric's MathOutcome value
    optimality: str  # how optimality is known; never upgraded here
    solver_objective: float | None
    plan: ProductionPlan | None
    verification: PlanVerification | None
    recommendation: Recommendation | None
    notes: tuple[str, ...] = field(default=())

    @property
    def verified_cost(self) -> Fraction | None:
        return None if self.verification is None else self.verification.total_cost


def _optimality(res: SolverRuntimeResult | None) -> tuple[str | None, str]:
    if res is None:
        return None, "NONE"
    md = dict(res.metadata)
    o = res.outcome.value
    if md.get("problem_class") == "MILP" or "milp_status" in md:
        status = md.get("optimality_status", "NOT_PROVEN")
        gap = md.get("mip_relative_gap", "?")
        return o, f"MILP {status} (solver-reported, relative gap {gap})"
    if o == "SOLVED":
        return o, "LP optimum verified by the fabric (primal/dual numerical gap)"
    return o, "NONE"


def extract_plan(form: LotSizingFormulation, primal: Any) -> ProductionPlan:
    prod: dict[tuple[str, str, int], float] = {}
    setups: dict[tuple[str, str, int], float] = {}
    for vid, key in form.variables.items():
        if key.kind not in (VarKind.PRODUCTION, VarKind.SETUP):
            continue
        if key.machine is None:  # pragma: no cover - the formulation always sets it for x and y
            raise ValueError(f"variable {vid} has no machine")
        target = prod if key.kind is VarKind.PRODUCTION else setups
        target[(key.product, key.machine, key.period)] = float(primal[vid])
    return ProductionPlan.from_floats(prod, setups)


def solve_lot_sizing(
    problem: LotSizingProblem,
    *,
    method: Method | None = None,
    solver: PlanningSolverPort,
) -> PlanningResult:
    decision = select_method(problem, method)
    if decision.refused:
        return PlanningResult(
            problem_id=problem.problem_id,
            status=PlanStatus.REFUSED,
            method=decision,
            formulation=None,
            engine=None,
            engine_selection_reason=None,
            engine_candidates=(),
            rejected_engines=(),
            solver_outcome=None,
            optimality="NONE",
            solver_objective=None,
            plan=None,
            verification=None,
            recommendation=None,
            notes=(decision.reason,),
        )
    stochastic = decision.method is Method.TWO_STAGE_STOCHASTIC_DE
    form = formulate(problem, stochastic=stochastic)
    outcome: PlanningSolverOutcome = solver.solve_json(
        form.spec_json, f"lot-sizing-{problem.problem_id}"
    )
    engine = outcome.engine
    res = outcome.result
    mo, optimality = _optimality(res)
    common: dict[str, Any] = {
        "problem_id": problem.problem_id,
        "method": decision,
        "formulation": form,
        "engine": engine,
        "engine_selection_reason": outcome.selection_reason,
        "engine_candidates": outcome.candidate_engines,
        "rejected_engines": outcome.rejected_engines,
        "solver_outcome": mo,
        "optimality": optimality,
    }
    primal = None if res is None else res.primal_solution
    if res is None or primal is None or not outcome.is_feasible:
        status = (
            PlanStatus.INFEASIBLE_REPORTED if mo == "INFEASIBLE" else PlanStatus.NO_VERIFIED_PLAN
        )
        detail = "" if res is None else (res.failure_details or "")
        return PlanningResult(
            **common,
            status=status,
            solver_objective=None,
            plan=None,
            verification=None,
            recommendation=None,
            notes=(f"stop: {outcome.stop_reason}", detail),
        )
    plan = extract_plan(form, primal)
    # verify against the problem the plan was solved for: with scenarios this is the expected cost
    check = verify_plan(problem if stochastic else problem.with_demand(problem.demand, ""), plan)
    solver_obj = outcome.objective
    notes: list[str] = []
    ok = check.feasible
    if ok and solver_obj is not None and check.total_cost is not None:
        diff = abs(float(check.total_cost) - solver_obj)
        if diff > OBJECTIVE_MATCH_TOL * max(1.0, abs(solver_obj)):
            ok = False
            notes.append(
                f"OBJECTIVE_MISMATCH: recomputed {float(check.total_cost)!r} "
                f"vs solver {solver_obj!r}"
            )
    if not ok:
        notes.extend(check.violations)
        return PlanningResult(
            **common,
            status=PlanStatus.NO_VERIFIED_PLAN,
            solver_objective=solver_obj,
            plan=plan,
            verification=check,
            recommendation=None,
            notes=tuple(notes),
        )
    return PlanningResult(
        **common,
        status=PlanStatus.VERIFIED_PLAN,
        solver_objective=solver_obj,
        plan=plan,
        verification=check,
        recommendation=_recommend(problem, check, optimality, stochastic),
        notes=tuple(notes),
    )


def _recommend(
    problem: LotSizingProblem, v: PlanVerification, optimality: str, stochastic: bool
) -> Recommendation:
    c = v.cost
    if c is None:  # pragma: no cover - verify_plan always returns a cost
        raise ValueError("verification carries no cost")
    lines = [
        f"{'Expected' if stochastic else 'Total'} cost {float(c.total):.2f} {problem.currency} "
        f"(production {float(c.production):.2f}, energy {float(c.energy):.2f}, "
        f"setups {float(c.setup):.2f}, holding {float(c.holding):.2f}, "
        f"backlog {float(c.backlog):.2f}); recomputed independently from the input data.",
        f"Optimality: {optimality}.",
    ]
    busy = sorted(
        ((u, k) for k, u in v.utilization.items() if u >= Fraction(99, 100)), reverse=True
    )
    if busy:
        lines.append(
            "At or near capacity: "
            + ", ".join(f"{m} in period {t}" for _, (m, t) in busy[:8])
            + "."
        )
    if v.fill_rate is not None:
        lines.append(f"On-time fill rate {float(v.fill_rate):.1%}.")
    if problem.provenance.value == "SYNTHETIC":
        lines.append("Input data is SYNTHETIC; this plan is not a factory recommendation.")
    lines.append("Advisory only: requires human review and approval before any execution.")
    return Recommendation(tuple(lines))
