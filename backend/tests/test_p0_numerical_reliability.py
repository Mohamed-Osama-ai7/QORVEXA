"""L1, L3 and L6: tolerance feasibility needs a witness, optimality needs more than rounding
slack, and nothing uncertain is ever admitted. Expected verdicts follow from exact arithmetic."""

from __future__ import annotations

import random
from fractions import Fraction
from typing import Any

import pytest

from qorvexa.industrial.decision_intelligence import decide
from qorvexa.industrial.decision_intelligence.models import Rejection, ScenarioRun
from qorvexa.industrial.decision_intelligence.trust import admit
from qorvexa.industrial.governance.decisions import DecisionError, DecisionHistory, Verdict
from qorvexa.verification import recheck as recheck_module
from qorvexa.verification.recheck import (
    Certificate,
    Feasibility,
    Optimality,
    Recheck,
    VerdictStatus,
    recheck_result,
)
from qorvexa.verification.verifier import CanonicalRangedLP
from qorvexa.verification.witness import WitnessSearch, confirm, find_witness
from tests.feasibility_oracle import nearby_feasible_point_exists
from tests.random_near_tolerance import case
from tests.test_p0_audit_remediation import boxed
from tests.test_result_recheck import infeasible_case
from tests.test_result_recheck_numerics import FEASIBLE_ONLY, incumbent, model, solved

F = Fraction
TOL = F(1e-6)
Rows = list[tuple[dict[int, Fraction], Fraction | None, Fraction | None]]


def chain(gain: int, links: int, residual: float = 9e-7) -> tuple[CanonicalRangedLP, list[float]]:
    """x0 <= 0, x[i+1] <= gain*x[i], x >= 0: only the origin. Each row is off by ``residual``."""
    rows: Rows = [({0: F(1)}, None, F(0))]
    rows += [({i + 1: F(1), i: F(-gain)}, None, F(0)) for i in range(links)]
    x = [residual]
    for _ in range(links):
        x.append(gain * x[-1] + residual)
    return model([F(0)] * (links + 1), rows), x


def feasible_only(m: CanonicalRangedLP, x: list[float]) -> Recheck:
    objective = float(m.offset + sum((c * F(v) for c, v in zip(m.cost, x, strict=True)), F(0)))
    return recheck_result(m, incumbent(m, x, objective), FEASIBLE_ONLY)


def uncertain(check: Recheck) -> None:
    assert not check.accepted and check.status is VerdictStatus.NUMERICALLY_UNCERTAIN, check
    assert check.optimality is Optimality.NOT_ESTABLISHED
    assert check.certificate is Certificate.NONE
    assert "no exactly feasible point" in check.detail or "rounding slack" in check.detail


# ---------------------------------------------------------------------------- L1
@pytest.mark.parametrize(
    ("gain", "links"),
    [(1000, 5), (10, 6), (10, 12), (2, 40), (1, 52), (1, 200), (10**6, 3), (3, 30)],
)
def test_a_chain_far_from_the_only_solution_is_uncertain_on_both_paths(
    gain: int, links: int
) -> None:
    m, x = chain(gain, links)
    if max(x) > 1e15:
        pytest.skip("point outside the useful binary64 range")
    uncertain(feasible_only(m, x))
    uncertain(recheck_result(m, solved(m, x, 0.0, [0.0] * m.num_rows)))


@pytest.mark.parametrize(("gain", "links"), [(1000, 5), (1, 52)])
def test_the_exact_solution_of_a_chain_is_exact(gain: int, links: int) -> None:
    m, _ = chain(gain, links)
    check = recheck_result(m, solved(m, [0.0] * (links + 1), 0.0, [0.0] * m.num_rows))
    assert check.accepted and check.status is VerdictStatus.EXACT, check


@pytest.mark.parametrize("links", [1, 5, 20])
def test_a_chain_whose_accumulated_error_stays_small_is_within_tolerance(links: int) -> None:
    """Residual 1e-9 per row at gain 1: the origin is within (links+1)*1e-9 of the point."""
    m, x = chain(1, links, 1e-9)
    check = feasible_only(m, x)
    assert check.status is VerdictStatus.WITHIN_TOLERANCE, check
    assert check.witness_distance is not None and F(check.witness_distance) <= TOL


def test_a_poorly_conditioned_model_with_moderate_coefficients_is_uncertain() -> None:
    """x + y = 2 and x + 1.0001*y = 2.0001 only at (1, 1); (1.005, 0.995) is 0.005 away while
    both rows are within 5e-7. No coefficient exceeds 2."""
    rows: Rows = [
        ({0: F(1), 1: F(1)}, F(2), F(2)),
        ({0: F(1), 1: F(10001, 10000)}, F(20001, 10000), F(20001, 10000)),
    ]
    m = model([F(0), F(0)], rows)
    far = [1.005, 0.995 + 0.0]
    near = [1.0, 1.0]
    uncertain(feasible_only(m, far))
    assert feasible_only(m, near).status is VerdictStatus.EXACT


def test_large_coefficients_in_a_well_conditioned_model_are_not_flagged() -> None:
    """Coefficient spread 1e18 on separate columns: each is repaired on its own."""
    rows: Rows = [({0: F(10**12)}, None, F(10**12)), ({1: F(1, 10**6)}, None, F(1, 10**6))]
    m = model([F(0), F(0)], rows)
    # one binary64 step above 1: the first row is over by 2.2e-4, round-off at size 1e12
    check = feasible_only(m, [1.0 + 2.0**-52, 1.0 + 1e-9])
    assert check.status is VerdictStatus.WITHIN_TOLERANCE, check


@pytest.mark.parametrize("n", [200, 1500])
def test_a_large_sparse_model_gets_a_witness(n: int) -> None:
    """Flow balance x[i] - x[i+1] = 0 with x[0] = 5, each value off by about 1e-12."""
    rng = random.Random(7)  # noqa: S311 - seeded test data
    rows: Rows = [({0: F(1)}, F(5), F(5))]
    rows += [({i: F(1), i + 1: F(-1)}, F(0), F(0)) for i in range(n - 1)]
    x = [5.0 + rng.choice([-1, 0, 1]) * 1e-12 for _ in range(n)]
    check = feasible_only(model([F(0)] * n, rows), x)
    assert check.status is VerdictStatus.WITHIN_TOLERANCE, check


def test_redundant_violated_inequalities_do_not_force_a_contradiction() -> None:
    """x <= 1 and x <= 1 + 1e-9, both exceeded: making both tight at once is impossible, but
    meeting the tighter one satisfies the other."""
    rows: Rows = [({0: F(1)}, None, F(1)), ({0: F(1)}, None, F(1) + F(1, 10**9))]
    check = feasible_only(model([F(0)], rows), [1.0 + 3e-9])
    assert check.status is VerdictStatus.WITHIN_TOLERANCE, check


def test_an_exhausted_budget_is_uncertain_never_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("qorvexa.verification.witness.MAX_ACTIVE_ROWS", 1)
    big = 1_000_000_007  # no low-denominator rounding recovers 1/big
    rows: Rows = [({i: F(big)}, F(1), F(1)) for i in range(4)]
    check = feasible_only(model([F(0)] * 4, rows), [1 / big] * 4)
    uncertain(check)
    assert "budget" in check.detail


def test_a_witness_is_trusted_only_after_exact_confirmation() -> None:
    m, x = chain(1000, 5)
    exact_x = [F(v) for v in x]
    assert confirm(m, exact_x, exact_x, TOL) is None  # not exactly feasible
    assert confirm(m, exact_x, [F(0)] * 6, TOL) is None  # feasible but far away
    assert find_witness(m, exact_x, TOL).point is None


def test_nothing_accepted_disagrees_with_the_independent_oracle() -> None:
    rng = random.Random(11)  # noqa: S311 - seeded test data
    seen = {"accepted": 0, "not accepted": 0}
    for _ in range(600):
        m, x = case(rng)
        check = feasible_only(m, x)
        truth = nearby_feasible_point_exists(m, x, TOL)
        if check.accepted:
            assert truth, (m, x, check)
        seen["accepted" if check.accepted else "not accepted"] += 1
    assert min(seen.values()) > 100, seen


# ---------------------------------------------------------------------------- L3
def cancelling(offset: int, size: int) -> CanonicalRangedLP:
    """min offset + x0 - x1 with x0 - x1 >= 0 and both in [0, size]. Optimum: offset."""
    base = boxed(
        [F(1), F(-1)],
        [F(0), F(0)],
        [F(size), F(size)],
        [({0: F(1), 1: F(-1)}, F(0), None)],
        offset=F(offset),
    )
    return base


@pytest.mark.parametrize("offset", [0, 10**16, -(10**16)])
def test_cancellation_cannot_carry_a_suboptimal_point(offset: int) -> None:
    size = 10**16
    m = cancelling(offset, size)
    check = recheck_result(m, solved(m, [1e16, 1e16 - 4], float(offset + 4), [1.0]))
    assert not check.accepted, check
    assert check.status in {VerdictStatus.NUMERICALLY_UNCERTAIN, VerdictStatus.VERIFICATION_FAILED}


@pytest.mark.parametrize("offset", [0, 10**16])
def test_the_optimum_under_cancellation_is_accepted_and_enclosed(offset: int) -> None:
    m = cancelling(offset, 10**16)
    check = recheck_result(m, solved(m, [1e16, 1e16], float(offset), [1.0]))
    assert check.accepted, check
    assert check.optimum_lower is not None and check.optimum_upper is not None
    assert F(check.optimum_lower) <= offset <= F(check.optimum_upper)


@pytest.mark.parametrize("sense", ["minimize", "maximize"])
def test_the_enclosure_contains_the_true_optimum_in_the_original_sense(sense: str) -> None:
    """min x >= 3 (or max -x, the same model reported as maximization): optimum 3 or -3."""
    base = model([F(1)], [({0: F(1)}, F(3), None)])
    fields = {name: getattr(base, name) for name in base.__dataclass_fields__}
    m = CanonicalRangedLP(**{**fields, "original_sense": sense})
    optimum = F(-3) if sense == "maximize" else F(3)
    check = recheck_result(m, solved(m, [3.0], float(optimum), [1.0]))
    assert check.accepted, check
    assert check.optimum_lower is not None and check.optimum_upper is not None
    assert F(check.optimum_lower) <= optimum <= F(check.optimum_upper)
    partial = feasible_only_with(m, [4.0], float(-4 if sense == "maximize" else 4))
    one_sided = (partial.optimum_lower, partial.optimum_upper)
    assert one_sided == (("-4", None) if sense == "maximize" else (None, "4")), partial


def feasible_only_with(m: CanonicalRangedLP, x: list[float], objective: float) -> Recheck:
    return recheck_result(m, incumbent(m, x, objective), FEASIBLE_ONLY)


# ---------------------------------------------------------------------------- L6 and contract
def test_a_large_scale_bound_excess_is_within_tolerance_never_exact() -> None:
    m = boxed([F(1)], [F(0)], [F(10**12)], [])
    check = feasible_only(m, [1e12 + 4.8e-4])
    assert check.status is VerdictStatus.WITHIN_TOLERANCE, check
    assert check.feasibility is not Feasibility.EXACT
    assert (
        check.witness_distance is not None
        and F(check.witness_distance) == F(1e12 + 4.8e-4) - 10**12
    )


@pytest.mark.parametrize(
    ("excess", "status"),
    [(5e-7, VerdictStatus.WITHIN_TOLERANCE), (5e-6, VerdictStatus.VERIFICATION_FAILED)],
)
def test_near_tolerance_points(excess: float, status: VerdictStatus) -> None:
    m = model([F(1)], [({0: F(1)}, None, F(1))])
    assert feasible_only(m, [1.0 + excess]).status is status


def test_a_model_infeasible_by_less_than_the_tolerance_is_uncertain_not_feasible() -> None:
    """x <= 1 and x >= 1 + 1e-7: no point at all, yet each row is within tolerance."""
    rows: Rows = [({0: F(1)}, None, F(1)), ({0: F(1)}, F(1) + F(1, 10**7), None)]
    uncertain(feasible_only(model([F(1)], rows), [1.0]))


def test_infeasibility_needs_a_certificate() -> None:
    _, m, result = infeasible_case()
    check = recheck_result(m, result)
    assert check.status is VerdictStatus.INFEASIBLE, check


def test_every_status_is_refused_unless_established() -> None:
    m, x = chain(1000, 5)
    check = feasible_only(m, x)
    assert (check.accepted, check.feasibility) == (False, Feasibility.NUMERICALLY_UNCERTAIN)


# ------------------------------------------------------------------ governed decision flow
def uncertain_runs(monkeypatch: pytest.MonkeyPatch) -> tuple[ScenarioRun, list[ScenarioRun]]:
    """Real planning formulations whose points need a witness; the search then finds none."""
    from tests.test_decision_intelligence import mix_runs

    _, base, others = mix_runs()
    return nudged(base), list(others.values())


def nudged(run: ScenarioRun) -> ScenarioRun:
    """The same plan, off by one part in 1e12 (inside tolerance, not exactly feasible)."""
    result = run.result
    assert result is not None and result.primal_solution is not None
    primal = {k: v * (1 + 1e-12) for k, v in result.primal_solution.items()}
    fields = {name: getattr(result, name) for name in type(result).model_fields}
    return ScenarioRun(
        run.scenario_id,
        run.problem,
        run.formulation,
        type(result)(**{**fields, "primal_solution": primal}),
        run.model_sha256,
    )


def test_a_planning_result_within_tolerance_is_admitted_and_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base, _ = uncertain_runs(monkeypatch)
    admitted = admit(base)
    assert not isinstance(admitted, Rejection), admitted
    assert admitted.report.verification_status == "WITHIN_TOLERANCE"
    assert admitted.report.feasibility == "WITHIN_TOLERANCE"
    assert admitted.report.optimality == "NUMERICAL_GAP"
    assert admitted.report.optimum_lower and admitted.report.optimum_upper
    brief = decide(base, [])
    text = " ".join(brief.executive_summary)
    assert "within tolerance, not exact" in text, text
    (ref,) = brief.evidence
    assert "INDEPENDENT_GATE:status=WITHIN_TOLERANCE" in ref.verification_levels


def test_an_uncertain_baseline_cannot_be_recommended_or_approved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base, others = uncertain_runs(monkeypatch)
    monkeypatch.setattr(
        recheck_module, "find_witness", lambda *a: WitnessSearch(None, "forced for this test")
    )
    rejected = admit(base)
    assert isinstance(rejected, Rejection) and rejected.code == "NUMERICALLY_UNCERTAIN", rejected
    assert "not shown to be wrong" in rejected.reason
    brief = decide(base, others)
    assert brief.recommendation.status.value == "NO_VERIFIED_RECOMMENDATION"
    assert brief.recommendation.recommended_scenario_id is None
    assert "NUMERICALLY_UNCERTAIN" in brief.baseline_status
    approve: dict[str, Any] = {
        "brief": brief,
        "session_id": "S",
        "formulation_record_sha256": "0" * 64,
        "principal": approver(),
        "verdict": Verdict.APPROVED,
        "scenario_id": "BASE",
        "acknowledged": frozenset(brief.recommendation.unresolved_assumptions),
        "reason": "SYNTHETIC attempt to approve an uncertain result",
        "recorded_at": "2026-11-28T00:00:00+00:00",
        "brief_created_by": "someone-else",
        "allow_self_approval": False,
    }
    with pytest.raises(DecisionError, match="NOT_APPROVABLE"):
        DecisionHistory().record(**approve)


def test_an_uncertain_scenario_is_never_ranked(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.test_decision_intelligence import mix_runs

    _, base, others = mix_runs()
    monkeypatch.setattr(
        recheck_module, "find_witness", lambda *a: WitnessSearch(None, "forced for this test")
    )
    brief = decide(base, [nudged(others["MACH120"])])  # the baseline itself is exact
    assert [r.code for r in brief.rejected_scenarios] == ["NUMERICALLY_UNCERTAIN"]
    assert brief.recommendation.recommended_scenario_id != "MACH120"
    assert brief.recommendation.coverage.rejected_untrusted == 1


def approver() -> Any:
    from qorvexa.industrial.formulation import ActorKind
    from qorvexa.industrial.governance.authz import Principal, Role

    return Principal("ari", ActorKind.HUMAN, frozenset({Role.APPROVER}))
