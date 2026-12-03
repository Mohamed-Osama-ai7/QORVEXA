"""Ground truth for small continuous models, independent of the verifier: does the exact model
have a point with ``|y_j - x_j| <= tol * max(1, |x_j|)``? Decided by exact Fourier-Motzkin
elimination (shares no code or method with ``qorvexa.verification``)."""

from __future__ import annotations

from fractions import Fraction

from qorvexa.problem_ir.canonical_lp import CanonicalRangedLP

Inequality = tuple[tuple[Fraction, ...], Fraction]  # sum a_j y_j <= b


def _normal(a: tuple[Fraction, ...], b: Fraction) -> Inequality:
    lead = next((abs(v) for v in a if v), None)
    return (a, b) if lead is None else (tuple(v / lead for v in a), b / lead)


def _tighten(system: list[Inequality]) -> list[Inequality]:
    best: dict[tuple[Fraction, ...], Fraction] = {}
    for a, b in system:
        a, b = _normal(a, b)
        if a not in best or b < best[a]:
            best[a] = b
    return list(best.items())


def nearby_feasible_point_exists(m: CanonicalRangedLP, x: list[float], tolerance: Fraction) -> bool:
    n = m.num_variables
    system: list[Inequality] = []

    def unit(j: int, sign: int) -> tuple[Fraction, ...]:
        return tuple(Fraction(sign if k == j else 0) for k in range(n))

    for j in range(n):
        value = Fraction(x[j])
        step = tolerance * max(Fraction(1), abs(value))
        low, high = value - step, value + step
        lower, upper = m.col_lower[j], m.col_upper[j]
        low = low if lower is None else max(low, lower)
        high = high if upper is None else min(high, upper)
        system += [(unit(j, 1), high), (unit(j, -1), -low)]
    for i, row in enumerate(m.rows):
        a = [Fraction(0)] * n
        for j, v in row:
            a[j] = v
        low, high = m.row_lower[i], m.row_upper[i]
        if high is not None:
            system.append((tuple(a), high))
        if low is not None:
            system.append((tuple(-v for v in a), -low))
    for k in range(n):
        system = _tighten(system)
        positive = [c for c in system if c[0][k] > 0]
        negative = [c for c in system if c[0][k] < 0]
        system = [c for c in system if c[0][k] == 0]
        for pa, pb in positive:
            for na, nb in negative:
                p, q = -na[k], pa[k]
                system.append(
                    (tuple(p * u + q * v for u, v in zip(pa, na, strict=True)), p * pb + q * nb)
                )
    return all(b >= 0 for _, b in system)
