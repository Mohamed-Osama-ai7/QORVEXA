"""Re-verify a finished ``SolverRuntimeResult`` against the canonical model.

Trust model: the producer of the result may be wrong or dishonest. The only inputs taken from the
result are the *claimed outcome* and raw mathematical objects (primal and dual vectors, objective
value, certificate numbers). Each is checked with exact ``Fraction`` arithmetic against a canonical
model that the **caller** derived from the problem.

Never read as evidence: verification claims, metadata, solver termination status, failure text,
gap evidence (including its objective values and tolerances) and the lowering report's numbers.
Tolerances come only from the caller's ``VerificationPolicy``. The lowering-evidence hash is used
only to reject a result bound to a different model; matching it proves nothing.

Verdict statuses (``Recheck.status``); anything but the first three is refused:

* ``EXACT``: the reported point (or the certificate) holds in exact arithmetic.
* ``WITHIN_TOLERANCE``: the reported point is **not** exactly feasible, but an exactly feasible
  point was constructed and confirmed within ``tol * max(1, |x_j|)`` of it in every continuous
  variable (integers exact). ``witness_distance`` is the largest absolute distance. Passing the
  per-row tests alone never earns this status. See ``qorvexa.verification.witness``.
* ``INFEASIBLE``: the **model** has no feasible point, proven by an exact certificate.
* ``NUMERICALLY_UNCERTAIN``: neither established. Either the point passes the per-row tests but no
  nearby feasible point could be constructed, or its optimality rests only on rounding slack.
  This is not a claim that the model or point is infeasible. Never admissible.
* ``VERIFICATION_FAILED``: refused for a stated reason.

Optimum enclosure: ``optimum_lower`` / ``optimum_upper`` (original sense, exact rationals) enclose
the true optimal value when both are present: one side is the objective of the exactly feasible
witness, the other the weak-duality bound. With only a witness, only its side is stated. They are
about the optimum of the exact model, not about the number the solver reported.

What each accepted verdict establishes (feasibility and optimality are separate):

* ``SOLVED`` (code ``OK``): the point satisfies every bound and row of the model, exactly or within
  tolerance, and a weak-duality bound computed from the dual vector is within the gap tolerance of
  the objective. The bound is valid for *any* dual vector, so its origin does not matter. This is a
  **numerical** optimality gap, never an exact optimality proof.
* ``UNKNOWN`` with a point, only if the policy sets ``accept_unproven_feasible`` (code
  ``FEASIBLE_OPTIMALITY_UNPROVEN``, never ``OK``): the point is feasible (and integral) and its
  reported objective is right. Optimality is ``UNPROVEN``; no dual vector is looked at. Without that
  policy an ``UNKNOWN`` outcome is refused.
* ``INFEASIBLE``: an exact Farkas certificate.
  ``UNBOUNDED``: an exactly feasible anchor and an exact improving recession ray.
  Certificates use exact arithmetic only; no tolerance applies to them.

Mixed-integer models: an LP-relaxation dual bound is never used to certify integer optimality, even
when it happens to close the gap, so ``SOLVED`` is always refused (it claims an optimality that
cannot be shown here) and so is ``UNBOUNDED``. A feasible integer point is admissible only through
the ``UNKNOWN`` path above. An LP-relaxation Farkas certificate does prove MILP infeasibility.

For ``SOLVED``, beyond the gap tests below, ``c(witness) - dual bound`` (never negative) must be
within ``max(abs_tol * t, rel_tol * max(t, |variable part|))`` **without** any rounding term, so
cancellation between large terms cannot carry a visible suboptimality.

Numerical policy ``qorvexa-recheck-scaling/5`` (``u = 2**-53``, ``tol`` from the caller's policy):

* Row ``i`` may violate a bound ``b`` by ``max(base, rounding)``.
  ``base = tol * min(1, |b| if b != 0 else 1, s_i)``, where ``s_i`` is the largest coefficient
  magnitude of the row. A row written in tiny units is therefore judged in its own units
  (``1e-9*x <= 0`` still means ``x <= 0``), and a tiny bound is not swamped by ``tol``.
  ``rounding = min(4u * (sum_j |a_ij x_j| + |b|), tol * |b|)`` is the error that holding ``x`` and
  the lowered model in binary64 makes unavoidable. It is the only allowance above ``tol``; it is
  zero for a zero bound (cancellation earns nothing) and never exceeds the relative tolerance.
  A column bound is the case of one term with coefficient one.
  A row violation above ``min(rounding, repr)`` must **also** be repairable, where
  ``repr = |b - fl(b)| + sum_j |a_ij - fl(a_ij)| |x_j|`` is how far the row's exact data are from
  binary64. So the size of a row excuses nothing by itself. To be repairable: moving each continuous
  variable of the row by at most ``tol * max(1, |x_j|)``, and each integer or binary variable
  only onto its own exact integer, without leaving its bounds, must be able to remove
  it. So a large coefficient grants nothing on behalf of a variable that cannot move
  (``x0 + 1e-9*x1 <= 0`` with ``x0`` at its lower bound still means ``x1 <= 0``).
* Integer columns must be within ``integrality_tolerance`` of an integer (binary: of 0 or 1),
  **and** the point with those columns rounded exactly must still satisfy every bound and row. This
  stops an "almost zero" binary from switching a big-M row on.
  Once exact, an integer or binary value must lie inside its column bounds with **no** allowance.
  For a mixed-integer feasible point, the reported objective must hold for the exact-integer
  point as well as for the reported one, and the verdict states the former.
* Objective: with ``t = min(1, smallest nonzero |cost| of a column that can vary)`` and ``v``
  the objective without its constant part (the model offset plus the contribution of fixed
  columns), the gap must pass the policy's gap test **and** satisfy
  ``gap <= max(abs_tol * t, rel_tol * max(t, |v_primal|, |v_dual|), 4u * sum_j |c_j x_j|)``,
  the last sum over columns that can vary. The offset cancels exactly between primal and dual, so
  it earns no allowance. A reported objective is compared the same way, except that its rounding
  term includes the constant (the producer had to round the full sum to binary64), and it is never
  allowed further than ``max(abs_tol, rel_tol * |objective|)``.

Limitations (all fail closed unless stated):

* A row with a large coefficient and a zero bound gets no rounding allowance, so an honest point
  with ordinary floating-point error can be refused. So can solver output on a badly scaled model
  whose error exceeds the binary64 allowance.
* **May refuse:** the witness search is incomplete. A point next to a feasible one can be reported
  ``NUMERICALLY_UNCERTAIN``, and large models can exhaust its work budget.
* ``WITHIN_TOLERANCE`` is only as tight as ``tol * max(1, |x_j|)``: at ``|x_j| = 1e12`` the
  witness may be ``1e6`` away. Read ``witness_distance``.
* **May accept:** the relative gap is relative to the whole variable part of the objective, as a
  relative gap is defined: when large terms dominate it, a difference that is small against them
  is accepted even if it is large against a tiny-cost term.
* A model mixing tiny and ordinary costs whose variable objective is near zero is judged by the
  tiniest cost, so an honest point with ordinary solver error can be refused.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields, replace
from enum import StrEnum
from fractions import Fraction
from typing import Final

from qorvexa.contracts.solver_runtime import (
    MathOutcome,
    OptimalityTier,
    SolverRuntimeResult,
    parse_rational,
)
from qorvexa.problem_ir.canonical_lp import CanonicalRangedLP
from qorvexa.verification.verifier import (
    GapVerdict,
    PrimalCheck,
    VerificationPolicy,
    check_primal,
    dual_bound_min_form,
    evaluate_gap,
    exact_vector,
    repair_dual,
    safe_float,
    to_original_sense,
    verify_farkas,
    verify_unbounded,
)
from qorvexa.verification.witness import find_witness

RECHECK_ID: Final = "qorvexa.verification.recheck/6"
SCALING_POLICY_ID: Final = "qorvexa-recheck-scaling/5"
FEASIBLE_UNPROVEN: Final = "FEASIBLE_OPTIMALITY_UNPROVEN"
_ROUNDING: Final = Fraction(4, 2**53)  # 4u: point and model rounding, bounds and terms
_REPAIR_DENOMINATORS: Final = (10**6, 10**9)


class Feasibility(StrEnum):
    NOT_ESTABLISHED = "NOT_ESTABLISHED"
    EXACT = "EXACT"  # zero violation in exact arithmetic
    WITHIN_TOLERANCE = "WITHIN_TOLERANCE"  # an exactly feasible point lies within tolerance
    NUMERICALLY_UNCERTAIN = "NUMERICALLY_UNCERTAIN"  # residuals pass; nothing established


class VerdictStatus(StrEnum):
    EXACT = "EXACT"
    WITHIN_TOLERANCE = "WITHIN_TOLERANCE"
    NUMERICALLY_UNCERTAIN = "NUMERICALLY_UNCERTAIN"
    INFEASIBLE = "INFEASIBLE"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"


UNCERTAIN: Final = "NUMERICALLY_UNCERTAIN"


class Optimality(StrEnum):
    NOT_ESTABLISHED = "NOT_ESTABLISHED"
    UNPROVEN = "UNPROVEN"  # accepted as feasible only; nothing is said about optimality
    NUMERICAL_GAP = "NUMERICAL_GAP"  # never an exact proof


class Certificate(StrEnum):
    NONE = "NONE"
    EXACT_INFEASIBILITY = "EXACT_INFEASIBILITY"
    EXACT_UNBOUNDEDNESS = "EXACT_UNBOUNDEDNESS"


@dataclass(frozen=True)
class Recheck:
    """The verdict, with its own provenance (separate from whatever the producer claimed)."""

    accepted: bool
    code: str  # "OK", FEASIBLE_UNPROVEN, or a stable rejection code
    detail: str
    model_sha256: str
    policy_id: str
    verifier: str = RECHECK_ID
    scaling_policy_id: str = SCALING_POLICY_ID
    # every tolerance and switch that was in force, so a verdict can be reproduced
    policy_settings: tuple[tuple[str, float | bool], ...] = ()
    signed_gap: str | None = None  # exact, minimization form: primal - dual (< 0 possible
    # only for a point that is feasible within tolerance rather than exactly)
    feasibility: Feasibility = Feasibility.NOT_ESTABLISHED
    optimality: Optimality = Optimality.NOT_ESTABLISHED
    certificate: Certificate = Certificate.NONE
    max_violation: str | None = None  # exact rational
    objective: str | None = None  # exact rational, original objective sense, recomputed
    absolute_gap: float | None = None
    relative_gap: float | None = None
    witness_distance: str | None = None  # exact: largest continuous distance to the witness
    optimum_lower: str | None = None  # exact, original sense
    optimum_upper: str | None = None
    # (variable id, exact witness value) wherever the witness differs from the reported value
    witness_changes: tuple[tuple[str, str], ...] = ()

    @property
    def status(self) -> VerdictStatus:
        """The one-word verdict. It never says more than the fields it is derived from."""
        if not self.accepted:
            return (
                VerdictStatus.NUMERICALLY_UNCERTAIN
                if self.code == UNCERTAIN
                else VerdictStatus.VERIFICATION_FAILED
            )
        if self.certificate is Certificate.EXACT_INFEASIBILITY:
            return VerdictStatus.INFEASIBLE
        if self.feasibility is Feasibility.EXACT:
            return VerdictStatus.EXACT
        if self.feasibility is Feasibility.WITHIN_TOLERANCE:
            return VerdictStatus.WITHIN_TOLERANCE
        return VerdictStatus.VERIFICATION_FAILED


class _RefusedError(Exception):
    def __init__(
        self,
        code: str,
        detail: str,
        feasibility: Feasibility = Feasibility.NOT_ESTABLISHED,
    ) -> None:
        super().__init__(detail)
        self.code, self.detail, self.feasibility = code, detail, feasibility


@dataclass(frozen=True)
class _Feasible:
    x: list[Fraction]  # as reported
    primal: PrimalCheck
    witness: Sequence[Fraction]  # exactly feasible, within tolerance of x
    distance: Fraction

    @property
    def level(self) -> Feasibility:
        exact = self.primal.exactly_feasible and list(self.witness) == self.x
        return Feasibility.EXACT if exact else Feasibility.WITHIN_TOLERANCE


def snapshot(result: object) -> SolverRuntimeResult | None:
    """A freshly validated copy of ``result``, or ``None``.

    Only the exact contract type is accepted (no subclass or look-alike whose attributes can change
    between reads), and re-running the validators catches ``model_construct`` bypasses. Callers must
    go on using the returned copy, never the original object.
    """
    if type(result) is not SolverRuntimeResult:
        return None
    try:
        fields = SolverRuntimeResult.model_fields
        return SolverRuntimeResult(**{name: getattr(result, name) for name in fields})
    except Exception:  # any failure to revalidate means the object cannot be used
        return None


def _vector(mapping: Mapping[str, float] | None, ids: Sequence[str], name: str) -> list[Fraction]:
    if mapping is None:
        raise _RefusedError(f"{name}_MISSING", f"no {name.lower()} vector")
    if set(mapping) != set(ids) or len(mapping) != len(ids):
        raise _RefusedError(f"{name}_KEYS", f"{name.lower()} keys do not match the model exactly")
    values = [mapping[i] for i in ids]
    for value in values:
        if type(value) not in (int, float) or not math.isfinite(value):
            raise _RefusedError(
                f"{name}_VALUE", f"{name.lower()} has a non-finite or non-number value"
            )
    return exact_vector(values, len(ids), name.lower())


def _rationals(mapping: Mapping[str, str], ids: Sequence[str], name: str) -> list[Fraction]:
    if set(mapping) != set(ids) or len(mapping) != len(ids):
        raise _RefusedError(f"{name}_KEYS", f"{name.lower()} keys do not match the model exactly")
    return [parse_rational(mapping[i]) for i in ids]


def _allowed(
    bound: Fraction, tolerance: Fraction, scale: Fraction, magnitude: Fraction
) -> Fraction:
    """Largest violation of ``bound`` accepted for a row or column (see the numerical policy)."""
    base = tolerance * min(Fraction(1), scale, abs(bound) if bound != 0 else Fraction(1))
    return max(base, _rounding_allowance(bound, tolerance, magnitude))


def _rounding_allowance(bound: Fraction, tolerance: Fraction, magnitude: Fraction) -> Fraction:
    return min(_ROUNDING * (magnitude + abs(bound)), tolerance * abs(bound))


def _violations(model: CanonicalRangedLP, x: Sequence[Fraction], tolerance: Fraction) -> list[str]:
    """Every bound or row whose violation exceeds what its own scale allows."""
    found: list[str] = []

    def side(
        label: str,
        value: Fraction,
        bounds: tuple[Fraction | None, Fraction | None],
        scale: Fraction,
        magnitude: Fraction,
    ) -> None:
        lo, hi = bounds
        if lo is not None and lo - value > _allowed(lo, tolerance, scale, magnitude):
            found.append(f"{label} below its lower bound by {float(lo - value):.3g}")
        if hi is not None and value - hi > _allowed(hi, tolerance, scale, magnitude):
            found.append(f"{label} above its upper bound by {float(value - hi):.3g}")

    for j, name in enumerate(model.variable_ids):
        limits = (model.col_lower[j], model.col_upper[j])
        if model.var_type(j) != "C" and x[j].denominator == 1:
            found.extend(_outside(f"variable {name}", x[j], limits))  # exact domain
        else:
            side(f"variable {name}", x[j], limits, Fraction(1), abs(x[j]))
    for i, row in enumerate(model.rows):
        terms = [a * x[j] for j, a in row]
        activity = sum(terms, Fraction(0))
        magnitude = sum((abs(t) for t in terms), Fraction(0))
        side(
            f"row {model.row_ids[i]}",
            activity,
            (model.row_lower[i], model.row_upper[i]),
            max((abs(a) for _, a in row), default=Fraction(1)),
            magnitude,
        )
        for bound, excess, direction in (
            (model.row_lower[i], _below(model.row_lower[i], activity), 1),
            (model.row_upper[i], _above(model.row_upper[i], activity), -1),
        ):
            if (
                bound is not None
                and excess > _unrepaired_allowance(bound, x, row, tolerance, magnitude)
                and excess > _repair_capacity(model, x, row, direction, tolerance)
            ):
                found.append(
                    f"row {model.row_ids[i]} cannot be repaired within tolerance "
                    f"(excess {float(excess):.3g})"
                )
    return found


def _outside(
    label: str, value: Fraction, bounds: tuple[Fraction | None, Fraction | None]
) -> list[str]:
    """Violations of ``bounds`` with no allowance at all."""
    lo, hi = bounds
    found = []
    if lo is not None and value < lo:
        found.append(f"{label} below its lower bound by {float(lo - value):.3g}")
    if hi is not None and value > hi:
        found.append(f"{label} above its upper bound by {float(value - hi):.3g}")
    return found


def _representation_error(
    bound: Fraction, x: Sequence[Fraction], row: Sequence[tuple[int, Fraction]]
) -> Fraction:
    """How much the exact excess can differ from the excess against the nearest binary64 data:
    ``|b - fl(b)| + sum_j |a_ij - fl(a_ij)| |x_j|``. Zero when the row is representable. A point
    that satisfies the lowered row exactly never exceeds the true row by more than this."""
    error = abs(bound - Fraction(float(bound)))
    for j, a in row:
        error += abs(a - Fraction(float(a))) * abs(x[j])
    return error


def _unrepaired_allowance(
    bound: Fraction,
    x: Sequence[Fraction],
    row: Sequence[tuple[int, Fraction]],
    tolerance: Fraction,
    magnitude: Fraction,
) -> Fraction:
    """Excess that needs no repair. Never more than the row's rounding allowance, and only as much
    as the data's representation error: a large row earns nothing merely by being large."""
    return min(
        _representation_error(bound, x, row),
        _rounding_allowance(bound, tolerance, magnitude),
    )


def _below(bound: Fraction | None, value: Fraction) -> Fraction:
    return Fraction(0) if bound is None else max(Fraction(0), bound - value)


def _above(bound: Fraction | None, value: Fraction) -> Fraction:
    return Fraction(0) if bound is None else max(Fraction(0), value - bound)


def _repair_capacity(
    model: CanonicalRangedLP,
    x: Sequence[Fraction],
    row: Sequence[tuple[int, Fraction]],
    direction: int,
    tolerance: Fraction,
) -> Fraction:
    """How far the row's activity can move (``direction`` +1 up, -1 down) while every variable
    stays inside its bounds. A continuous variable moves by at most ``tolerance * max(1, |x_j|)``.
    A discrete variable gets no tolerance step: it can only move onto its own exact integer, so one
    that already holds an integer contributes nothing."""
    total = Fraction(0)
    for j, a in row:
        increase = (a > 0) == (direction > 0)
        if model.var_type(j) == "C":
            step = tolerance * max(Fraction(1), abs(x[j]))
        else:
            to_integer = Fraction(round(x[j])) - x[j]
            step = max(Fraction(0), to_integer if increase else -to_integer)
        limit = model.col_upper[j] if increase else model.col_lower[j]
        if limit is not None:
            step = min(step, max(Fraction(0), limit - x[j] if increase else x[j] - limit))
        total += abs(a) * step
    return total


def _check_integrality(model: CanonicalRangedLP, x: Sequence[Fraction], tol: Fraction) -> None:
    for j, name in enumerate(model.variable_ids):
        # canonical column types are "C" (continuous), "I" (integer) and "B" (binary)
        kind = model.var_type(j)
        if kind == "C":
            continue
        if abs(x[j] - round(x[j])) > tol or (kind == "B" and round(x[j]) not in (0, 1)):
            what = "binary" if kind == "B" else "integer"
            raise _RefusedError("NOT_INTEGRAL", f"{what} variable {name} has value {float(x[j])!r}")


def _with_exact_integers(model: CanonicalRangedLP, x: Sequence[Fraction]) -> list[Fraction]:
    return [v if model.var_type(j) == "C" else Fraction(round(v)) for j, v in enumerate(x)]


def _feasible_point(
    model: CanonicalRangedLP, result: SolverRuntimeResult, policy: VerificationPolicy
) -> _Feasible:
    """The result's point, shown to be integral and next to an exactly feasible point. Says
    nothing about optimality."""
    x = _vector(result.primal_solution, model.variable_ids, "PRIMAL")
    _check_integrality(model, x, Fraction(policy.integrality_tolerance))
    tolerance = Fraction(policy.primal_tolerance)
    rounded = _with_exact_integers(model, x)
    # Both the exact-integer point and the reported point must pass. The rounded one is judged
    # first, so that a failure caused by an inexact integer is reported as such.
    if rounded != x:
        broken = _violations(model, rounded, tolerance)
        if broken:
            raise _RefusedError(
                "INTEGER_ROUNDING_INFEASIBLE",
                "with integer columns rounded exactly: " + "; ".join(broken[:3]),
            )
    broken = _violations(model, x, tolerance)
    if broken or model.empty_infeasible_rows:
        raise _RefusedError("PRIMAL_INFEASIBLE", "; ".join(broken[:3]) or "model has an empty row")
    primal = check_primal(model, x)
    if primal.exactly_feasible and rounded == x:
        return _Feasible(x, primal, x, Fraction(0))
    stuck = _unadjustable_violation(model, rounded)
    if stuck is not None:
        raise _RefusedError("PRIMAL_INFEASIBLE", stuck)
    search = find_witness(model, x, tolerance)
    if search.point is None:
        raise _RefusedError(
            UNCERTAIN,
            "every row is within tolerance, but no exactly feasible point was established nearby: "
            + search.reason,
            Feasibility.NUMERICALLY_UNCERTAIN,
        )
    return _Feasible(x, primal, search.point, search.max_distance)


def _unadjustable_violation(model: CanonicalRangedLP, point: Sequence[Fraction]) -> str | None:
    """An exactly violated row that no continuous variable can change: then the integers
    themselves break it, whatever the tolerances say."""
    for i, row in enumerate(model.rows):
        if any(model.var_type(j) == "C" and not _fixed(model, j) for j, _ in row):
            continue
        if any(model.var_type(j) == "C" for j, _ in row):
            continue  # fixed continuous columns may differ from their reported value
        activity = sum((a * point[j] for j, a in row), Fraction(0))
        excess = max(_below(model.row_lower[i], activity), _above(model.row_upper[i], activity))
        if excess > 0:
            return (
                f"integer row {model.row_ids[i]} is violated by {float(excess):.3g} "
                "with exact integers"
            )
    return None


def _witness_changes(model: CanonicalRangedLP, point: _Feasible) -> tuple[tuple[str, str], ...]:
    return tuple(
        (name, str(w))
        for name, w, v in zip(model.variable_ids, point.witness, point.x, strict=True)
        if w != v
    )


def _fixed(model: CanonicalRangedLP, j: int) -> bool:
    return model.col_lower[j] is not None and model.col_lower[j] == model.col_upper[j]


def _constant_part(model: CanonicalRangedLP) -> Fraction:
    """The part of the objective no feasible point can change."""
    total = model.offset
    for j, cost in enumerate(model.cost):
        value = model.col_lower[j]
        if _fixed(model, j) and value is not None:
            total += cost * value
    return total


def _variable_terms(model: CanonicalRangedLP, x: Sequence[Fraction]) -> Fraction:
    return sum(
        (abs(c * x[j]) for j, c in enumerate(model.cost) if not _fixed(model, j)), Fraction(0)
    )


def _cost_scale(model: CanonicalRangedLP) -> Fraction:
    """The smallest unit of objective that matters: no large or fixed column can raise it."""
    costs = [abs(c) for j, c in enumerate(model.cost) if c != 0 and not _fixed(model, j)]
    return min([Fraction(1), *costs])


def _checked_objective(
    model: CanonicalRangedLP,
    result: SolverRuntimeResult,
    policy: VerificationPolicy,
    x: Sequence[Fraction],
    primal: PrimalCheck,
) -> Fraction:
    """The recomputed objective (original sense), after checking the reported one against it."""
    objective = to_original_sense(model, primal.objective_min_form)
    reported = result.objective_value
    if reported is None or not math.isfinite(reported):
        raise _RefusedError("OBJECTIVE_MISSING", "no finite reported objective")
    absolute = Fraction(policy.absolute_gap_tolerance)
    relative = Fraction(policy.relative_gap_tolerance)
    scaled = max(
        absolute * _cost_scale(model),
        relative * abs(primal.objective_min_form - _constant_part(model)),
        # the producer rounded the full sum, constant included, to binary64
        _ROUNDING * (_variable_terms(model, x) + abs(_constant_part(model))),
    )
    allowed = min(scaled, max(absolute, relative * abs(objective)))
    if abs(Fraction(reported) - objective) > allowed:
        raise _RefusedError(
            "OBJECTIVE_MISMATCH",
            f"reported {reported!r}, recomputed {safe_float(objective)!r}",
        )
    return objective


def _scaled_gap_ok(
    model: CanonicalRangedLP,
    policy: VerificationPolicy,
    x: Sequence[Fraction],
    primal: PrimalCheck,
    y: Sequence[Fraction],
) -> bool:
    """The scale-aware condition a gap must meet *in addition to* ``evaluate_gap``."""
    dual = dual_bound_min_form(model, y)
    if dual is None:
        return False
    unit = _cost_scale(model)
    constant = _constant_part(model)
    variable_part = max(unit, abs(primal.objective_min_form - constant), abs(dual - constant))
    allowed = max(
        Fraction(policy.absolute_gap_tolerance) * unit,
        Fraction(policy.relative_gap_tolerance) * variable_part,
        # only the variable terms: the constant cancels exactly in primal - dual
        _ROUNDING * _variable_terms(model, x),
    )
    return abs(primal.objective_min_form - dual) <= allowed


def _uncertified_gap(
    model: CanonicalRangedLP,
    policy: VerificationPolicy,
    attained: Fraction,
    y: Sequence[Fraction],
) -> str | None:
    """Why the optimum is not pinned down tightly enough, or ``None``. ``attained`` belongs to an
    exactly feasible point, so ``attained - D(y)`` bounds its true suboptimality."""
    bound = dual_bound_min_form(model, y)
    if bound is None:
        return "no finite dual bound"
    unit = _cost_scale(model)
    constant = _constant_part(model)
    allowed = max(
        Fraction(policy.absolute_gap_tolerance) * unit,
        Fraction(policy.relative_gap_tolerance)
        * max(unit, abs(attained - constant), abs(bound - constant)),
    )
    if attained - bound <= allowed:
        return None
    return (
        "optimality rests only on rounding slack: the best feasible point established may be "
        f"{float(attained - bound):.3g} from the optimum, "
        f"more than the {float(allowed):.3g} allowed"
    )


def _enclosure(
    model: CanonicalRangedLP, bound_min: Fraction | None, attained_min: Fraction
) -> tuple[str | None, str | None]:
    """(lower, upper) for the optimal value in the model's own sense."""
    low, high = bound_min, attained_min
    if model.original_sense == "maximize":
        flipped = None if bound_min is None else to_original_sense(model, bound_min)
        return str(to_original_sense(model, attained_min)), (
            None if flipped is None else str(flipped)
        )
    return None if low is None else str(low), str(high)


def _signed_gap(model: CanonicalRangedLP, primal: PrimalCheck, y: Sequence[Fraction]) -> str | None:
    dual = dual_bound_min_form(model, y)
    return None if dual is None else str(primal.objective_min_form - dual)


def _solved(
    model: CanonicalRangedLP, result: SolverRuntimeResult, policy: VerificationPolicy
) -> Recheck:
    point = _feasible_point(model, result, policy)
    x, primal = point.x, point.primal
    attained = check_primal(model, point.witness).objective_min_form
    # From here feasibility is established; optimality is a separate question.
    if model.is_mip:
        raise _RefusedError(
            "MIP_OPTIMALITY_NOT_CERTIFIABLE",
            "an LP dual bound does not certify mixed-integer optimality",
        )
    if result.optimality_tier is not OptimalityTier.GAP_NUMERICAL:
        raise _RefusedError("OPTIMALITY_NOT_CLAIMED", "SOLVED without a numerical-gap tier")
    y = _vector(result.dual_solution, model.row_ids, "DUAL")
    rounding_only: list[str] = []

    def judged(multipliers: Sequence[Fraction]) -> tuple[bool, GapVerdict]:
        verdict = evaluate_gap(model, primal, multipliers, policy)
        ok = verdict.accepted and _scaled_gap_ok(model, policy, x, primal, multipliers)
        if ok:
            excess = _uncertified_gap(model, policy, attained, multipliers)
            if excess is not None:
                rounding_only.append(excess)
                ok = False
        return ok, verdict

    proven, gap = judged(y)
    used: Sequence[Fraction] = y
    if not proven:
        # The same exact-checked repairs the fabric applies. A repaired vector is still judged
        # only by the weak-duality bound it yields, so a repair cannot manufacture optimality.
        candidates = [y, *([v.limit_denominator(d) for v in y] for d in _REPAIR_DENOMINATORS)]
        for candidate in candidates:
            repaired = repair_dual(model, candidate)
            if repaired is not None:
                retry_ok, retry = judged(repaired[1])
                if retry_ok:
                    proven, gap, used = True, retry, repaired[1]
                    break
    if not proven:
        if rounding_only:
            raise _RefusedError(UNCERTAIN, rounding_only[0], point.level)
        reason = "gap exceeds the scale-aware tolerance" if gap.accepted else gap.reason
        raise _RefusedError("OPTIMALITY_NOT_VERIFIED", reason[:300])
    # Must stay the LAST check: callers may treat OBJECTIVE_MISMATCH as "the point is verified and
    # only the reported number is wrong", so no other check may be left unrun when it is raised.
    objective = _checked_objective(model, result, policy, x, primal)
    bound = dual_bound_min_form(model, used)
    if bound is None:  # unreachable: the gap tests passed on this vector
        raise _RefusedError("OPTIMALITY_NOT_VERIFIED", "no finite dual bound", point.level)
    lower, upper = _enclosure(model, bound, attained)
    return Recheck(
        True,
        "OK",
        "an exactly feasible point within tolerance and a numerical optimality gap re-verified",
        feasibility=point.level,
        witness_distance=str(point.distance),
        witness_changes=_witness_changes(model, point),
        optimum_lower=lower,
        optimum_upper=upper,
        optimality=Optimality.NUMERICAL_GAP,
        max_violation=str(primal.max_violation),
        objective=str(objective),
        absolute_gap=gap.absolute_gap,
        relative_gap=gap.relative_gap,
        signed_gap=_signed_gap(model, primal, used),
        model_sha256=model.model_sha256,
        policy_id=policy.policy_id,
    )


def _feasible_only(
    model: CanonicalRangedLP, result: SolverRuntimeResult, policy: VerificationPolicy
) -> Recheck:
    """An UNKNOWN outcome carrying a point: admissible as feasible, never as optimal."""
    point = _feasible_point(model, result, policy)
    x, primal = point.x, point.primal
    rounded = _with_exact_integers(model, x)
    # The admissible point has exact integers, so the reported number must hold for it, and the
    # verdict states its objective. It must also hold for the point as reported.
    objective = _checked_objective(model, result, policy, rounded, check_primal(model, rounded))
    if rounded != x:
        _checked_objective(model, result, policy, x, primal)
    attained = check_primal(model, point.witness).objective_min_form
    lower, upper = _enclosure(model, None, attained)
    return Recheck(
        True,
        FEASIBLE_UNPROVEN,
        "feasible point and objective re-verified; optimality is not proven",
        feasibility=point.level,
        witness_distance=str(point.distance),
        witness_changes=_witness_changes(model, point),
        optimum_lower=lower,
        optimum_upper=upper,
        optimality=Optimality.UNPROVEN,
        max_violation=str(primal.max_violation),
        objective=str(objective),
        model_sha256=model.model_sha256,
        policy_id=policy.policy_id,
    )


def _infeasible(
    model: CanonicalRangedLP, result: SolverRuntimeResult, policy: VerificationPolicy
) -> Recheck:
    evidence = result.infeasibility_evidence
    if evidence is None or evidence.model_sha256 != model.model_sha256:
        raise _RefusedError("CERTIFICATE_MISSING", "no infeasibility certificate for this model")
    y = _rationals(evidence.multipliers, model.row_ids, "FARKAS")
    if not verify_farkas(model, y).verified:
        raise _RefusedError("CERTIFICATE_INVALID", "the multipliers do not prove infeasibility")
    return Recheck(
        True,
        "OK",
        "exact Farkas certificate re-verified against the model",
        certificate=Certificate.EXACT_INFEASIBILITY,
        model_sha256=model.model_sha256,
        policy_id=policy.policy_id,
    )


def _unbounded(
    model: CanonicalRangedLP, result: SolverRuntimeResult, policy: VerificationPolicy
) -> Recheck:
    if model.is_mip:
        raise _RefusedError(
            "MIP_UNBOUNDEDNESS_NOT_CERTIFIABLE", "an LP ray does not prove a MILP unbounded"
        )
    evidence = result.unbounded_evidence
    if evidence is None or evidence.model_sha256 != model.model_sha256:
        raise _RefusedError("CERTIFICATE_MISSING", "no unboundedness certificate for this model")
    anchor = _rationals(evidence.feasible_anchor, model.variable_ids, "ANCHOR")
    ray = _rationals(evidence.improving_ray, model.variable_ids, "RAY")
    if model.empty_infeasible_rows or not verify_unbounded(model, anchor, ray).verified:
        raise _RefusedError("CERTIFICATE_INVALID", "anchor and ray do not prove unboundedness")
    return Recheck(
        True,
        "OK",
        "exact anchor and improving ray re-verified against the model",
        feasibility=Feasibility.EXACT,
        certificate=Certificate.EXACT_UNBOUNDEDNESS,
        model_sha256=model.model_sha256,
        policy_id=policy.policy_id,
    )


def recheck_result(
    model: CanonicalRangedLP,
    result: SolverRuntimeResult,
    policy: VerificationPolicy | None = None,
) -> Recheck:
    """Independently verify ``result`` against ``model``. Never raises for a bad result."""
    policy = policy or VerificationPolicy()
    verdict = _judge(model, result, policy)
    settings = tuple(
        (f.name, getattr(policy, f.name)) for f in fields(policy) if f.name != "policy_id"
    )
    return replace(verdict, policy_settings=settings)


def _judge(model: CanonicalRangedLP, result: object, policy: VerificationPolicy) -> Recheck:
    def refused(
        code: str, detail: str, feasibility: Feasibility = Feasibility.NOT_ESTABLISHED
    ) -> Recheck:
        return Recheck(
            False, code, detail, model.model_sha256, policy.policy_id, feasibility=feasibility
        )

    fresh = snapshot(result)
    if fresh is None:
        return refused("MALFORMED_RESULT", "not a valid SolverRuntimeResult")
    low = fresh.lowering_evidence
    if low is None or low.model_sha256 != model.model_sha256:
        return refused("MODEL_BINDING", "the result is not bound to this canonical model")
    check = {
        MathOutcome.SOLVED: _solved,
        MathOutcome.INFEASIBLE: _infeasible,
        MathOutcome.UNBOUNDED: _unbounded,
    }.get(fresh.outcome)
    if (
        fresh.outcome is MathOutcome.UNKNOWN
        and policy.accept_unproven_feasible
        and fresh.primal_solution is not None
    ):
        check = _feasible_only
    if check is None:  # UNKNOWN, FAILED (including timeouts and "no solution")
        return refused("NO_MATHEMATICAL_CLAIM", f"outcome {fresh.outcome.value} asserts nothing")
    try:
        return check(model, fresh, policy)
    except _RefusedError as exc:
        return refused(exc.code, exc.detail, exc.feasibility)
    except Exception as exc:  # fail closed: anything unexpected is not a verification
        return refused("VERIFICATION_ERROR", f"{type(exc).__name__}: {str(exc)[:200]}")


__all__ = [
    "FEASIBLE_UNPROVEN",
    "RECHECK_ID",
    "SCALING_POLICY_ID",
    "Certificate",
    "Feasibility",
    "Optimality",
    "Recheck",
    "VerdictStatus",
    "recheck_result",
    "snapshot",
]
