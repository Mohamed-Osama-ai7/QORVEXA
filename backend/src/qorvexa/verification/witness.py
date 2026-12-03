"""Exact feasibility witnesses: show that a truly feasible point lies next to a reported point.

Why this exists: passing every row within its own tolerance says nothing about how far the point is
from any feasible one. In ``x0 <= 0, x[i+1] <= 1000 x[i]`` each row can be off by 1e-6 while the
last variable is off by 1e9. A residual test cannot see that, and no coefficient-spread or
"conditioning" heuristic decides it either way.

What is established when a witness is found (``y``, exact rationals):

* ``y`` satisfies **every** bound and row of the model exactly, and its discrete columns are exact
  integers. This is checked by ``check_primal``, independently of how ``y`` was built.
* every continuous ``|y_j - x_j| <= tolerance * max(1, |x_j|)``.

So the model is exactly feasible and the reported point is within that distance of a feasible
point. When no witness is found, **nothing** is established, neither feasibility nor
infeasibility: the search is deliberately incomplete and the caller must treat it as uncertain.

How a candidate is built (it carries no authority): the point itself and low-denominator roundings
of it; then an exact active-set correction. Rows found violated are made tight, columns pushed
outside a bound are pinned to it, and the resulting sparse linear system is solved exactly, each
equation pivoting on the column that can absorb the most; all other columns do not move. This is
not an optimizer: it never searches over the objective and never branches on integers. Work is
bounded by deterministic budgets, not by time.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from heapq import heapify, heappop, heappush
from typing import Final

from qorvexa.problem_ir.canonical_lp import CanonicalRangedLP
from qorvexa.verification.verifier import check_primal

MAX_ACTIVE_ROWS: Final = 5_000
MAX_WORK: Final = 3_000_000  # elimination work: updates, weighted by the size of the numbers
MAX_BITS: Final = 6_000  # size of any numerator or denominator
MAX_SINGLE_ROUNDS: Final = 200  # solves allowed when rows are made tight one at a time
_PIVOT_SHARE: Final = Fraction(1, 10)
_DENOMINATORS: Final = (10**6, 10**9)
_ZERO: Final = Fraction(0)


@dataclass(frozen=True)
class WitnessSearch:
    point: tuple[Fraction, ...] | None
    reason: str  # why there is no witness, or how it was built
    max_distance: Fraction = _ZERO  # largest |y_j - x_j| over continuous columns


class _BudgetError(Exception):
    pass


def _steps(x: Sequence[Fraction], tolerance: Fraction) -> list[Fraction]:
    return [tolerance * max(Fraction(1), abs(v)) for v in x]


def _clip(model: CanonicalRangedLP, y: list[Fraction]) -> list[Fraction]:
    for j, value in enumerate(y):
        if model.var_type(j) == "C":
            low, high = model.col_lower[j], model.col_upper[j]
            if low is not None and value < low:
                y[j] = low
            elif high is not None and value > high:
                y[j] = high
    return y


def confirm(
    model: CanonicalRangedLP,
    x: Sequence[Fraction],
    y: Sequence[Fraction],
    tolerance: Fraction,
) -> Fraction | None:
    """The distance of ``y`` from ``x`` if ``y`` really is a witness, else ``None``. This is the
    only thing a witness's validity rests on."""
    if len(y) != len(x) or model.empty_infeasible_rows:
        return None
    steps = _steps(x, tolerance)
    farthest = _ZERO
    for j, value in enumerate(y):
        if model.var_type(j) != "C":
            if value.denominator != 1 or value != round(x[j]):
                return None
            continue
        distance = abs(value - x[j])
        if distance > steps[j]:
            return None
        farthest = max(farthest, distance)
    if check_primal(model, y).max_violation != 0:
        return None
    return farthest


def _bits(value: Fraction) -> int:
    return max(value.numerator.bit_length(), value.denominator.bit_length())


def _solve(
    equations: list[tuple[dict[int, Fraction], Fraction]], weight: Sequence[Fraction]
) -> dict[int, Fraction] | None:
    """A solution of the sparse system with every non-pivot unknown zero, or ``None`` if the
    equations contradict each other."""
    pivots: dict[int, tuple[dict[int, Fraction], Fraction]] = {}  # d_p = r - sum c_k d_k
    rank: dict[int, int] = {}  # pivot column -> creation order
    order: list[int] = []
    uses = Counter(k for coefficients, _ in equations for k in coefficients)
    work = 0
    for coefficients, right in sorted(equations, key=lambda e: len(e[0])):
        row = dict(coefficients)
        # a pivot row only mentions later pivots, so substituting oldest first visits each once
        pending = [rank[k] for k in row if k in rank]
        heapify(pending)
        while pending:
            known = order[heappop(pending)]
            factor = row.pop(known, None)
            if factor is None:
                continue
            others, value = pivots[known]
            right -= factor * value
            for k, c in others.items():
                if k not in row and k in rank:
                    heappush(pending, rank[k])
                updated = row.get(k, _ZERO) - factor * c
                if updated:
                    row[k] = updated
                else:
                    row.pop(k, None)
            bits = _bits(right) + _bits(factor)
            work += (len(others) + 1) * (1 + bits // 64)
            if work > MAX_WORK or _bits(right) > MAX_BITS:
                raise _BudgetError
        if not row:
            if right != 0:
                return None
            continue
        # among columns that can absorb nearly as much as the best, take the least shared one:
        # it creates the least fill-in
        best = max(abs(c) * weight[k] for k, c in row.items())
        pivot = min(
            (k for k, c in row.items() if abs(c) * weight[k] >= _PIVOT_SHARE * best),
            key=lambda k: (uses[k], -abs(row[k]) * weight[k], k),
        )
        scale = row.pop(pivot)
        pivots[pivot] = ({k: c / scale for k, c in row.items()}, right / scale)
        rank[pivot] = len(order)
        order.append(pivot)
    solution: dict[int, Fraction] = {}
    for pivot in reversed(order):
        others, value = pivots[pivot]
        for k, c in others.items():
            value -= c * solution.get(k, _ZERO)
        if _bits(value) > MAX_BITS:
            raise _BudgetError
        solution[pivot] = value
    return solution


def _correct(
    model: CanonicalRangedLP, base: list[Fraction], steps: Sequence[Fraction], one_at_a_time: bool
) -> tuple[list[Fraction] | None, str]:
    """Make violated rows tight until nothing is violated: all new ones together (fast), or only
    the worst one per round, which avoids tightening rows that another row's repair satisfies."""
    movable = [
        model.var_type(j) == "C"
        and not (model.col_lower[j] is not None and model.col_lower[j] == model.col_upper[j])
        for j in range(model.num_variables)
    ]
    active: dict[int, Fraction] = {}
    pinned: dict[int, Fraction] = {}
    candidate = list(base)
    # every round but the last adds a row or pins a column, so this bound cannot be reached
    rounds = model.num_rows + model.num_variables + 2
    for _ in range(min(rounds, MAX_SINGLE_ROUNDS) if one_at_a_time else rounds):
        grew = False
        worst: tuple[Fraction, int, Fraction] | None = None
        for i, row in enumerate(model.rows):
            activity = sum((a * candidate[j] for j, a in row), _ZERO)
            low, high = model.row_lower[i], model.row_upper[i]
            if low is not None and activity < low:
                target = low
            elif high is not None and activity > high:
                target = high
            else:
                continue
            if i in active:
                continue
            if not one_at_a_time:
                active[i] = target
                grew = True
                continue
            reach = sum((abs(a) * steps[j] for j, a in row), _ZERO)
            severity = abs(activity - target) / reach if reach else abs(activity - target)
            if worst is None or severity > worst[0]:
                worst = (severity, i, target)
        if worst is not None:
            active[worst[1]] = worst[2]
            grew = True
        for j, value in enumerate(candidate):
            low, high = model.col_lower[j], model.col_upper[j]
            outside = (low is not None and value < low) or (high is not None and value > high)
            if outside and movable[j] and j not in pinned:
                bound = low if low is not None and value < low else high
                if bound is not None:
                    pinned[j] = bound
                    grew = True
        if not grew:
            return candidate, "exact active-set correction"
        if len(active) > MAX_ACTIVE_ROWS:
            return None, "witness budget exceeded: too many active rows"
        start = [pinned.get(j, v) for j, v in enumerate(base)]
        equations = []
        for i, target in active.items():
            free = {j: a for j, a in model.rows[i] if movable[j] and j not in pinned}
            right = target - sum((a * start[j] for j, a in model.rows[i]), _ZERO)
            equations.append((free, right))
        solution = _solve(equations, steps)
        if solution is None:
            return None, "the tight constraints cannot be met together by continuous variables"
        candidate = [v + solution.get(j, _ZERO) for j, v in enumerate(start)]
        # stop early once a column has clearly left its neighbourhood
        if any(abs(v - base[j]) > 4 * steps[j] for j, v in enumerate(candidate)):
            return None, "meeting the tight constraints moves a variable beyond its tolerance"
    return None, "correction did not settle"


def find_witness(
    model: CanonicalRangedLP, x: Sequence[Fraction], tolerance: Fraction
) -> WitnessSearch:
    """Search for a witness next to ``x`` (discrete columns of ``x`` already exact integers or
    within the integrality tolerance of one)."""
    steps = _steps(x, tolerance)
    snapped = [v if model.var_type(j) == "C" else Fraction(round(v)) for j, v in enumerate(x)]
    base = list(snapped)
    for j in range(model.num_variables):  # fixed continuous columns take their only value
        low = model.col_lower[j]
        if model.var_type(j) == "C" and low is not None and low == model.col_upper[j]:
            base[j] = low
    base = _clip(model, base)
    roundings = [
        _clip(
            model,
            [v.limit_denominator(d) if model.var_type(j) == "C" else v for j, v in enumerate(base)],
        )
        for d in _DENOMINATORS
    ]
    for candidate in (base, *roundings):
        distance = confirm(model, x, candidate, tolerance)
        if distance is not None:
            return WitnessSearch(tuple(candidate), "direct", distance)
    failure = ""
    for one_at_a_time in (False, True):
        try:
            corrected, reason = _correct(model, base, steps, one_at_a_time)
        except _BudgetError:
            corrected, reason = None, "witness budget exceeded during exact elimination"
        if corrected is not None:
            distance = confirm(model, x, corrected, tolerance)
            if distance is not None:
                return WitnessSearch(tuple(corrected), reason, distance)
            reason = "no exactly feasible point was found within tolerance"
        failure = failure or reason
    return WitnessSearch(None, failure)


__all__ = ["MAX_ACTIVE_ROWS", "MAX_BITS", "MAX_WORK", "WitnessSearch", "confirm", "find_witness"]
