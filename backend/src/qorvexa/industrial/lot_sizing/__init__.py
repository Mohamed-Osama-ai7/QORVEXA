"""Phase 3 production-planning vertical slice: capacitated multi-period lot sizing.

Modules: ``model`` (validated exact input), ``formulation`` (IR compiler: deterministic and two-
stage
stochastic deterministic equivalent), ``methods`` (method selection, separate from engine
selection),
``solve`` (pipeline through the Solver Fabric), ``verify`` (independent check against the domain
data),
``stochastic`` (RP/EV/EEV/WS, VSS, EVPI). Advisory only; nothing here actuates equipment.
"""

from qorvexa.industrial.lot_sizing.methods import Method, MethodDecision, select_method
from qorvexa.industrial.lot_sizing.model import (
    LotSizingError,
    LotSizingProblem,
    Provenance,
    build_problem,
)
from qorvexa.industrial.lot_sizing.solve import PlanningResult, PlanStatus, solve_lot_sizing
from qorvexa.industrial.lot_sizing.verify import PlanVerification, ProductionPlan, verify_plan

__all__ = [
    "LotSizingError",
    "LotSizingProblem",
    "Method",
    "MethodDecision",
    "PlanStatus",
    "PlanVerification",
    "PlanningResult",
    "ProductionPlan",
    "Provenance",
    "build_problem",
    "select_method",
    "solve_lot_sizing",
    "verify_plan",
]
