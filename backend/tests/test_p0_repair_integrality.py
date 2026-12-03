"""P1-NEW-1: the mixed-scale repair test must never credit a discrete column with a tolerance step.

Model: ``1e6*b + 1e-6*y <= 1e6`` and ``b >= 1`` with ``b`` discrete and ``y`` continuous. Since
``b`` is 0 or 1 and at least 1, it is exactly 1, so the first row means ``y <= 0``.
"""

from __future__ import annotations

from fractions import Fraction

import pytest

from qorvexa.verification.recheck import FEASIBLE_UNPROVEN, recheck_result
from qorvexa.verification.verifier import CanonicalRangedLP
from tests.test_result_recheck_numerics import FEASIBLE_ONLY, incumbent, model

F = Fraction
DISCRETE = ["B", "I"]


def big_m(kind: str, mirrored: bool = False) -> CanonicalRangedLP:
    """``mirrored`` writes the same coupling row as a lower bound (the other repair direction)."""
    sign = -1 if mirrored else 1
    coupling = {0: F(sign * 10**6), 1: F(sign, 10**6)}
    limit = F(sign * 10**6)
    return model(
        [F(0), F(-1)],
        [
            (coupling, limit if mirrored else None, None if mirrored else limit),
            ({0: F(1)}, F(1), None),
        ],
        upper=[F(1), F(10**9)],
        var_types=(kind, "C"),
    )


def judge(m: CanonicalRangedLP, b: float, y: float):  # type: ignore[no-untyped-def]
    return recheck_result(m, incumbent(m, [b, y], -y), FEASIBLE_ONLY)


@pytest.mark.parametrize("mirrored", [False, True])
@pytest.mark.parametrize("kind", DISCRETE)
# 9e-4 is just above the binary64 rounding allowance of this row (about 8.9e-4 in y)
@pytest.mark.parametrize("y", [0.99, 0.5, 1e-3, 9e-4])
def test_a_discrete_column_cannot_absorb_a_continuous_violation(
    kind: str, mirrored: bool, y: float
) -> None:
    check = judge(big_m(kind, mirrored), 1.0, y)
    assert not check.accepted and check.code == "PRIMAL_INFEASIBLE", check


@pytest.mark.parametrize("kind", DISCRETE)
@pytest.mark.parametrize("b", [1.0 - 1e-9, 1.0 + 1e-9])
def test_a_near_integer_value_does_not_reopen_the_repair(kind: str, b: float) -> None:
    check = judge(big_m(kind), b, 0.99)
    assert not check.accepted, check
    assert check.code in {"PRIMAL_INFEASIBLE", "INTEGER_ROUNDING_INFEASIBLE"}, check


@pytest.mark.parametrize("mirrored", [False, True])
@pytest.mark.parametrize("kind", DISCRETE)
@pytest.mark.parametrize("y", [0.0, 1e-13, 1e-7])
def test_feasible_points_and_repairs_made_by_the_continuous_column_stay_accepted(
    kind: str, mirrored: bool, y: float
) -> None:
    """``y`` itself can return to 0 within its own tolerance step, so the repair is genuine."""
    check = judge(big_m(kind, mirrored), 1.0, y)
    assert check.accepted and check.code == FEASIBLE_UNPROVEN, check


@pytest.mark.parametrize("kind", DISCRETE)
def test_ordinary_near_integer_solver_output_stays_accepted(kind: str) -> None:
    """Rounding to the exact integer is not a tolerance step: the rounded point is feasible."""
    check = judge(big_m(kind), 1.0 - 1e-9, 0.0)
    assert check.accepted and check.code == FEASIBLE_UNPROVEN, check


@pytest.mark.parametrize("kind", DISCRETE)
def test_a_pure_discrete_row_cannot_be_repaired_at_all(kind: str) -> None:
    """``1e6*b <= 1e6 - 5e-7`` excludes b = 1, however small the excess."""
    m = model(
        [F(1)],
        [({0: F(10**6)}, None, F(10**6) - F(5, 10**7)), ({0: F(1)}, F(1), None)],
        upper=[F(1)],
        var_types=(kind,),
    )
    check = recheck_result(m, incumbent(m, [1.0], 1.0), FEASIBLE_ONLY)
    assert not check.accepted and check.code == "PRIMAL_INFEASIBLE", check


def test_a_continuous_column_with_round_off_is_still_repaired() -> None:
    """``1e6*x + 1e-6*y <= 1e6``, x continuous: an excess of 5e-7 is within x's own step."""
    m = model([F(-1), F(0)], [({0: F(10**6), 1: F(1, 10**6)}, None, F(10**6))], upper=[F(2), F(1)])
    x = 1.0
    check = recheck_result(m, incumbent(m, [x, 0.5], -x), FEASIBLE_ONLY)
    assert check.accepted, check
