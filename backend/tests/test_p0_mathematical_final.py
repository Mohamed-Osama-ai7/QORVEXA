"""Final P0 adversarial cases: row rounding allowance, discrete domains, discrete objective.

Every expected verdict follows from exact arithmetic on the stated model, not from the verifier.
"""

from __future__ import annotations

import random
from fractions import Fraction

import pytest

from qorvexa.verification.recheck import Feasibility, Optimality, Recheck, recheck_result
from qorvexa.verification.verifier import CanonicalRangedLP
from tests.test_p0_audit_remediation import boxed
from tests.test_p0_repair_integrality import big_m
from tests.test_result_recheck_numerics import FEASIBLE_ONLY, incumbent, model, solved

F = Fraction
DISCRETE = ["I", "B"]


def exact_objective(m: CanonicalRangedLP, x: list[float]) -> Fraction:
    return m.offset + sum((c * F(v) for c, v in zip(m.cost, x, strict=True)), F(0))


def judge(m: CanonicalRangedLP, x: list[float]) -> Recheck:
    return recheck_result(m, incumbent(m, x, float(exact_objective(m, x))), FEASIBLE_ONLY)


def kinds(m: CanonicalRangedLP, *types: str) -> CanonicalRangedLP:
    fields = {name: getattr(m, name) for name in m.__dataclass_fields__}
    return CanonicalRangedLP(**{**fields, "var_types": types})


def refused(check: Recheck) -> None:
    assert not check.accepted, check
    assert check.code in {"PRIMAL_INFEASIBLE", "INTEGER_ROUNDING_INFEASIBLE"}, check


def accepted(check: Recheck) -> None:
    assert check.accepted and check.optimality is Optimality.UNPROVEN, check


# ----------------------------------------------------- A: the row allowance cannot hide a term
@pytest.mark.parametrize("mirrored", [False, True])
@pytest.mark.parametrize("kind", ["B", "I"])
@pytest.mark.parametrize("y", [8.8e-4, 8e-4, 1e-4, 1e-5, 2e-6, 1.01e-6])
def test_big_m_holds_y_to_its_own_tolerance(kind: str, mirrored: bool, y: float) -> None:
    """b = 1 exactly, so 1e-6*y <= 0: y may differ from 0 by at most its own 1e-6 step."""
    refused(judge(big_m(kind, mirrored), [1.0, y]))


@pytest.mark.parametrize("y", [1e-6, 1e-7, 1e-12, 0.0])
def test_big_m_within_the_continuous_tolerance_is_numerically_feasible_only(y: float) -> None:
    check = judge(big_m("B"), [1.0, y])
    accepted(check)
    assert (check.feasibility is Feasibility.EXACT) == (y == 0), check


@pytest.mark.parametrize(
    ("rows", "types", "x"),
    [
        # 1e12*n <= 1e12 - 3e-4: n = 1 exceeds by 3e-4; the bound's binary64 error is < 6.2e-5
        ([({0: F(10**12)}, None, F(10**12) - F(3, 10**4))], ("I",), [1.0]),
        ([({0: F(10**12)}, F(10**12) + F(3, 10**4), None)], ("I",), [1.0]),
        # equality on integers that misses by 3e-4
        ([({0: F(10**12)}, F(10**12) + F(3, 10**4), F(10**12) + F(3, 10**4))], ("I",), [1.0]),
    ],
)
def test_a_large_all_integer_row_gets_no_size_proportional_slack(
    rows: list[tuple[dict[int, Fraction], Fraction | None, Fraction | None]],
    types: tuple[str, ...],
    x: list[float],
) -> None:
    refused(judge(model([F(1)], rows, var_types=types), x))


@pytest.mark.parametrize("kind", ["C", "I"])
def test_a_fixed_large_column_lends_no_slack_to_another(kind: str) -> None:
    """x0 = 1 exactly and 1e12*x0 + x1 <= 1e12 mean x1 <= 0."""
    m = boxed(
        [F(1), F(1)], [F(1), F(0)], [F(1), None], [({0: F(10**12), 1: F(1)}, None, F(10**12))]
    )
    m = kinds(m, kind, "C")
    refused(judge(m, [1.0, 3e-4]))
    accepted(judge(m, [1.0, 1e-6]))
    accepted(judge(m, [1.0, 0.0]))


@pytest.mark.parametrize(
    ("rows", "x", "types"),
    [
        # decimals with no binary64 image, exactly tight in exact arithmetic
        ([({0: F(1, 10), 1: F(1, 10), 2: F(1, 10)}, None, F(3, 10))], [1.0] * 3, ("I",) * 3),
        ([({0: F(1, 3)}, F(1, 3), F(1, 3))], [1.0], ()),
        # the nearest binary64 value of an unrepresentable solution
        ([({0: F(3)}, F(1), F(1))], [1 / 3], ()),
        ([({0: F(10**12)}, F(10**11), F(10**11))], [0.1], ()),
        ([({0: F(10**9), 1: F(10**9)}, None, F(10**9))], [0.1, 0.9], ()),
    ],
)
def test_honest_points_stay_accepted(
    rows: list[tuple[dict[int, Fraction], Fraction | None, Fraction | None]],
    x: list[float],
    types: tuple[str, ...],
) -> None:
    accepted(judge(model([F(1)] * len(x), rows, var_types=types), x))


def test_a_point_feasible_for_the_binary64_data_is_not_refused() -> None:
    """The solver sees the nearest doubles. Each row is exactly tight for those doubles, so the
    exact excess over the true decimals is no more than the representation error."""
    rng = random.Random(28)  # noqa: S311 - seeded test data
    for _ in range(200):
        n = rng.randint(1, 5)
        scale = F(10) ** rng.randint(-3, 9)
        coefficients = {j: F(rng.randint(1, 999), 1000) * scale for j in range(n)}
        x = [float(rng.randint(0, 9)) for _ in range(n)]
        lowered = sum((F(float(a)) * F(x[j]) for j, a in coefficients.items()), F(0))
        true = sum((a * F(x[j]) for j, a in coefficients.items()), F(0))
        bound = max(true, F(float(lowered)))
        m = model([F(1)] * n, [(coefficients, None, bound)], var_types=("I",) * n)
        accepted(judge(m, x))


def test_integer_models_with_exact_data_agree_with_exhaustive_arithmetic() -> None:
    """Integer data below 2^53: accepted if and only if exactly feasible. Independent oracle."""
    rng = random.Random(2026)  # noqa: S311 - seeded test data
    seen = {True: 0, False: 0}
    for _ in range(1500):
        n = rng.randint(1, 3)
        scale = rng.choice([1, 10**3, 10**9, 10**12])
        upper = [F(rng.randint(1, 4)) - rng.choice([F(0), F(1, 10**7), F(1, 2)]) for _ in range(n)]
        rows: list[tuple[dict[int, Fraction], Fraction | None, Fraction | None]] = []
        for _ in range(rng.randint(1, 3)):
            a = {j: F(rng.choice([-3, -2, -1, 1, 2, 3]) * scale) for j in range(n)}
            limit = F(rng.randint(-4, 8) * scale + rng.choice([-1, 0, 0, 1]))
            rows.append((a, None, limit) if rng.random() < 0.5 else (a, limit, None))
        x = [float(rng.randint(0, 4)) for _ in range(n)]
        truth = all(0 <= F(v) <= u for v, u in zip(x, upper, strict=True)) and all(
            (lo is None or sum(a[j] * F(x[j]) for j in a) >= lo)
            and (hi is None or sum(a[j] * F(x[j]) for j in a) <= hi)
            for a, lo, hi in rows
        )
        m = model([F(1)] * n, rows, upper=list(upper), var_types=("I",) * n)
        check = judge(m, x)
        assert check.accepted == truth, (rows, upper, x, check)
        seen[truth] += 1
    assert min(seen.values()) > 100, seen


# ----------------------------------------------------- A: discrete column domains are exact
@pytest.mark.parametrize("kind", DISCRETE)
@pytest.mark.parametrize("gap", [F(1, 10**7), F(1, 10**12), F(1, 10**30)])
def test_a_discrete_value_never_passes_a_fractional_upper_bound(kind: str, gap: Fraction) -> None:
    m = kinds(boxed([F(1)], [F(0)], [1 - gap], []), kind)
    refused(judge(m, [1.0]))
    accepted(judge(m, [0.0]))


@pytest.mark.parametrize("kind", DISCRETE)
@pytest.mark.parametrize("gap", [F(1, 10**7), F(1, 10**12), F(1, 10**30)])
def test_a_discrete_value_never_passes_a_fractional_lower_bound(kind: str, gap: Fraction) -> None:
    m = kinds(boxed([F(1)], [gap], [F(1)], []), kind)
    refused(judge(m, [0.0]))
    accepted(judge(m, [1.0]))


def test_a_huge_integer_bound_is_exact() -> None:
    m = kinds(boxed([F(1)], [F(0)], [F(10**12) - F(1, 10**4)], []), "I")
    refused(judge(m, [1e12]))
    accepted(judge(m, [1e12 - 1]))


@pytest.mark.parametrize("x", [0.0, 1.0, 0.5])
def test_an_empty_integer_domain_accepts_nothing(x: float) -> None:
    m = kinds(boxed([F(1)], [F(1, 5)], [F(4, 5)], []), "I")
    assert not judge(m, [x]).accepted


def test_a_near_integer_inside_fractional_bounds_is_accepted() -> None:
    m = kinds(boxed([F(1)], [F(5, 2)], [F(7, 2)], []), "I")
    accepted(judge(m, [3.0 + 1e-9]))
    refused(judge(m, [2.0]))
    refused(judge(m, [4.0]))


def test_mixed_continuous_integer_and_binary() -> None:
    """n + c <= 2.5, c <= 10*b, n in [0, 2.9], b binary: n=2, c=0.5, b=1 is exact."""
    rows: list[tuple[dict[int, Fraction], Fraction | None, Fraction | None]] = [
        ({0: F(1), 1: F(1)}, None, F(5, 2)),
        ({1: F(1), 2: F(-10)}, None, F(0)),
    ]
    m = model([F(-1)] * 3, rows, upper=[F(29, 10), F(10), F(1)], var_types=("I", "C", "B"))
    accepted(judge(m, [2.0, 0.5, 1.0]))
    accepted(judge(m, [2.0, 0.0, 0.0]))
    refused(judge(m, [3.0, 0.0, 0.0]))  # n above its fractional bound
    refused(judge(m, [2.0, 0.5, 0.0]))  # c without its binary
    refused(judge(m, [2.0, 0.51, 1.0]))


# ----------------------------------------------------- B: the objective of the exact point
def test_the_verdict_reports_the_objective_of_the_exact_integer_point() -> None:
    """cost 1e12: the only admissible value near 0.9999991 is 1, with objective 1e12."""
    m = model([F(10**12)], [], upper=[F(5)], var_types=("I",))
    check = judge(m, [0.9999991])
    accepted(check)
    assert check.objective is not None and F(check.objective) == 10**12, check
    assert check.feasibility is Feasibility.WITHIN_TOLERANCE


def test_an_objective_that_only_the_inexact_point_attains_is_refused() -> None:
    """1e12*n - 1e12 is 0 at n = 1; the point 0.9999991 claims -900000."""
    m = model([F(10**12)], [], upper=[F(5)], offset=F(-(10**12)), var_types=("I",))
    check = judge(m, [0.9999991])
    assert not check.accepted and check.code == "OBJECTIVE_MISMATCH", check


@pytest.mark.parametrize("x", [[3.0, 0.5], [3.0 + 1e-9, 0.5]])
def test_ordinary_integer_round_off_keeps_its_objective(x: list[float]) -> None:
    m = model([F(7), F(2)], [], upper=[F(5), F(5)], offset=F(4), var_types=("I", "C"))
    check = judge(m, x)
    accepted(check)
    assert check.objective is not None and F(check.objective) == 26, check


# ----------------------------------------------------- D: nothing the solver says is proof
def test_a_solver_claiming_optimality_cannot_certify_a_violating_point() -> None:
    m = model([F(-1)], [({0: F(1)}, None, F(10))])
    check = recheck_result(m, solved(m, [11.0], -11.0, [-1.0]))
    refused(check)


def test_integer_optimality_is_never_claimed() -> None:
    m = model([F(1)], [({0: F(1)}, F(2), None)], var_types=("I",))
    check = recheck_result(m, solved(m, [2.0], 2.0, [1.0]))
    assert not check.accepted and check.code == "MIP_OPTIMALITY_NOT_CERTIFIABLE", check
