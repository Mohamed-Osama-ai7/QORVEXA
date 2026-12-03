"""Seeded coupled models with points perturbed around the tolerance, for oracle comparisons."""

from __future__ import annotations

import random
from fractions import Fraction

from qorvexa.verification.verifier import CanonicalRangedLP
from tests.test_result_recheck_numerics import model

F = Fraction


def case(rng: random.Random) -> tuple[CanonicalRangedLP, list[float]]:
    n = rng.randint(1, 4)
    inside = [F(rng.randint(0, 3)) for _ in range(n)]
    rows: list[tuple[dict[int, Fraction], Fraction | None, Fraction | None]] = []
    for _ in range(rng.randint(1, 5)):
        support = rng.sample(range(n), rng.randint(1, min(n, 3)))
        gain = rng.choice([1, 1, 2, 10, 1000, 10**6])
        a = {
            j: F(rng.choice([-1, 1]) * rng.choice([1, 1, gain]), rng.choice([1, 3]))
            for j in support
        }
        value = sum((a[j] * inside[j] for j in a), F(0))
        draw = rng.random()
        if draw < 0.35:
            rows.append((a, value, value))
        elif draw < 0.9:
            rows.append((a, None, value + rng.choice([F(0), F(0), F(1)])))
        else:  # a row that may make the neighbourhood, or the model, infeasible
            rows.append((a, None, value - rng.choice([F(1, 10**7), F(1, 10**5), F(1)])))
    x = [
        float(v) + rng.choice([0.0, 0.0, 1.0, -1.0]) * rng.choice([1e-12, 1e-8, 3e-7, 9e-7, 3e-6])
        for v in inside
    ]
    return model([F(0)] * n, rows, upper=[F(10)] * n), [max(v, 0.0) for v in x]
