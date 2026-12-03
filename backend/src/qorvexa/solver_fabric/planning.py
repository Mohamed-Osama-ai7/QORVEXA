"""Composition helper: the adaptive orchestrator configured for planning models.

Lives in ``solver_fabric`` so that domain packages (``industrial.lot_sizing``) never import the
concrete fabric: they receive a ``PlanningSolverPort`` from the composition root.
"""

from __future__ import annotations

from typing import Final

from qorvexa.solver_fabric.adaptive_orchestrator import AdaptiveConfig, AdaptiveOrchestrator, Budget
from qorvexa.solver_fabric.adaptive_selector import SelectionPolicy
from qorvexa.solver_fabric.engine_registry import EngineRegistry
from qorvexa.solver_fabric.execution import SolverAdmission
from qorvexa.solver_fabric.orchestrator import OrchestratorConfig
from qorvexa.solver_fabric.worker_contract import SolverOptions

PLANNING_FEASIBILITY_TOLERANCE: Final = 1e-9  # requested from the engine; verification unchanged


def planning_orchestrator(
    preference: str | None = None,
    deadline_seconds: float = 60.0,
    registry: EngineRegistry | None = None,
    admission: SolverAdmission | None = None,
) -> AdaptiveOrchestrator:
    """Fabric orchestrator for planning models.

    HiGHS accepts a MIP solution within ``mip_feasibility_tolerance`` (default 1e-6), which equals
    the verifier's own row tolerance, so a solution it calls feasible can sit exactly on the
    verifier's limit and be refused. The typed ``SolverOptions`` request tighter tolerances; the
    verifier policy is untouched.
    """
    cfg = AdaptiveConfig(
        policy=SelectionPolicy(preference=preference),
        budget=Budget(deadline_seconds, 1),
        orchestrator=OrchestratorConfig(
            solver_options=SolverOptions(
                primal_feasibility_tolerance=PLANNING_FEASIBILITY_TOLERANCE,
                mip_feasibility_tolerance=PLANNING_FEASIBILITY_TOLERANCE,
            )
        ),
    )
    return AdaptiveOrchestrator(registry or EngineRegistry.default(), None, cfg, admission)
