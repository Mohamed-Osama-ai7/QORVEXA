"""Adversarial tests for the independent result re-verification gate.

Every result here is built by hand, so its verification claims are exactly what a dishonest
producer could write. No solver or orchestrator code under test produces the expected answers:
the optima are stated analytically (product mix: 2600 at (20, 60)).
"""

from __future__ import annotations

import dataclasses
from fractions import Fraction
from typing import Any

import pytest

from qorvexa.contracts.solver_runtime import (
    FarkasEvidence,
    MathOutcome,
    SolverRuntimeResult,
    SolverTermination,
    UnboundedEvidence,
    VerificationClaim,
)
from qorvexa.contracts.solver_runtime import (
    VerificationClaimKind as K,
)
from qorvexa.contracts.solver_runtime import (
    VerificationLevel as L,
)
from qorvexa.contracts.solver_runtime import (
    VerificationStatus as S,
)
from qorvexa.industrial.production_planning import ReportStatus, build_production_report
from qorvexa.solver_fabric import CANONICALIZED_INPUT_VALUES
from qorvexa.verification.recheck import Certificate, Feasibility, Optimality, recheck_result
from qorvexa.verification.verifier import find_interval_conflict
from tests.test_production_planning import (
    canon,
    doc,
    evidence,
    example_min_cost,
    example_product_mix,
    solved_dto,
)

OPTIMUM = (20.0, 60.0)


def rebuilt(result: SolverRuntimeResult, **changes: Any) -> SolverRuntimeResult:
    data = {name: getattr(result, name) for name in SolverRuntimeResult.model_fields}
    data.update(changes)
    return SolverRuntimeResult(**data)


def revised(part: Any, **changes: Any) -> Any:
    """A new, validated instance of a frozen contract object with some fields changed."""
    data = {name: getattr(part, name) for name in type(part).model_fields}
    data.update(changes)
    return type(part)(**data)


def exact_claim(kind: K) -> VerificationClaim:
    return VerificationClaim(
        claim_kind=kind,
        status=S.VERIFIED,
        level=L.EXACT_RATIONAL,
        exactness_scope=CANONICALIZED_INPUT_VALUES,
    )


def mix() -> tuple[Any, Any]:
    return canon(example_product_mix())


def solved(model: Any, x: tuple[float, ...], objective: float) -> SolverRuntimeResult:
    return solved_dto(model, x, model.variable_ids, objective)


def report_for(compiled: Any, model: Any, result: SolverRuntimeResult) -> Any:
    return build_production_report(
        compiled.manifest, result, expected_model_sha256=model.model_sha256, model=model
    )


def infeasible_case() -> tuple[Any, Any, SolverRuntimeResult]:
    raw = example_min_cost()
    raw["resources"][0]["capacity"] = "15"
    compiled, model = canon(raw)
    verdict = find_interval_conflict(model)
    assert verdict is not None and verdict.certificate_value is not None
    lowering, claim = evidence(model)
    result = SolverRuntimeResult(
        outcome=MathOutcome.INFEASIBLE,
        solver_termination=SolverTermination.INFEASIBLE,
        claims=(claim, exact_claim(K.INFEASIBILITY)),
        lowering_evidence=lowering,
        infeasibility_evidence=FarkasEvidence(
            model_sha256=model.model_sha256,
            multipliers={
                r: str(y) for r, y in zip(model.row_ids, verdict.multipliers, strict=True)
            },
            certificate_value=str(verdict.certificate_value),
        ),
    )
    return compiled, model, result


def unbounded_case(ray: str = "1") -> tuple[Any, SolverRuntimeResult]:
    """max x with x >= 0 and a row -x <= 100: every x >= 0 is feasible."""
    raw = doc("MAXIMIZE_MARGIN", [("A", "1", "0", None)], [("R", "100")], {("R", "A"): "1"})
    _, bounded = canon(raw)
    model = dataclasses.replace(bounded, rows=(((0, Fraction(-1)),),))
    lowering, claim = evidence(model)
    (var,) = model.variable_ids
    result = SolverRuntimeResult(
        outcome=MathOutcome.UNBOUNDED,
        solver_termination=SolverTermination.UNBOUNDED,
        claims=(claim, exact_claim(K.PRIMAL_FEASIBILITY), exact_claim(K.UNBOUNDEDNESS)),
        lowering_evidence=lowering,
        unbounded_evidence=UnboundedEvidence(
            model_sha256=model.model_sha256,
            feasible_anchor={var: "0"},
            improving_ray={var: ray},
            objective_slope_min_form="-1",
        ),
    )
    return model, result


class TestValidResultsAreAccepted:
    def test_a_true_lp_optimum_is_feasible_with_a_numerical_gap(self) -> None:
        compiled, model = mix()
        result = solved(model, OPTIMUM, 2600.0)
        check = recheck_result(model, result)
        assert check.accepted and check.code == "OK"
        assert check.feasibility is Feasibility.EXACT
        assert check.optimality is Optimality.NUMERICAL_GAP
        assert check.certificate is Certificate.NONE
        report = report_for(compiled, model, result)
        assert report.status == ReportStatus.VERIFIED_NUMERICAL_SOLUTION

    def test_an_exact_farkas_certificate_is_accepted(self) -> None:
        compiled, model, result = infeasible_case()
        check = recheck_result(model, result)
        assert check.accepted and check.certificate is Certificate.EXACT_INFEASIBILITY
        assert check.optimality is Optimality.NOT_ESTABLISHED
        assert report_for(compiled, model, result).status == ReportStatus.INFEASIBLE_VERIFIED

    def test_an_exact_anchor_and_ray_are_accepted(self) -> None:
        model, result = unbounded_case()
        check = recheck_result(model, result)
        assert check.accepted and check.certificate is Certificate.EXACT_UNBOUNDEDNESS

    def test_a_wrong_reported_number_alone_is_flagged_not_trusted(self) -> None:
        compiled, model = mix()
        report = report_for(compiled, model, solved(model, OPTIMUM, 9999.0))
        assert report.status == ReportStatus.NO_VERIFIED_RECOMMENDATION
        assert report.objective_value == 2600 and report.objective_matches_runtime is False


class TestForgedOrInsufficientResultsAreRefused:
    @pytest.mark.parametrize(
        ("x", "objective", "code"),
        [
            ((200.0, 600.0), 26000.0, "PRIMAL_INFEASIBLE"),
            ((10.0, 10.0), 700.0, "OPTIMALITY_NOT_VERIFIED"),
        ],
    )
    def test_forged_claims_do_not_help(
        self, x: tuple[float, ...], objective: float, code: str
    ) -> None:
        compiled, model = mix()
        result = solved(model, x, objective)
        assert recheck_result(model, result).code == code
        report = report_for(compiled, model, result)
        assert report.status == ReportStatus.NO_VERIFIED_RECOMMENDATION
        assert report.quantities == ()

    def test_misreporting_the_objective_cannot_skip_the_optimality_check(self) -> None:
        """A non-optimal point must not get a verified report by also lying about its value."""
        compiled, model = mix()
        result = solved(model, (10.0, 10.0), 9999.0)
        assert recheck_result(model, result).code == "OPTIMALITY_NOT_VERIFIED"
        report = report_for(compiled, model, result)
        assert report.status == ReportStatus.NO_VERIFIED_RECOMMENDATION

    def test_misreporting_the_objective_cannot_skip_the_dual_check(self) -> None:
        compiled, model = mix()
        result = rebuilt(solved(model, OPTIMUM, 9999.0), dual_solution=None)
        assert recheck_result(model, result).code == "DUAL_MISSING"
        report = report_for(compiled, model, result)
        assert report.status == ReportStatus.NO_VERIFIED_RECOMMENDATION

    def test_misreporting_the_objective_cannot_skip_the_integer_refusal(self) -> None:
        compiled, continuous = mix()
        model = dataclasses.replace(continuous, var_types=("I", "I"))
        result = solved(model, OPTIMUM, 9999.0)
        assert recheck_result(model, result).code == "MIP_OPTIMALITY_NOT_CERTIFIABLE"
        report = report_for(compiled, model, result)
        assert report.status == ReportStatus.NO_VERIFIED_RECOMMENDATION

    @pytest.mark.parametrize(
        ("dual", "code"),
        [(None, "DUAL_MISSING"), ({"nope": 0.0, "also": 0.0}, "DUAL_KEYS")],
    )
    def test_the_dual_vector_is_required_and_must_match(
        self, dual: dict[str, float] | None, code: str
    ) -> None:
        _, model = mix()
        result = rebuilt(solved(model, OPTIMUM, 2600.0), dual_solution=dual)
        assert recheck_result(model, result).code == code

    def test_a_zero_dual_does_not_prove_optimality(self) -> None:
        _, model = mix()
        zero = dict.fromkeys(model.row_ids, 0.0)
        result = rebuilt(solved(model, OPTIMUM, 2600.0), dual_solution=zero)
        assert not recheck_result(model, result).accepted

    def test_a_result_for_another_model_is_refused(self) -> None:
        _, model = mix()
        other = infeasible_case()[1]
        assert recheck_result(other, solved(model, OPTIMUM, 2600.0)).code == "MODEL_BINDING"

    def test_a_validation_bypass_is_refused(self) -> None:
        _, model = mix()
        good = solved(model, OPTIMUM, 2600.0)
        data = {name: getattr(good, name) for name in SolverRuntimeResult.model_fields}
        data["claims"] = ()
        bypass = SolverRuntimeResult.model_construct(**data)
        assert recheck_result(model, bypass).code == "MALFORMED_RESULT"


class TestMixedInteger:
    def test_an_lp_gap_never_certifies_a_mixed_integer_optimum(self) -> None:
        _, continuous = mix()
        model = dataclasses.replace(continuous, var_types=("I", "I"))
        check = recheck_result(model, solved(model, OPTIMUM, 2600.0))
        assert check.code == "MIP_OPTIMALITY_NOT_CERTIFIABLE"

    def test_a_fractional_value_for_an_integer_column_is_refused(self) -> None:
        _, continuous = mix()
        model = dataclasses.replace(continuous, var_types=("I", "C"))
        check = recheck_result(model, solved(model, (19.5, 60.0), 2580.0))
        assert check.code == "NOT_INTEGRAL"

    def test_an_lp_ray_never_proves_a_mixed_integer_model_unbounded(self) -> None:
        continuous, result = unbounded_case()
        model = dataclasses.replace(continuous, var_types=("I",))
        lowering, _ = evidence(continuous)
        bound = revised(lowering, model_sha256=model.model_sha256)
        assert result.unbounded_evidence is not None
        ray = revised(result.unbounded_evidence, model_sha256=model.model_sha256)
        forged = rebuilt(result, lowering_evidence=bound, unbounded_evidence=ray)
        assert recheck_result(model, forged).code == "MIP_UNBOUNDEDNESS_NOT_CERTIFIABLE"


class TestCertificatesAndNonClaims:
    def test_an_invalid_farkas_certificate_is_refused(self) -> None:
        _, model, result = infeasible_case()
        assert result.infeasibility_evidence is not None
        held = result.infeasibility_evidence.multipliers
        flipped = {row: str(-Fraction(value)) for row, value in held.items()}
        wrong = revised(result.infeasibility_evidence, multipliers=flipped)  # wrong signs
        forged = rebuilt(result, infeasibility_evidence=wrong)
        assert recheck_result(model, forged).code == "CERTIFICATE_INVALID"

    def test_a_ray_that_does_not_improve_is_refused(self) -> None:
        model, result = unbounded_case(ray="-1")  # leaves x >= 0
        assert recheck_result(model, result).code == "CERTIFICATE_INVALID"

    @pytest.mark.parametrize(
        "termination", [SolverTermination.TIME_LIMIT, SolverTermination.OPTIMAL]
    )
    def test_unknown_asserts_nothing_whatever_the_solver_said(
        self, termination: SolverTermination
    ) -> None:
        compiled, model = mix()
        good = solved(model, OPTIMUM, 2600.0)
        unknown = SolverRuntimeResult(
            outcome=MathOutcome.UNKNOWN,
            solver_termination=termination,
            lowering_evidence=good.lowering_evidence,
            claims=(good.claims[0],),
            primal_solution=good.primal_solution,
        )
        assert recheck_result(model, unknown).code == "NO_MATHEMATICAL_CLAIM"
        report = report_for(compiled, model, unknown)
        assert report.status == ReportStatus.NO_VERIFIED_RECOMMENDATION
