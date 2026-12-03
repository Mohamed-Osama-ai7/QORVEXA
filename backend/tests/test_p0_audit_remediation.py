"""Regression tests for the independent P0 audit findings and for the self-reported K1/K2/K6.

Each expected verdict follows from the arithmetic stated in the test. Every tightened rule is also
shown to keep accepting the genuine optimum or an honest, round-off sized error.
"""

from __future__ import annotations

from fractions import Fraction
from typing import ClassVar

import pytest

from qorvexa.industrial.production_planning import ReportStatus, build_production_report
from qorvexa.verification.recheck import SCALING_POLICY_ID, recheck_result
from qorvexa.verification.verifier import CanonicalRangedLP, VerificationPolicy
from tests.test_production_planning import canon, example_product_mix, solved_dto
from tests.test_result_recheck import infeasible_case, unbounded_case
from tests.test_result_recheck_numerics import FEASIBLE_ONLY, incumbent, model, solved

F = Fraction


def boxed(
    cost: list[Fraction],
    lower: list[Fraction | None],
    upper: list[Fraction | None],
    rows: list[tuple[dict[int, Fraction], Fraction | None, Fraction | None]],
    offset: Fraction = Fraction(0),
) -> CanonicalRangedLP:
    base = model(cost, rows, offset=offset)
    return CanonicalRangedLP(
        **{
            **{name: getattr(base, name) for name in base.__dataclass_fields__},
            "col_lower": tuple(lower),
            "col_upper": tuple(upper),
        }
    )


# ------------------------------------------------------------------ P1-1: a constant is not slack
class TestOffsetCannotWidenTheGap:
    def at(self, offset: int) -> CanonicalRangedLP:
        """min x0 + offset, x0 >= 1."""
        return boxed([F(1)], [F(1)], [None], [], F(offset))

    @pytest.mark.parametrize("offset", [10**16, 10**18, -(10**16)])
    def test_a_suboptimal_point_is_refused_at_any_offset(self, offset: int) -> None:
        m = self.at(offset)
        check = recheck_result(m, solved(m, [4.0], float(offset + 4), []))
        assert not check.accepted and check.code == "OPTIMALITY_NOT_VERIFIED", check

    @pytest.mark.parametrize("offset", [10**16, 10**18, -(10**16)])
    def test_the_true_optimum_is_still_accepted(self, offset: int) -> None:
        m = self.at(offset)
        check = recheck_result(m, solved(m, [1.0], float(offset + 1), []))
        assert check.accepted, check

    def test_a_cancelling_offset_does_not_hide_suboptimality(self) -> None:
        """min x0 - 1e16, x0 >= 1e16: the objective is tiny while |c*x| is about 1e16."""
        m = boxed([F(1)], [F(10**16)], [None], [], F(-(10**16)))
        best = recheck_result(m, solved(m, [1e16], 0.0, []))
        worse = recheck_result(m, solved(m, [1e16 + 4.0], 4.0, []))
        assert best.accepted, best
        assert worse.code == "OPTIMALITY_NOT_VERIFIED", worse


# ------------------------------------------------------------------ P1-2: mixed-scale costs
class TestUnrelatedCostsCannotMaskSuboptimality:
    def mixed(self, upper_x1: Fraction | None) -> CanonicalRangedLP:
        """min 1e-12*x0 + x1, x0 >= 1, 0 <= x1 <= upper."""
        return boxed([F(1, 10**12), F(1)], [F(1), F(0)], [None, upper_x1], [])

    @pytest.mark.parametrize("upper", [F(0), None, F(5)], ids=["fixed", "open", "boxed"])
    @pytest.mark.parametrize("x0", [1e3, 1e6])
    def test_a_unit_cost_column_grants_no_slack(self, upper: Fraction | None, x0: float) -> None:
        m = self.mixed(upper)
        check = recheck_result(m, solved(m, [x0, 0.0], x0 * 1e-12, []))
        assert check.code == "OPTIMALITY_NOT_VERIFIED", check

    @pytest.mark.parametrize("upper", [F(0), None])
    def test_the_true_optimum_is_still_accepted(self, upper: Fraction | None) -> None:
        m = self.mixed(upper)
        assert recheck_result(m, solved(m, [1.0, 0.0], 1e-12, [])).accepted

    def test_a_fixed_column_value_cannot_inflate_the_relative_allowance(self) -> None:
        """min 1e-12*x0 + x1 with x1 fixed at 5: the fixed 5 says nothing about x0."""
        m = boxed([F(1, 10**12), F(1)], [F(1), F(5)], [None, F(5)], [])
        assert recheck_result(m, solved(m, [1.0, 5.0], 5.0 + 1e-12, [])).accepted
        check = recheck_result(m, solved(m, [1e6, 5.0], 5.0 + 1e-6, []))
        assert check.code == "OPTIMALITY_NOT_VERIFIED", check

    def test_honest_round_off_on_a_large_objective_survives_a_tiny_cost(self) -> None:
        """min 1000*x0 + 1e-9*x1, 3*x0 >= 1, x1 >= 0: x0 = 1/3 is not representable."""
        m = boxed([F(1000), F(1, 10**9)], [F(0), F(0)], [None, None], [({0: F(3)}, F(1), None)])
        x0 = 1.0 / 3.0
        assert recheck_result(m, solved(m, [x0, 0.0], 1000.0 * x0, [1000.0 / 3.0])).accepted


# ------------------------------------------------------------------ P1-3: mixed-scale rows
class TestALargeCoefficientCannotHideASmallTerm:
    ROW: ClassVar[list[tuple[dict[int, Fraction], Fraction | None, Fraction | None]]] = [
        ({0: F(1), 1: F(1, 10**9)}, None, F(0))
    ]  # x0 + 1e-9*x1 <= 0, both >= 0, so x1 <= 0

    def test_the_audit_reproduction_is_refused(self) -> None:
        m = model([F(0), F(0)], self.ROW)
        check = recheck_result(m, incumbent(m, [0.0, 999.0], 0.0), FEASIBLE_ONLY)
        assert check.code == "PRIMAL_INFEASIBLE", check

    @pytest.mark.parametrize("x", [[0.0, 0.0], [0.0, 5e-7], [5e-7, 0.0]])
    def test_errors_repairable_within_tolerance_are_accepted(self, x: list[float]) -> None:
        m = model([F(0), F(0)], self.ROW)
        assert recheck_result(m, incumbent(m, x, 0.0), FEASIBLE_ONLY).accepted

    def test_solver_sized_error_on_a_normal_mixed_row_is_accepted(self) -> None:
        """x0 + 1e-9*x1 <= 5 with x0 free to absorb a 1e-9 excess."""
        m = model([F(0), F(0)], [({0: F(1), 1: F(1, 10**9)}, None, F(5))])
        assert recheck_result(m, incumbent(m, [5.0 + 1e-9, 0.0], 0.0), FEASIBLE_ONLY).accepted

    def test_an_equality_row_is_covered_too(self) -> None:
        m = model([F(0), F(0)], [({0: F(1), 1: F(1, 10**9)}, F(0), F(0))])
        check = recheck_result(m, incumbent(m, [0.0, 500.0], 0.0), FEASIBLE_ONLY)
        assert check.code == "PRIMAL_INFEASIBLE"


# ------------------------------------------------------------------ P2-1 and K1: report builder
def report(compiled: object, m: CanonicalRangedLP, result: object):  # type: ignore[no-untyped-def]
    return build_production_report(
        compiled.manifest,  # type: ignore[attr-defined]
        result,  # type: ignore[arg-type]
        expected_model_sha256=m.model_sha256,
        model=m,
    )


class TestReportCannotBeMisread:
    def test_a_misreported_objective_never_gets_a_verified_status(self) -> None:
        compiled, m = canon(example_product_mix())
        built = report(compiled, m, solved_dto(m, (20.0, 60.0), m.variable_ids, 9999.0))
        assert built.status == ReportStatus.NO_VERIFIED_RECOMMENDATION
        assert built.objective_matches_runtime is False and built.quantities == ()
        assert built.objective_value == 2600

    def test_another_problems_infeasibility_proof_cannot_describe_this_plan(self) -> None:
        feasible, _ = canon(example_product_mix())
        _, other_model, certificate = infeasible_case()
        built = report(feasible, other_model, certificate)
        assert built.status == ReportStatus.NO_VERIFIED_RECOMMENDATION
        assert "does not describe" in built.reason

    def test_another_models_unbounded_ray_cannot_describe_this_plan(self) -> None:
        feasible, _ = canon(example_product_mix())
        other_model, ray = unbounded_case()
        built = report(feasible, other_model, ray)
        assert built.status == ReportStatus.NO_VERIFIED_RECOMMENDATION
        assert "does not describe" in built.reason

    @pytest.mark.parametrize("change", ["capacity", "margin", "bound", "coefficient"])
    def test_any_difference_between_manifest_and_model_is_refused(self, change: str) -> None:
        compiled, _ = canon(example_product_mix())
        raw = example_product_mix()
        if change == "capacity":
            raw["resources"][0]["capacity"] = "101"
        elif change == "margin":
            raw["products"][0]["value_per_unit"] = "41"
        elif change == "bound":
            raw["products"][0]["max_quantity"] = "39"
        else:
            raw["consumptions"][0]["amount_per_unit"] = "3"
        _, other = canon(raw)
        lowered = solved_dto(other, (0.0, 0.0), other.variable_ids, 0.0)
        built = report(compiled, other, lowered)
        assert built.status == ReportStatus.NO_VERIFIED_RECOMMENDATION
        assert "does not describe" in built.reason

    @pytest.mark.parametrize("value", ["0.1", "0.3", "12345.678901"])
    def test_decimal_inputs_still_match_their_own_model(self, value: str) -> None:
        raw = example_product_mix()
        raw["resources"][0]["capacity"] = value
        for product in raw["products"]:
            product["max_quantity"] = "0"
        compiled, m = canon(raw)
        built = report(compiled, m, solved_dto(m, (0.0, 0.0), m.variable_ids, 0.0))
        assert built.status == ReportStatus.VERIFIED_NUMERICAL_SOLUTION, built.reason

    def test_k2_an_idle_tiny_resource_is_not_reported_at_capacity(self) -> None:
        raw = example_product_mix()
        for resource in raw["resources"]:
            resource["capacity"] = "0.0000001"
        for product in raw["products"]:
            product["max_quantity"] = "0"
        compiled, m = canon(raw)
        built = report(compiled, m, solved_dto(m, (0.0, 0.0), m.variable_ids, 0.0))
        assert built.status == ReportStatus.VERIFIED_NUMERICAL_SOLUTION
        assert [u.at_capacity for u in built.utilization] == [False, False]
        assert built.bottleneck_resource_ids == ()


# ------------------------------------------------------------------ P2-2 and K6: verdict records
class TestVerdictProvenance:
    def test_a_negative_gap_is_visible_in_the_verdict(self) -> None:
        m = model([F(1)], [({0: F(1)}, F(1), None)])
        check = recheck_result(m, solved(m, [1.0 - 1e-7], 1.0 - 1e-7, [1.0]))
        assert check.accepted and check.signed_gap is not None and Fraction(check.signed_gap) < 0

    def test_the_verdict_records_the_rules_and_settings_that_produced_it(self) -> None:
        m = model([F(1)], [({0: F(1)}, F(1), None)])
        loose = VerificationPolicy(primal_tolerance=1e-3, accept_unproven_feasible=True)
        strict_check = recheck_result(m, solved(m, [1.0], 1.0, [1.0]))
        loose_check = recheck_result(m, incumbent(m, [1.0], 1.0), loose)
        for check in (strict_check, loose_check):
            assert check.scaling_policy_id == SCALING_POLICY_ID
        assert ("primal_tolerance", 1e-06) in strict_check.policy_settings
        assert ("accept_unproven_feasible", False) in strict_check.policy_settings
        assert ("primal_tolerance", 0.001) in loose_check.policy_settings
        assert ("accept_unproven_feasible", True) in loose_check.policy_settings
        refused = recheck_result(m, incumbent(m, [0.0], 0.0))
        assert refused.policy_settings == strict_check.policy_settings
