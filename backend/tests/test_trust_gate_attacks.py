"""The original P0 attack cases, run through the real gate, the report builder and ``decide()``.

A1-A5, A10 and A11 (seven cases) were ADMITTED by the gate before this fix. A6-A9 are refused by the
result contract itself; A12 and A13 try to get around the contract. Product mix: the true optimum is
2600 at (20, 60), so every forged payload below is wrong by simple arithmetic.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from qorvexa.contracts.solver_runtime import (
    FarkasEvidence,
    GapEvidence,
    MathOutcome,
    SolverRuntimeResult,
    SolverTermination,
    UnboundedEvidence,
)
from qorvexa.contracts.solver_runtime import (
    VerificationClaimKind as K,
)
from qorvexa.industrial.decision_intelligence.models import Admitted, Rejection, ScenarioRun
from qorvexa.industrial.decision_intelligence.trust import admit
from qorvexa.industrial.production_planning import (
    CapacityChange,
    ReportStatus,
    build_production_report,
    compile_problem,
)
from tests.test_decision_intelligence import base_problem, decide, mk_run, model_of, scen
from tests.test_production_planning import evidence, solved_dto
from tests.test_result_recheck import exact_claim, rebuilt


def baseline() -> ScenarioRun:
    problem = base_problem()
    return mk_run("BASE", problem, compile_problem(problem), (20.0, 60.0), 2600.0)


def with_result(run: ScenarioRun, result: Any) -> ScenarioRun:
    return ScenarioRun(run.scenario_id, run.problem, run.formulation, result, run.model_sha256)


def point(run: ScenarioRun, x: tuple[float, float], objective: float) -> SolverRuntimeResult:
    """A result whose reported objective matches its (forged) point, with a genuine dual."""
    m = model_of(run.formulation)
    return solved_dto(m, x, m.variable_ids, objective)


def zeros_with_forged_gap(run: ScenarioRun) -> SolverRuntimeResult:
    m = model_of(run.formulation)
    generous = GapEvidence(
        model_sha256=m.model_sha256,
        policy_id="mine",
        primal_objective=0.0,
        dual_objective=2600.0,
        absolute_gap=2600.0,
        relative_gap=1.0,
        absolute_tolerance=1e9,
        relative_tolerance=1e9,
    )
    return rebuilt(point(run, (0.0, 0.0), 0.0), gap_evidence=generous)


def fabricated_infeasibility(run: ScenarioRun) -> SolverRuntimeResult:
    m = model_of(run.formulation)
    lowering, claim = evidence(m)
    return SolverRuntimeResult(
        outcome=MathOutcome.INFEASIBLE,
        solver_termination=SolverTermination.INFEASIBLE,
        claims=(claim, exact_claim(K.INFEASIBILITY)),
        lowering_evidence=lowering,
        infeasibility_evidence=FarkasEvidence(
            model_sha256=m.model_sha256,
            multipliers=dict.fromkeys(m.row_ids, "1"),
            certificate_value="1",
        ),
    )


def fabricated_unboundedness(run: ScenarioRun) -> SolverRuntimeResult:
    m = model_of(run.formulation)
    lowering, claim = evidence(m)
    return SolverRuntimeResult(
        outcome=MathOutcome.UNBOUNDED,
        solver_termination=SolverTermination.UNBOUNDED,
        claims=(claim, exact_claim(K.PRIMAL_FEASIBILITY), exact_claim(K.UNBOUNDEDNESS)),
        lowering_evidence=lowering,
        unbounded_evidence=UnboundedEvidence(
            model_sha256=m.model_sha256,
            feasible_anchor=dict.fromkeys(m.variable_ids, "0"),
            improving_ray=dict.fromkeys(m.variable_ids, "1"),
            objective_slope_min_form="-1",
        ),
    )


ADMITTED_BEFORE_THE_FIX: dict[str, Callable[[ScenarioRun], SolverRuntimeResult]] = {
    "A1_infeasible_times_ten": lambda r: point(r, (200.0, 600.0), 26000.0),
    "A2_negative_quantity": lambda r: point(r, (-5.0, 60.0), 1650.0),
    "A3_tiny_capacity_violation": lambda r: point(r, (20.001, 60.0), 2600.04),
    "A4_zeros_claimed_optimal": lambda r: point(r, (0.0, 0.0), 0.0),
    "A5_zeros_with_forged_gap_evidence": zeros_with_forged_gap,
    "A10_fabricated_infeasibility": fabricated_infeasibility,
    "A11_fabricated_unboundedness": fabricated_unboundedness,
}


def test_the_honest_result_is_admitted_with_its_own_verdict() -> None:
    verdict = admit(baseline())
    assert isinstance(verdict, Admitted)
    assert verdict.verification is not None and verdict.verification.code == "OK"


@pytest.mark.parametrize("name", sorted(ADMITTED_BEFORE_THE_FIX))
def test_a_formerly_admitted_forgery_is_rejected_everywhere(name: str) -> None:
    run = baseline()
    forged = ADMITTED_BEFORE_THE_FIX[name](run)
    verdict = admit(with_result(run, forged))
    assert isinstance(verdict, Rejection) and verdict.code == "UNVERIFIED_RESULT"
    assert run.model_sha256 is not None
    report = build_production_report(
        run.formulation.manifest,
        forged,
        expected_model_sha256=run.model_sha256,
        model=model_of(run.formulation),
    )
    assert report.status == ReportStatus.NO_VERIFIED_RECOMMENDATION
    assert report.quantities == ()


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"primal_solution": {"VAR-0001": 20.0}}, id="A6_missing_variable"),
        pytest.param(
            {"primal_solution": {"VAR-0001": 20.0, "VAR-0002": 60.0, "GHOST": 1.0}},
            id="A7_extra_variable",
        ),
        pytest.param(
            {"primal_solution": {"VAR-0001": float("nan"), "VAR-0002": 60.0}}, id="A8_nan"
        ),
        pytest.param({"objective_value": None}, id="A9_objective_omitted"),
    ],
)
def test_the_result_contract_refuses_malformed_values(changes: dict[str, Any]) -> None:
    honest = baseline().result
    assert honest is not None
    with pytest.raises(ValueError, match="validation error"):
        rebuilt(honest, **changes)


class Shifty:
    """A12/A13 helper: an honest primal on the first read, a forged one afterwards."""

    def __init__(self, honest: SolverRuntimeResult) -> None:
        self._honest = honest
        self._reads = 0

    @property
    def primal_solution(self) -> dict[str, float]:
        self._reads += 1
        factor = 1.0 if self._reads == 1 else 10.0
        assert self._honest.primal_solution is not None
        return {k: v * factor for k, v in self._honest.primal_solution.items()}

    def __getattr__(self, name: str) -> Any:
        return getattr(self._honest, name)


@pytest.mark.parametrize("case", ["A12_validator_bypass", "A13_shape_shifting_object"])
def test_getting_around_the_contract_is_rejected(case: str) -> None:
    run = baseline()
    honest = run.result
    assert honest is not None and honest.primal_solution is not None
    if case == "A12_validator_bypass":
        data = {name: getattr(honest, name) for name in SolverRuntimeResult.model_fields}
        data["claims"] = ()
        data["primal_solution"] = {k: v * 10 for k, v in honest.primal_solution.items()}
        sneaky: Any = SolverRuntimeResult.model_construct(**data)
    else:
        sneaky = Shifty(honest)
    verdict = admit(with_result(run, sneaky))
    assert isinstance(verdict, Rejection) and verdict.code == "MALFORMED_RESULT"


class TestDecideNeverUsesARejectedCandidate:
    def more_machine_time(self, x: tuple[float, float], objective: float) -> ScenarioRun:
        change = CapacityChange(resource_id="MACHINE", capacity="120")
        what_if = scen(base_problem(), "CANDIDATE", change)
        return mk_run("CANDIDATE", what_if.problem, what_if.formulation, x, objective)

    def test_a_genuine_improvement_is_still_compared_and_named(self) -> None:
        brief = decide(baseline(), [self.more_machine_time((40.0, 40.0), 2800.0)])
        assert not brief.rejected_scenarios
        assert brief.comparison is not None
        assert [c.scenario_id for c in brief.comparison.compared] == ["CANDIDATE"]
        assert "CANDIDATE" in brief.recommendation.model_dump_json()

    def test_a_forged_better_candidate_is_never_compared_ranked_or_recommended(self) -> None:
        forged = self.more_machine_time((400.0, 400.0), 28000.0)
        brief = decide(baseline(), [forged])
        assert [r.code for r in brief.rejected_scenarios] == ["UNVERIFIED_RESULT"]
        assert brief.comparison is not None and brief.comparison.compared == ()
        assert "CANDIDATE" not in brief.recommendation.model_dump_json()
        assert brief.ranking is not None
        assert "CANDIDATE" not in brief.ranking.model_dump_json()

    def test_a_feasible_but_unproven_candidate_is_not_recommended(self) -> None:
        good = self.more_machine_time((40.0, 40.0), 2800.0)
        assert good.result is not None
        unproven = SolverRuntimeResult(
            outcome=MathOutcome.UNKNOWN,
            solver_termination=SolverTermination.TIME_LIMIT,
            lowering_evidence=good.result.lowering_evidence,
            claims=(good.result.claims[0],),
            objective_value=2800.0,
            primal_solution=good.result.primal_solution,
        )
        brief = decide(baseline(), [with_result(good, unproven)])
        assert [r.code for r in brief.rejected_scenarios] == ["RESULT_UNKNOWN"]
        assert "CANDIDATE" not in brief.recommendation.model_dump_json()
