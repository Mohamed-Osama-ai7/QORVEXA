"""Feasibility-versus-optimality and numerical-scaling tests for the re-verification gate.

Models are built exactly, by hand; every expected verdict follows from arithmetic stated in the
test. Each numerical rule is tested in both directions: what it must accept and what it must refuse.
"""

from __future__ import annotations

from fractions import Fraction

import pytest

from qorvexa.contracts.solver_runtime import (
    GapEvidence,
    MathOutcome,
    OptimalityTier,
    SolverRuntimeResult,
    SolverTermination,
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
from qorvexa.solver_fabric import CANONICALIZED_INPUT_VALUES
from qorvexa.verification.recheck import Feasibility, Optimality, Recheck, recheck_result
from qorvexa.verification.verifier import CanonicalRangedLP, VerificationPolicy
from tests.test_production_planning import evidence

F = Fraction
ULP = 2.0**-52
FEASIBLE_ONLY = VerificationPolicy(accept_unproven_feasible=True)
UNPROVEN = "FEASIBLE_OPTIMALITY_UNPROVEN"

Row = tuple[dict[int, Fraction], Fraction | None, Fraction | None]


def model(
    cost: list[Fraction],
    rows: list[Row],
    upper: list[Fraction | None] | None = None,
    offset: Fraction = Fraction(0),
    var_types: tuple[str, ...] = (),
) -> CanonicalRangedLP:
    """min cost.x + offset, 0 <= x <= upper, ranged rows."""
    n = len(cost)
    return CanonicalRangedLP(
        variable_ids=tuple(f"x{j}" for j in range(n)),
        col_lower=(F(0),) * n,
        col_upper=tuple(upper) if upper is not None else (None,) * n,
        cost=tuple(cost),
        offset=offset,
        original_sense="minimize",
        row_ids=tuple(f"r{i}" for i in range(len(rows))),
        row_lower=tuple(r[1] for r in rows),
        row_upper=tuple(r[2] for r in rows),
        rows=tuple(tuple(sorted(r[0].items())) for r in rows),
        var_types=var_types,  # type: ignore[arg-type]
    )


def claim(kind: K, level: L = L.EXACT_RATIONAL) -> VerificationClaim:
    exact = level is L.EXACT_RATIONAL
    return VerificationClaim(
        claim_kind=kind,
        status=S.VERIFIED,
        level=level,
        exactness_scope=CANONICALIZED_INPUT_VALUES if exact else None,
        residual=0.0,
    )


def solved(
    m: CanonicalRangedLP, x: list[float], objective: float, dual: list[float]
) -> SolverRuntimeResult:
    lowering, lowered = evidence(m)
    return SolverRuntimeResult(
        outcome=MathOutcome.SOLVED,
        solver_termination=SolverTermination.OPTIMAL,
        optimality_tier=OptimalityTier.GAP_NUMERICAL,
        claims=(lowered, claim(K.PRIMAL_FEASIBILITY), claim(K.DUAL_GAP, L.NUMERICAL)),
        objective_value=objective,
        primal_solution=dict(zip(m.variable_ids, x, strict=True)),
        dual_solution=dict(zip(m.row_ids, dual, strict=True)),
        lowering_evidence=lowering,
        gap_evidence=GapEvidence(
            model_sha256=m.model_sha256,
            policy_id="forged",
            primal_objective=objective,
            dual_objective=objective,
            absolute_gap=0.0,
            relative_gap=0.0,
            absolute_tolerance=1e9,
            relative_tolerance=1e9,
        ),
    )


def incumbent(
    m: CanonicalRangedLP,
    x: list[float],
    objective: float | None,
    termination: SolverTermination = SolverTermination.TIME_LIMIT,
) -> SolverRuntimeResult:
    lowering, lowered = evidence(m)
    return SolverRuntimeResult(
        outcome=MathOutcome.UNKNOWN,
        solver_termination=termination,
        claims=(lowered,),
        objective_value=objective,
        primal_solution=dict(zip(m.variable_ids, x, strict=True)),
        lowering_evidence=lowering,
    )


def knapsack(var_types: tuple[str, ...] = ("I", "I")) -> CanonicalRangedLP:
    """min -5a - 4b  s.t.  6a + 4b <= 24,  a + 2b <= 6; integers.  (4, 0) is feasible."""
    rows: list[Row] = [
        ({0: F(6), 1: F(4)}, None, F(24)),
        ({0: F(1), 1: F(2)}, None, F(6)),
    ]
    return model([F(-5), F(-4)], rows, var_types=var_types)


def assert_unproven(check: Recheck) -> None:
    assert check.accepted and check.code == UNPROVEN
    assert check.optimality is Optimality.UNPROVEN
    assert check.feasibility is not Feasibility.NOT_ESTABLISHED
    assert check.absolute_gap is None and check.relative_gap is None


# ------------------------------------------------------------------ feasibility vs optimality
class TestFeasibleWithoutOptimalityProof:
    @pytest.mark.parametrize(
        "termination", [SolverTermination.OPTIMAL, SolverTermination.TIME_LIMIT]
    )
    def test_a_valid_integer_incumbent_is_feasible_and_unproven(
        self, termination: SolverTermination
    ) -> None:
        m = knapsack()
        result = incumbent(m, [4.0, 0.0], -20.0, termination)
        assert_unproven(recheck_result(m, result, FEASIBLE_ONLY))

    def test_a_time_limited_lp_incumbent_is_feasible_and_unproven(self) -> None:
        m = knapsack(var_types=())
        assert_unproven(recheck_result(m, incumbent(m, [1.0, 1.0], -9.0), FEASIBLE_ONLY))

    def test_the_default_policy_refuses_it(self) -> None:
        m = knapsack()
        check = recheck_result(m, incumbent(m, [4.0, 0.0], -20.0))
        assert not check.accepted and check.code == "NO_MATHEMATICAL_CLAIM"

    @pytest.mark.parametrize(
        ("x", "objective", "code"),
        [
            ([5.0, 0.0], -25.0, "PRIMAL_INFEASIBLE"),
            ([3.5, 0.0], -17.5, "NOT_INTEGRAL"),
            ([4.0, 1.0], -24.0, "PRIMAL_INFEASIBLE"),
            ([-1.0, 0.0], 5.0, "PRIMAL_INFEASIBLE"),
            ([4.0, 0.0], -999.0, "OBJECTIVE_MISMATCH"),
            ([4.0, 0.0], None, "OBJECTIVE_MISSING"),
        ],
    )
    def test_invalid_incumbents_are_refused_even_when_allowed(
        self, x: list[float], objective: float | None, code: str
    ) -> None:
        m = knapsack()
        check = recheck_result(m, incumbent(m, x, objective), FEASIBLE_ONLY)
        assert not check.accepted and check.code == code
        assert check.optimality is Optimality.NOT_ESTABLISHED

    def test_a_binary_column_must_be_zero_or_one(self) -> None:
        m = model([F(1)], [({0: F(1)}, None, F(5))], upper=[F(5)], var_types=("B",))
        check = recheck_result(m, incumbent(m, [2.0], 2.0), FEASIBLE_ONLY)
        assert check.code == "NOT_INTEGRAL"

    def test_an_lp_relaxation_bound_never_proves_integer_optimality(self) -> None:
        """min x, x >= 2, x integer: here the relaxation dual closes the gap exactly."""
        m = model([F(1)], [({0: F(1)}, F(2), None)], var_types=("I",))
        result = solved(m, [2.0], 2.0, [1.0])
        for policy in (VerificationPolicy(), FEASIBLE_ONLY):
            check = recheck_result(m, result, policy)
            assert not check.accepted and check.code == "MIP_OPTIMALITY_NOT_CERTIFIABLE"
        allowed = recheck_result(m, incumbent(m, [2.0], 2.0), FEASIBLE_ONLY)
        assert_unproven(allowed)

    def test_allowing_incumbents_does_not_turn_a_bad_optimum_claim_into_one(self) -> None:
        m = knapsack(var_types=())
        check = recheck_result(m, solved(m, [1.0, 1.0], -9.0, [0.0, 0.0]), FEASIBLE_ONLY)
        assert not check.accepted and check.code == "OPTIMALITY_NOT_VERIFIED"


class TestIntegralityCannotBeGamed:
    def big_m(self) -> CanonicalRangedLP:
        """x - 1e9*y <= 0, y binary, x >= 100: feasible only with y = 1."""
        rows: list[Row] = [({0: F(1), 1: F(-(10**9))}, None, F(0))]
        return CanonicalRangedLP(
            variable_ids=("x0", "x1"),
            col_lower=(F(100), F(0)),
            col_upper=(None, F(1)),
            cost=(F(0), F(1)),
            offset=F(0),
            original_sense="minimize",
            row_ids=("r0",),
            row_lower=(rows[0][1],),
            row_upper=(rows[0][2],),
            rows=(tuple(sorted(rows[0][0].items())),),
            var_types=("C", "B"),
        )

    def test_an_almost_zero_binary_cannot_switch_a_big_m_row_on(self) -> None:
        m = self.big_m()
        check = recheck_result(m, incumbent(m, [100.0, 1e-7], 1e-7), FEASIBLE_ONLY)
        assert not check.accepted and check.code == "INTEGER_ROUNDING_INFEASIBLE"

    def test_the_honest_switch_is_accepted_with_solver_round_off(self) -> None:
        m = self.big_m()
        y = 1.0 - 1e-12
        assert_unproven(recheck_result(m, incumbent(m, [100.0, y], y), FEASIBLE_ONLY))


# ------------------------------------------------------------------ numerical scaling
class TestRowScaling:
    @pytest.mark.parametrize(
        ("x", "accepted"),
        [(0.0, True), (1e-7, True), (1e-3, False), (100.0, False)],
    )
    def test_a_tiny_coefficient_row_is_judged_in_its_own_units(
        self, x: float, accepted: bool
    ) -> None:
        """1e-9 * x <= 0 means x <= 0; its activity at x = 100 is only 1e-7."""
        m = model([F(0)], [({0: F(1, 10**9)}, None, F(0))])
        check = recheck_result(m, incumbent(m, [x], 0.0), FEASIBLE_ONLY)
        assert check.accepted is accepted
        assert accepted or check.code == "PRIMAL_INFEASIBLE"

    @pytest.mark.parametrize(
        ("x", "accepted"),
        [(1.0, True), (1.0 + ULP, True), (1.0 + 1000 * ULP, False), (1.001, False)],
    )
    def test_a_huge_row_tolerates_binary64_rounding_and_no_more(
        self, x: float, accepted: bool
    ) -> None:
        """1e12 * x <= 1e12: one ulp in x moves the activity by 2.2e-4."""
        m = model([F(0)], [({0: F(10**12)}, None, F(10**12))])
        assert recheck_result(m, incumbent(m, [x], 0.0), FEASIBLE_ONLY).accepted is accepted

    @pytest.mark.parametrize(("steps", "accepted"), [(1, True), (1000, False)])
    def test_a_huge_variable_bound_is_treated_the_same_way(
        self, steps: int, accepted: bool
    ) -> None:
        bound = 2.0**40
        m = model([F(0)], [], upper=[F(bound)])
        x = bound + steps * bound * ULP
        assert recheck_result(m, incumbent(m, [x], 0.0), FEASIBLE_ONLY).accepted is accepted

    def test_cancellation_against_a_zero_bound_gets_no_rounding_allowance(self) -> None:
        """1e20*a - 1e20*b <= 0 with a one ulp above b exceeds the row by about 22 000."""
        m = model([F(0), F(0)], [({0: F(10**20), 1: F(-(10**20))}, None, F(0))])
        check = recheck_result(m, incumbent(m, [1.0 + ULP, 1.0], 0.0), FEASIBLE_ONLY)
        assert check.code == "PRIMAL_INFEASIBLE"

    @pytest.mark.parametrize("exponent", [-12, -6, 0, 6, 12])
    def test_rescaling_a_row_does_not_admit_a_clear_violation(self, exponent: int) -> None:
        k = F(10) ** exponent
        m = model([F(0)], [({0: k}, None, k)])  # k*x <= k, i.e. x <= 1
        good = recheck_result(m, incumbent(m, [1.0], 0.0), FEASIBLE_ONLY)
        bad = recheck_result(m, incumbent(m, [1.01], 0.0), FEASIBLE_ONLY)
        assert good.accepted and not bad.accepted


class TestObjectiveScaling:
    def test_a_tiny_cost_does_not_make_every_point_optimal(self) -> None:
        """min 1e-12*x with x >= 1: x = 1000 is 1000 times the optimum."""
        m = model([F(1, 10**12)], [({0: F(1)}, F(1), None)])
        check = recheck_result(m, solved(m, [1000.0], 1e-9, [1e-12]))
        assert not check.accepted and check.code == "OPTIMALITY_NOT_VERIFIED"

    def test_the_true_optimum_of_a_tiny_cost_model_is_accepted(self) -> None:
        m = model([F(1, 10**12)], [({0: F(1)}, F(1), None)])
        check = recheck_result(m, solved(m, [1.0], 1e-12, [1e-12]))
        assert check.accepted and check.optimality is Optimality.NUMERICAL_GAP

    def test_a_huge_offset_does_not_hide_a_suboptimal_point(self) -> None:
        """min x + 1e12 with x >= 1: the offset must not widen the relative gap."""
        m = model([F(1)], [({0: F(1)}, F(1), None)], offset=F(10**12))
        check = recheck_result(m, solved(m, [1000.0], 1e12 + 1000.0, [1.0]))
        assert not check.accepted and check.code == "OPTIMALITY_NOT_VERIFIED"

    def test_the_true_optimum_with_a_huge_offset_is_accepted(self) -> None:
        m = model([F(1)], [({0: F(1)}, F(1), None)], offset=F(10**12))
        assert recheck_result(m, solved(m, [1.0], 1e12 + 1.0, [1.0])).accepted

    def test_a_huge_offset_does_not_hide_a_misreported_objective(self) -> None:
        m = model([F(1)], [({0: F(1)}, F(1), None)], offset=F(10**12))
        check = recheck_result(m, solved(m, [1.0], 1e12 + 5000.0, [1.0]))
        assert check.code == "OBJECTIVE_MISMATCH"

    def test_a_huge_cost_optimum_survives_rounding(self) -> None:
        m = model([F(10**12)], [({0: F(3)}, F(1), None)])
        x = 1.0 / 3.0  # not representable: rounds just below 1/3
        result = solved(m, [x], 1e12 * x, [1e12 / 3.0])
        assert recheck_result(m, result).accepted
