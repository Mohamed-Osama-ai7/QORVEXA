"""The adaptive fabric speaks ``SolverPort``; the lot-sizing domain trusts only what it re-verifies.

Real engines are used for the positive cases. The fakes below wrap a real outcome and change one
claim, to pin down which claims the domain re-checks (feasibility flag, objective) and that a
rejected model reports no hash and no engine.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from qorvexa.contracts.solver_execution import CancelToken, ExecutionState
from qorvexa.contracts.solver_port import PlanningSolverOutcome, PlanningSolverPort, SolverPort
from qorvexa.industrial.lot_sizing import PlanStatus
from qorvexa.industrial.lot_sizing.formulation import formulate
from qorvexa.industrial.lot_sizing.solve import solve_lot_sizing
from qorvexa.solver_fabric import LPOrchestrator
from qorvexa.solver_fabric.highs_adapter import HighsAdapter
from qorvexa.solver_fabric.planning import planning_orchestrator
from tests.test_lot_sizing import capacitated


def _spec_json() -> str:
    return formulate(capacitated(1), stochastic=False).spec_json


def test_adaptive_orchestrator_satisfies_both_ports() -> None:
    adaptive = planning_orchestrator()
    as_solver_port: SolverPort = adaptive  # static check by mypy; runtime check below
    as_planning_port: PlanningSolverPort = adaptive
    assert as_solver_port is as_planning_port


def test_adaptive_outcome_binds_the_same_model_hash_as_the_single_engine_pipeline() -> None:
    raw = _spec_json()
    adaptive = planning_orchestrator().solve_json(raw, "t1")
    single = LPOrchestrator(HighsAdapter()).solve_json(raw, "t2")
    assert adaptive.model_sha256 is not None
    assert adaptive.model_sha256 == single.model_sha256
    assert adaptive.engine is not None
    assert adaptive.is_feasible
    assert adaptive.result is not None and adaptive.result.primal_solution is not None


def test_a_rejected_model_reports_no_hash_no_engine_and_is_not_feasible() -> None:
    out = planning_orchestrator().solve_json('{"not": "a problem"}', "bad")
    assert out.model_sha256 is None
    assert out.engine is None
    assert out.objective is None
    assert not out.is_feasible
    assert out.result is not None  # the rejection is reported in the result, never raised


@dataclass(frozen=True)
class Tampered:
    """A real outcome with one claim replaced."""

    inner: PlanningSolverOutcome
    feasible: bool | None = None
    objective_shift: float = 0.0

    @property
    def result(self) -> Any:
        return self.inner.result

    @property
    def model_sha256(self) -> str | None:
        return self.inner.model_sha256

    @property
    def engine(self) -> str | None:
        return self.inner.engine

    @property
    def objective(self) -> float | None:
        o = self.inner.objective
        return None if o is None else o + self.objective_shift

    @property
    def is_feasible(self) -> bool:
        return self.inner.is_feasible if self.feasible is None else self.feasible

    @property
    def selection_reason(self) -> str | None:
        return self.inner.selection_reason

    @property
    def candidate_engines(self) -> tuple[str, ...]:
        return self.inner.candidate_engines

    @property
    def rejected_engines(self) -> tuple[tuple[str, str], ...]:
        return self.inner.rejected_engines

    @property
    def stop_reason(self) -> str:
        return self.inner.stop_reason

    @property
    def execution_state(self) -> ExecutionState:
        return self.inner.execution_state


@dataclass
class Wrapping:
    real: PlanningSolverPort
    feasible: bool | None = None
    objective_shift: float = 0.0

    def solve_json(
        self, raw: bytes | str, job_id: str | None = None, *, cancel: CancelToken | None = None
    ) -> Tampered:
        return Tampered(
            self.real.solve_json(raw, job_id, cancel=cancel), self.feasible, self.objective_shift
        )


def test_untampered_port_gives_a_verified_plan() -> None:
    r = solve_lot_sizing(capacitated(1), solver=Wrapping(planning_orchestrator()))
    assert r.status == PlanStatus.VERIFIED_PLAN
    assert r.verification is not None and r.verification.feasible


def test_a_solver_claiming_no_feasible_incumbent_yields_no_plan() -> None:
    r = solve_lot_sizing(capacitated(1), solver=Wrapping(planning_orchestrator(), feasible=False))
    assert r.status == PlanStatus.NO_VERIFIED_PLAN
    assert r.recommendation is None


def test_an_objective_that_does_not_match_the_recomputed_cost_is_refused() -> None:
    r = solve_lot_sizing(
        capacitated(1), solver=Wrapping(planning_orchestrator(), objective_shift=1000.0)
    )
    assert r.status == PlanStatus.NO_VERIFIED_PLAN
    assert any("OBJECTIVE_MISMATCH" in n for n in r.notes)
    assert r.recommendation is None
