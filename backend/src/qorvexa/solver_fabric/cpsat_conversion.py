"""Exact, overflow-checked conversion of a lowered integer model into a CP-SAT integer model.

CP-SAT works on int64 variables, int64 coefficients and int64 bounds. This module decides whether a
lowered model (the binary64 IR carried by a `WorkerRequest`) can be represented that way WITHOUT
changing the mathematical problem, and builds the integer data when it can. When it cannot, it
returns an explicit `CpSatUnsupported` with a stable code; it never rounds, truncates or guesses.

Rules (every one is enforced and tested)
----------------------------------------
* Only models whose every column is integer or binary qualify. A continuous column, or a pure LP,
  is unsupported (`CONTINUOUS_VARIABLE`, `NOT_AN_INTEGER_MODEL`): CP-SAT is not an LP solver.
* Every integer column needs finite bounds (`UNBOUNDED_INTEGER_DOMAIN`). For an integer column
  ``ceil(lower)`` / ``floor(upper)`` is an exact restatement of the domain, not an approximation.
  Domain magnitudes are capped at 2**53 so that integer solutions travel as binary64 exactly.
* A binary64 value is accepted only if its shortest round-trip decimal has at most
  `MAX_SIGNIFICANT_DIGITS` significant digits and `MAX_DECIMAL_PLACES` decimals
  (`COEFFICIENT_NOT_DECIMAL`). Such a decimal is exactly the number the user wrote, because every
  decimal of at most 15 significant digits survives binary64 unchanged. A value like 1/3 (or
  0.1 + 0.2) is therefore rejected rather than approximated.
* Each row is scaled by its own positive integer ``s`` (the lcm of its coefficient denominators,
  then divided by the gcd of the scaled coefficients), so every coefficient is an exact integer. A
  row bound ``b`` becomes ``ceil(b*s)`` (lower) or ``floor(b*s)`` (upper): because every column is
  an integer, the scaled activity is an integer, so this is an exact equivalence (counted in
  ``tightened_row_bounds``), not a relaxation or a rounding of the model.
* The objective is scaled by a single positive integer. The objective offset never enters the
  solver; it is added back exactly.
* Every scaled coefficient, bound and worst-case row/objective activity must stay within
  `INT_SAFE_LIMIT` (2**60), a safety margin below int64 (`INT64_OVERFLOW_RISK`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Final

from qorvexa.problem_ir.canonical_lp import LoweredLP

MAX_SIGNIFICANT_DIGITS: Final = 15
MAX_DECIMAL_PLACES: Final = 9
MAX_ABS_DOMAIN: Final = 2**53  # integer solutions are returned as binary64 and must stay exact
INT_SAFE_LIMIT: Final = 2**60  # margin below int64 (2**63 - 1)

# Stable reason codes
NOT_AN_INTEGER_MODEL: Final = "NOT_AN_INTEGER_MODEL"
CONTINUOUS_VARIABLE: Final = "CONTINUOUS_VARIABLE"
UNBOUNDED_INTEGER_DOMAIN: Final = "UNBOUNDED_INTEGER_DOMAIN"
EMPTY_INTEGER_DOMAIN: Final = "EMPTY_INTEGER_DOMAIN"
DOMAIN_TOO_LARGE: Final = "DOMAIN_TOO_LARGE"
COEFFICIENT_NOT_DECIMAL: Final = "COEFFICIENT_NOT_DECIMAL"
INT64_OVERFLOW_RISK: Final = "INT64_OVERFLOW_RISK"
EMPTY_ROW_INFEASIBLE: Final = "EMPTY_ROW_INFEASIBLE"


@dataclass(frozen=True)
class CpSatUnsupported:
    """The model cannot be represented in CP-SAT without changing the problem."""

    code: str
    detail: str

    def __str__(self) -> str:
        return f"{self.code}: {self.detail}"


@dataclass(frozen=True)
class CpSatRow:
    columns: tuple[int, ...]
    coefficients: tuple[int, ...]
    lower: int | None  # None = unbounded below
    upper: int | None
    scale: int  # the original row (all columns integer) is `scale / divisor` times this row
    divisor: int


@dataclass(frozen=True)
class CpSatModel:
    """Integer data for CP-SAT: minimize sum(objective[j]*x[j]) over these rows and domains.

    The original objective value is ``Fraction(sum(objective[j]*x[j]), objective_scale) + offset``.
    """

    num_variables: int
    lower: tuple[int, ...]
    upper: tuple[int, ...]
    is_boolean: tuple[bool, ...]
    rows: tuple[CpSatRow, ...]
    objective: tuple[int, ...]  # dense, one per column
    objective_scale: int
    offset: Fraction
    tightened_row_bounds: int
    max_row_scale: int
    max_abs_coefficient: int

    def objective_value(self, x: tuple[int, ...]) -> Fraction:
        total = sum(c * v for c, v in zip(self.objective, x, strict=True))
        return Fraction(total, self.objective_scale) + self.offset


def decimal_fraction(value: float) -> Fraction | None:
    """The exact decimal a binary64 stands for, or None when it is not a short decimal."""
    if not math.isfinite(value):
        return None
    if value == 0:
        return Fraction(0)
    d = Decimal(repr(float(value))).normalize()  # shortest round-trip decimal, no trailing zeros
    sign, digits, exponent = d.as_tuple()
    del sign
    if not isinstance(exponent, int):  # pragma: no cover - finite input
        return None
    if len(digits) > MAX_SIGNIFICANT_DIGITS or -exponent > MAX_DECIMAL_PLACES:
        return None
    return Fraction(d)


def _lcm(a: int, b: int) -> int:
    return a // math.gcd(a, b) * b


def _ceil(f: Fraction) -> int:
    return -((-f.numerator) // f.denominator)


def _floor(f: Fraction) -> int:
    return f.numerator // f.denominator


def convert_to_cpsat(ir: LoweredLP) -> CpSatModel | CpSatUnsupported:
    """Build the CP-SAT integer model for ``ir`` or say precisely why that is not possible."""
    n = ir.num_variables
    if not ir.var_types:
        return CpSatUnsupported(NOT_AN_INTEGER_MODEL, "the model is a continuous LP")
    if any(t == "C" for t in ir.var_types):
        count = sum(1 for t in ir.var_types if t == "C")
        return CpSatUnsupported(
            CONTINUOUS_VARIABLE, f"{count} continuous column(s); CP-SAT needs integer columns only"
        )

    lower: list[int] = []
    upper: list[int] = []
    boolean: list[bool] = []
    for j in range(n):
        lo_f, hi_f = ir.col_lower[j], ir.col_upper[j]
        if math.isinf(lo_f) or math.isinf(hi_f):
            return CpSatUnsupported(
                UNBOUNDED_INTEGER_DOMAIN, f"integer column {j} has an infinite bound"
            )
        lo, hi = decimal_fraction(lo_f), decimal_fraction(hi_f)
        if lo is None or hi is None:
            return CpSatUnsupported(
                COEFFICIENT_NOT_DECIMAL, f"column {j} bound is not a short exact decimal"
            )
        lo_i, hi_i = _ceil(lo), _floor(hi)
        if lo_i > hi_i:
            return CpSatUnsupported(EMPTY_INTEGER_DOMAIN, f"column {j} has no integer value")
        if max(abs(lo_i), abs(hi_i)) > MAX_ABS_DOMAIN:
            return CpSatUnsupported(DOMAIN_TOO_LARGE, f"column {j} domain exceeds 2**53")
        lower.append(lo_i)
        upper.append(hi_i)
        boolean.append(ir.var_types[j] == "B" and lo_i >= 0 and hi_i <= 1)

    rows: list[CpSatRow] = []
    tightened = 0
    max_scale = 1
    max_coef = 0
    for i in range(ir.num_rows):
        start, stop = ir.row_start[i], ir.row_start[i + 1]
        merged: dict[int, Fraction] = {}
        for k in range(start, stop):
            f = decimal_fraction(ir.values[k])
            if f is None:
                return CpSatUnsupported(
                    COEFFICIENT_NOT_DECIMAL,
                    f"row {i} has a coefficient that is not a short exact decimal",
                )
            merged[ir.col_index[k]] = merged.get(ir.col_index[k], Fraction(0)) + f
        entries = [(j, c) for j, c in sorted(merged.items()) if c != 0]
        lo_f, hi_f = ir.row_lower[i], ir.row_upper[i]
        lo_b = None if math.isinf(lo_f) else decimal_fraction(lo_f)
        hi_b = None if math.isinf(hi_f) else decimal_fraction(hi_f)
        if (not math.isinf(lo_f) and lo_b is None) or (not math.isinf(hi_f) and hi_b is None):
            return CpSatUnsupported(
                COEFFICIENT_NOT_DECIMAL, f"row {i} bound is not a short exact decimal"
            )
        if not entries:
            if (lo_b is not None and lo_b > 0) or (hi_b is not None and hi_b < 0):
                return CpSatUnsupported(
                    EMPTY_ROW_INFEASIBLE, f"row {i} has no entries and excludes 0"
                )
            continue
        if lo_b is None and hi_b is None:
            continue  # a free row constrains nothing
        scale = 1
        for _, c in entries:
            scale = _lcm(scale, c.denominator)
        ints = [int(c * scale) for _, c in entries]
        divisor = 0
        for v in ints:
            divisor = math.gcd(divisor, abs(v))
        divisor = max(divisor, 1)
        ints = [v // divisor for v in ints]
        factor = Fraction(scale, divisor)  # row_activity_int = factor * original activity
        row_lo = None if lo_b is None else _ceil(lo_b * factor)
        row_hi = None if hi_b is None else _floor(hi_b * factor)
        if (lo_b is not None and Fraction(row_lo or 0) != lo_b * factor) or (
            hi_b is not None and Fraction(row_hi or 0) != hi_b * factor
        ):
            tightened += 1
        activity = 0
        for (j, _), a in zip(entries, ints, strict=True):
            activity += abs(a) * max(abs(lower[j]), abs(upper[j]))
        bound_mag = max(
            abs(row_lo) if row_lo is not None else 0, abs(row_hi) if row_hi is not None else 0
        )
        if max(activity, bound_mag, *(abs(a) for a in ints)) > INT_SAFE_LIMIT:
            return CpSatUnsupported(INT64_OVERFLOW_RISK, f"row {i} exceeds the int64 safety limit")
        max_scale = max(max_scale, scale)
        max_coef = max(max_coef, *(abs(a) for a in ints))
        rows.append(
            CpSatRow(
                columns=tuple(j for j, _ in entries),
                coefficients=tuple(ints),
                lower=row_lo,
                upper=row_hi,
                scale=scale,
                divisor=divisor,
            )
        )

    costs: list[Fraction] = []
    for j in range(n):
        f = decimal_fraction(ir.cost[j])
        if f is None:
            return CpSatUnsupported(
                COEFFICIENT_NOT_DECIMAL,
                f"objective coefficient of column {j} is not a short exact decimal",
            )
        costs.append(f)
    obj_scale = 1
    for c in costs:
        obj_scale = _lcm(obj_scale, c.denominator)
    objective = tuple(int(c * obj_scale) for c in costs)
    worst = sum(abs(a) * max(abs(lower[j]), abs(upper[j])) for j, a in enumerate(objective))
    if max(worst, *(abs(a) for a in objective), 1) > INT_SAFE_LIMIT:
        return CpSatUnsupported(INT64_OVERFLOW_RISK, "objective exceeds the int64 safety limit")
    max_scale = max(max_scale, obj_scale)
    max_coef = max(max_coef, *(abs(a) for a in objective), 0)

    return CpSatModel(
        num_variables=n,
        lower=tuple(lower),
        upper=tuple(upper),
        is_boolean=tuple(boolean),
        rows=tuple(rows),
        objective=objective,
        objective_scale=obj_scale,
        offset=Fraction(ir.offset),
        tightened_row_bounds=tightened,
        max_row_scale=max_scale,
        max_abs_coefficient=max_coef,
    )
