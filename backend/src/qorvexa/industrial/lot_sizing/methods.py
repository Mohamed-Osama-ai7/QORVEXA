"""Optimization-method selection for lot sizing, kept separate from solver-engine selection.

Three distinct decisions are made in order, each recorded with its reasons:

1. *formulation* (``formulation.py``): which mathematical model represents the industrial problem;
2. *method* (this module): how that model is attacked (a monolithic LP or MILP solve, or the
   deterministic equivalent of a two-stage stochastic program) and which assumptions that requires;
3. *engine* (``solver_fabric.adaptive_selector``): which installed engine can represent the
   resulting model exactly and, among those, which one evidence prefers.

A method is never silently weakened: an LP is never used for a model that needs setup binaries, a
deterministic method on scenario data is used only on explicit request (and then says it ignores the
uncertainty), and a model too large for monolithic solving is refused with the method it would need
(decomposition, not implemented yet) instead of being solved approximately.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from qorvexa.industrial.lot_sizing.model import LotSizingProblem

# The strict ingress refuses documents over 1 MB; a lot-sizing term costs ~110 bytes of JSON.
MAX_MONOLITHIC_VARIABLES: Final = 4_000


class Method(StrEnum):
    DETERMINISTIC_LP = "DETERMINISTIC_LP"
    DETERMINISTIC_MILP = "DETERMINISTIC_MILP"
    TWO_STAGE_STOCHASTIC_DE = (
        "TWO_STAGE_STOCHASTIC_DE"  # deterministic equivalent, solved monolithically
    )


@dataclass(frozen=True)
class MethodDecision:
    method: Method | None  # None = refused
    reason: str
    rationale: tuple[str, ...]
    assumptions: tuple[str, ...]
    rejected: tuple[tuple[Method, str], ...]
    estimated_variables: int

    @property
    def refused(self) -> bool:
        return self.method is None


def estimate_variables(problem: LotSizingProblem, stochastic: bool) -> int:
    horizon = problem.periods
    setup_routes = sum(1 for r in problem.routes if r.setup_cost > 0 or r.setup_time > 0)
    scen = len(problem.scenarios) if stochastic else 1
    return (
        horizon * (len(problem.routes) + setup_routes) + 2 * horizon * len(problem.products) * scen
    )


_COMMON: Final = (
    "all costs, times and demands are exact, non-negative data (validated)",
    "holding and backlog costs are non-negative, so holding stock and backlog at once is dominated",
    "production above a product's largest total demand in one period is dominated (big-M bound)",
)


def select_method(problem: LotSizingProblem, requested: Method | None = None) -> MethodDecision:
    rejected: list[tuple[Method, str]] = []
    has_scen = bool(problem.scenarios)
    deterministic = Method.DETERMINISTIC_MILP if problem.needs_setups else Method.DETERMINISTIC_LP
    if problem.needs_setups:
        rejected.append(
            (
                Method.DETERMINISTIC_LP,
                "setup costs/times need binary setup decisions; an LP would relax them",
            )
        )
    else:
        rejected.append(
            (Method.DETERMINISTIC_MILP, "no route has a setup cost or time; the model is a pure LP")
        )
    if not has_scen:
        rejected.append((Method.TWO_STAGE_STOCHASTIC_DE, "no demand scenarios were supplied"))

    def refuse(reason: str, detail: str, est: int) -> MethodDecision:
        return MethodDecision(None, reason, (detail,), (), tuple(rejected), est)

    if requested is not None:
        if any(m is requested for m, _ in rejected):
            why = next(w for m, w in rejected if m is requested)
            return refuse("REQUESTED_METHOD_CANNOT_REPRESENT_MODEL", f"{requested.value}: {why}", 0)
        chosen = requested
    else:
        chosen = Method.TWO_STAGE_STOCHASTIC_DE if has_scen else deterministic

    stochastic = chosen is Method.TWO_STAGE_STOCHASTIC_DE
    est = estimate_variables(problem, stochastic)
    if est > MAX_MONOLITHIC_VARIABLES:
        need = (
            "scenario decomposition (progressive hedging / L-shaped)"
            if stochastic
            else "decomposition or rolling horizon"
        )
        return refuse(
            "MODEL_TOO_LARGE_FOR_MONOLITHIC_SOLVE",
            f"about {est} variables exceed the monolithic limit {MAX_MONOLITHIC_VARIABLES}; needs "
            f"{need} (not implemented)",
            est,
        )

    rationale: list[str] = []
    assumptions = list(_COMMON)
    if stochastic:
        rejected.append(
            (deterministic, "would ignore the demand scenarios (available on explicit request)")
        )
        rationale.append(
            f"{len(problem.scenarios)} demand scenarios: production and setups are decided before "
            "demand is known"
        )
        rationale.append(
            "deterministic equivalent is small enough to solve monolithically and keeps one "
            "exact model"
        )
        assumptions.append(
            "first stage = production and setups for every period; recourse = inventory and backlog"
        )
        assumptions.append(
            "relatively complete recourse: end backlog allowed and no storage limit (validated)"
        )
    else:
        if has_scen:
            rationale.append(
                "deterministic method requested on scenario data: uses the base demand and "
                "ignores the uncertainty"
            )
        rationale.append(
            "binary setup decisions required"
            if problem.needs_setups
            else "no setup decisions: linear program"
        )
    if not stochastic:
        rejected = [(m, w) for m, w in rejected if m is not chosen]
    reason = "REQUESTED" if requested is not None else "STRUCTURE"
    return MethodDecision(
        chosen, reason, tuple(rationale), tuple(assumptions), tuple(rejected), est
    )
