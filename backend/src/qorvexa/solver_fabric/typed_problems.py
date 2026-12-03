"""Typed problem interfaces for model classes the generic linear IR cannot express.

Routing, network flow and quadratic programs have their own small typed problem classes, their own
engines (`typed_engines.py`) and their own independent verifiers. They never travel through the
frozen `SolverRuntimeResult` contract; they return a `TypedResult` that keeps the solver's status,
the independent verification verdict and any certificate strictly apart.

Verification vocabulary (`TypedVerification`), weakest to strongest:
  NO_SOLUTION         no candidate was returned, so nothing is verified
  REFUTED             a candidate was returned and independently checked: it is NOT feasible
  VERIFIED_FEASIBLE   the candidate satisfies every constraint and its objective was recomputed
  KKT_NUMERICAL       convex QP only: feasible and a numerical KKT certificate holds within a
                      documented tolerance (a numerical, not exact, optimality claim)
  CERTIFIED_OPTIMAL   an exact independent optimality certificate exists (min-cost flow: no
                      negative-cost cycle in the residual graph, integer arithmetic)
A solver-reported "optimal" is recorded separately (`solver_reported_optimal`) and is never promoted
to a certificate.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class ProblemError(ValueError):
    """The typed problem is malformed or outside what the engine can represent exactly."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


class TypedVerification(StrEnum):
    NO_SOLUTION = "NO_SOLUTION"
    REFUTED = "REFUTED"
    VERIFIED_FEASIBLE = "VERIFIED_FEASIBLE"
    KKT_NUMERICAL = "KKT_NUMERICAL"
    CERTIFIED_OPTIMAL = "CERTIFIED_OPTIMAL"


@dataclass(frozen=True)
class TypedResult:
    engine: str
    problem_kind: str
    solver_status: str  # the engine's own status text, never evidence
    solver_reported_optimal: bool | None
    verification: TypedVerification
    objective: float | int | None  # recomputed independently from `solution`
    solution: Any
    runtime_seconds: float
    diagnostics: dict[str, str] = field(default_factory=dict)

    @property
    def independently_certified_optimal(self) -> bool:
        return self.verification is TypedVerification.CERTIFIED_OPTIMAL

    @property
    def has_verified_solution(self) -> bool:
        return self.verification in (
            TypedVerification.VERIFIED_FEASIBLE,
            TypedVerification.KKT_NUMERICAL,
            TypedVerification.CERTIFIED_OPTIMAL,
        )


# ---------------------------------------------------------------------------- min-cost flow
@dataclass(frozen=True)
class FlowArc:
    tail: int
    head: int
    capacity: int
    unit_cost: int


@dataclass(frozen=True)
class MinCostFlowProblem:
    """Integer min-cost flow: node supplies (positive = source), arc capacities and unit costs."""

    num_nodes: int
    supplies: tuple[int, ...]
    arcs: tuple[FlowArc, ...]

    def __post_init__(self) -> None:
        n = self.num_nodes
        if n < 1 or len(self.supplies) != n:
            raise ProblemError("FLOW_SHAPE", "supplies must have num_nodes entries (>= 1 node)")
        ints = [*self.supplies]
        for a in self.arcs:
            ints += [a.tail, a.head, a.capacity, a.unit_cost]
            if not (0 <= a.tail < n and 0 <= a.head < n):
                raise ProblemError("FLOW_NODE_RANGE", f"arc {a.tail}->{a.head} is out of range")
            if a.capacity < 0:
                raise ProblemError("FLOW_NEGATIVE_CAPACITY", "capacities must be >= 0")
        if any(isinstance(v, bool) or not isinstance(v, int) for v in ints):
            raise ProblemError("FLOW_NOT_INTEGER", "all flow data must be integers")
        bound = 2**40
        worst = sum(abs(a.unit_cost) * a.capacity for a in self.arcs)
        if any(abs(v) > bound for v in ints) or worst > 2**62:
            raise ProblemError("FLOW_INT64_RISK", "values exceed the safe integer range")


# --------------------------------------------------------------------------------- routing
@dataclass(frozen=True)
class RoutingProblem:
    """Vehicle routing on an integer distance matrix. ``demands``/``capacity`` make it capacitated.

    Node ``depot`` is the start and end of every route; every other node is visited exactly once.
    ``num_vehicles == 1`` with no capacity is a TSP."""

    distance: tuple[tuple[int, ...], ...]
    num_vehicles: int = 1
    depot: int = 0
    demands: tuple[int, ...] | None = None
    capacity: int | None = None

    def __post_init__(self) -> None:
        n = len(self.distance)
        if n < 2 or any(len(r) != n for r in self.distance):
            raise ProblemError("ROUTE_SHAPE", "distance must be a square matrix with >= 2 nodes")
        if any(
            isinstance(v, bool) or not isinstance(v, int) or v < 0 for r in self.distance for v in r
        ):
            raise ProblemError("ROUTE_DISTANCE", "distances must be non-negative integers")
        if not 0 <= self.depot < n or self.num_vehicles < 1:
            raise ProblemError("ROUTE_DEPOT", "invalid depot or vehicle count")
        if (self.demands is None) != (self.capacity is None):
            raise ProblemError("ROUTE_CAPACITY", "demands and capacity must be given together")
        if self.demands is not None:
            assert self.capacity is not None  # noqa: S101 - checked above
            if len(self.demands) != n or any(
                isinstance(d, bool) or not isinstance(d, int) or d < 0 for d in self.demands
            ):
                raise ProblemError("ROUTE_DEMANDS", "demands must be n non-negative integers")
            if self.capacity < 0 or any(
                d > self.capacity for i, d in enumerate(self.demands) if i != self.depot
            ):
                raise ProblemError("ROUTE_CAPACITY", "a customer demand exceeds the capacity")

    @property
    def customers(self) -> tuple[int, ...]:
        return tuple(i for i in range(len(self.distance)) if i != self.depot)


# --------------------------------------------------------------------- convex quadratic program
@dataclass(frozen=True)
class QuadraticProblem:
    """minimize 1/2 x'Px + q'x  subject to  lower <= A x <= upper  (P symmetric PSD, dense input).

    ``lower``/``upper`` use None for "no bound"; a variable bound is an identity row of A."""

    P: tuple[tuple[float, ...], ...]
    q: tuple[float, ...]
    A: tuple[tuple[float, ...], ...]
    lower: tuple[float | None, ...]
    upper: tuple[float | None, ...]

    def __post_init__(self) -> None:
        n = len(self.q)
        m = len(self.A)
        if n < 1 or len(self.P) != n or any(len(r) != n for r in self.P):
            raise ProblemError("QP_SHAPE", "P must be n x n for n = len(q) >= 1")
        if any(len(r) != n for r in self.A) or len(self.lower) != m or len(self.upper) != m:
            raise ProblemError("QP_SHAPE", "A must be m x n with m lower and upper bounds")
        values = [*self.q, *(v for r in self.P for v in r), *(v for r in self.A for v in r)]
        values += [v for v in (*self.lower, *self.upper) if v is not None]
        if any(not math.isfinite(v) for v in values):
            raise ProblemError("QP_NON_FINITE", "all data must be finite (use None for no bound)")
        for i in range(n):
            for j in range(i + 1, n):
                if abs(self.P[i][j] - self.P[j][i]) > 1e-12 * (1 + abs(self.P[i][j])):
                    raise ProblemError("QP_NOT_SYMMETRIC", "P must be symmetric")
        for lo, hi in zip(self.lower, self.upper, strict=True):
            if lo is not None and hi is not None and lo > hi:
                raise ProblemError("QP_BOUNDS_INVERTED", "a lower bound exceeds its upper bound")

    @property
    def n(self) -> int:
        return len(self.q)

    @property
    def m(self) -> int:
        return len(self.A)
