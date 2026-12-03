"""Problem feature analysis for adaptive engine selection.

`analyze` turns a lowered model into `ProblemFeatures`: kind, structural family, size class and the
numerical facts (coefficient range, exact CP-SAT convertibility) that selection needs. It reuses
`profile_model` from the router so the families used by the benchmark evidence and by the selector
are the same. Typed problems map to their kind directly (`typed_kind`).
"""

from __future__ import annotations

from dataclasses import dataclass

from qorvexa.problem_ir.canonical_lp import LoweredLP
from qorvexa.solver_fabric.cpsat_conversion import CpSatUnsupported, convert_to_cpsat
from qorvexa.solver_fabric.engine_registry import ProblemKind
from qorvexa.solver_fabric.solver_router import ModelProfile, profile_model
from qorvexa.solver_fabric.typed_problems import (
    MinCostFlowProblem,
    QuadraticProblem,
    RoutingProblem,
)

SMALL_MAX_VARIABLES = 100
MEDIUM_MAX_VARIABLES = 1000


@dataclass(frozen=True)
class ProblemFeatures:
    kind: ProblemKind
    family: str  # "LP" or a `ModelStructure` value: the key used by performance history
    size_class: str  # SMALL | MEDIUM | LARGE
    profile: ModelProfile
    pure_integer: bool
    max_abs_coefficient: float
    nonzeros: int
    cpsat_unsupported: str | None  # None = CP-SAT can represent the model exactly (or n/a)

    @property
    def summary(self) -> str:
        p = self.profile
        return (
            f"{self.kind.value}/{self.family}, {p.num_variables} vars "
            f"({p.num_binary}b/{p.num_integer}i/{p.num_continuous}c), {p.num_rows} rows, "
            f"{self.size_class}"
        )


def size_class(num_variables: int) -> str:
    if num_variables <= SMALL_MAX_VARIABLES:
        return "SMALL"
    return "MEDIUM" if num_variables <= MEDIUM_MAX_VARIABLES else "LARGE"


def analyze(ir: LoweredLP) -> ProblemFeatures:
    prof = profile_model(ir)
    kind = ProblemKind.MILP if ir.var_types else ProblemKind.LP
    pure_int = bool(ir.var_types) and prof.num_continuous == 0
    reason: str | None = None
    if pure_int:
        out = convert_to_cpsat(ir)
        reason = str(out) if isinstance(out, CpSatUnsupported) else None
    elif ir.var_types:
        reason = "CONTINUOUS_VARIABLE: mixed model"
    else:
        reason = "NOT_AN_INTEGER_MODEL: continuous LP"
    return ProblemFeatures(
        kind=kind,
        family="LP" if kind is ProblemKind.LP else prof.structure.value,
        size_class=size_class(ir.num_variables),
        profile=prof,
        pure_integer=pure_int,
        max_abs_coefficient=max((abs(v) for v in ir.values), default=0.0),
        nonzeros=len(ir.values),
        cpsat_unsupported=reason,
    )


def typed_kind(problem: object) -> ProblemKind:
    if isinstance(problem, MinCostFlowProblem):
        return ProblemKind.MIN_COST_FLOW
    if isinstance(problem, RoutingProblem):
        return ProblemKind.ROUTING
    if isinstance(problem, QuadraticProblem):
        return ProblemKind.QP
    raise TypeError(f"unsupported typed problem: {type(problem).__name__}")
