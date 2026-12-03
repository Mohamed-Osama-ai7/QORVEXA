"""Value of the stochastic solution for two-stage lot sizing under demand uncertainty.

Standard quantities (Birge and Louveaux, *Introduction to Stochastic Programming*, ch. 4):

* RP  - optimal expected cost of the recourse problem (deterministic equivalent).
* EV  - optimal cost of the deterministic problem on the expected demand.
* EEV - expected cost of the EV plan when demand turns out as the scenarios say.
* WS  - wait-and-see: expected cost if each scenario were known before planning.
* VSS = EEV - RP >= 0 (value of modelling the uncertainty), EVPI = RP - WS >= 0 (value of perfect
  information); WS <= RP <= EEV holds for exact optima.

Every cost below is recomputed by ``verify_plan`` from the input data (closed-form recourse), never
taken from a solver. MILP solves stop at a relative gap (default 1e-4), so each inequality is
checked with that tolerance and the report says whether it held; a violation beyond the gap is
reported, not hidden.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from qorvexa.contracts.solver_port import PlanningSolverPort
from qorvexa.industrial.lot_sizing.methods import Method
from qorvexa.industrial.lot_sizing.model import LotSizingProblem
from qorvexa.industrial.lot_sizing.solve import PlanningResult, PlanStatus, solve_lot_sizing
from qorvexa.industrial.lot_sizing.verify import ProductionPlan, verify_plan


@dataclass(frozen=True)
class StochasticAnalysis:
    rp: Fraction
    ev: Fraction
    eev: Fraction
    ws: Fraction
    vss: Fraction
    evpi: Fraction
    relations_hold: bool  # WS <= RP <= EEV within the MILP gap tolerance
    tolerance: Fraction
    recourse: PlanningResult
    expected_value: PlanningResult
    scenario_results: tuple[PlanningResult, ...]
    notes: tuple[str, ...]


class StochasticAnalysisError(RuntimeError):
    pass


def analyze_value_of_stochastic_solution(
    problem: LotSizingProblem,
    *,
    solver: PlanningSolverPort,
    relative_tolerance: Fraction = Fraction(1, 10**4),
) -> StochasticAnalysis:
    if not problem.scenarios:
        raise StochasticAnalysisError("the problem has no demand scenarios")
    rp_res = solve_lot_sizing(problem, method=Method.TWO_STAGE_STOCHASTIC_DE, solver=solver)
    _, rp = _require(rp_res, "recourse problem")
    det = Method.DETERMINISTIC_MILP if problem.needs_setups else Method.DETERMINISTIC_LP
    ev_problem = problem.with_demand(problem.mean_demand(), "-EV")
    ev_res = solve_lot_sizing(ev_problem, method=det, solver=solver)
    ev_plan, ev = _require(ev_res, "expected-value problem")
    eev_check = verify_plan(problem, ev_plan)  # EV plan evaluated on the scenarios (exact)
    if not eev_check.feasible or eev_check.total_cost is None:
        raise StochasticAnalysisError(
            f"EV plan is not admissible on the scenarios: {eev_check.violations}"
        )
    ws = Fraction(0)
    scen_res: list[PlanningResult] = []
    for s in problem.scenarios:
        r = solve_lot_sizing(problem.with_demand(s.demand, f"-{s.id}"), method=det, solver=solver)
        _, cost_s = _require(r, f"scenario {s.id}")
        ws += s.probability * cost_s
        scen_res.append(r)
    eev = eev_check.total_cost
    tol = relative_tolerance * max(Fraction(1), abs(rp))
    holds = ws <= rp + tol and rp <= eev + tol
    notes = []
    if not holds:
        notes.append(
            "WS <= RP <= EEV violated beyond the gap tolerance: a solve did not reach its gap"
        )
    return StochasticAnalysis(
        rp=rp,
        ev=ev,
        eev=eev,
        ws=ws,
        vss=eev - rp,
        evpi=rp - ws,
        relations_hold=holds,
        tolerance=tol,
        recourse=rp_res,
        expected_value=ev_res,
        scenario_results=tuple(scen_res),
        notes=tuple(notes),
    )


def _require(r: PlanningResult, what: str) -> tuple[ProductionPlan, Fraction]:
    """The verified plan and its independently recomputed cost, or an error naming the solve."""
    if r.status != PlanStatus.VERIFIED_PLAN or r.plan is None or r.verified_cost is None:
        raise StochasticAnalysisError(f"{what}: {r.status} {r.notes}")
    return r.plan, r.verified_cost
