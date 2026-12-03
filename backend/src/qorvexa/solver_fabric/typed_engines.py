# ruff: noqa: N806
"""Engines and independent verifiers for the typed problem classes (`typed_problems.py`).

* Min-cost flow  -> OR-Tools `SimpleMinCostFlow`. Verified in exact integer arithmetic: bounds
  and flow conservation, recomputed cost, and an exact optimality certificate (a feasible flow is
  optimal iff its residual graph has no negative-cost cycle; Bellman-Ford over integers).
* Routing        -> OR-Tools routing. A heuristic: it returns a feasible tour set, never an
  optimality claim. Verified by re-walking every route (depot start/end, each customer exactly once,
  capacities, vehicle count) and recomputing the distance.
* Convex QP      -> OSQP. Verified numerically: feasibility, recomputed objective and a documented
  KKT check (stationarity and complementarity). Non-convex problems are rejected up front.

Every engine returns a `TypedResult`; solver status and verification are kept separate and the
solver's own "optimal" is never treated as a certificate.
"""

from __future__ import annotations

import math
import time
import warnings
from itertools import pairwise
from typing import Any

import numpy as np

from qorvexa.solver_fabric.typed_problems import (
    FlowArc,
    MinCostFlowProblem,
    ProblemError,
    QuadraticProblem,
    RoutingProblem,
    TypedResult,
    TypedVerification,
)

FLOW_ENGINE = "OR-Tools MinCostFlow"
ROUTING_ENGINE = "OR-Tools Routing"
QP_ENGINE = "OSQP"

# Documented numerical tolerances of the QP verifier (independent of OSQP's own settings)
QP_FEASIBILITY_TOL = 1e-6  # absolute + relative to max(1, |Ax|_inf)
QP_KKT_TOL = 1e-5  # stationarity and complementarity, relative to the data scale
_QP_NO_POINT_STATUSES = ("primal infeasible", "dual infeasible")
QP_CONVEXITY_TOL = 1e-9  # smallest allowed eigenvalue of P is -tol * max(1, |P|_inf)


def _import_routing() -> tuple[Any, Any]:
    """Import OR-Tools' SWIG routing module with its own import-time DeprecationWarnings
    ignored: under ``-W error`` (this project's pytest setting) an exception raised inside the
    extension's initialisation crashes the interpreter instead of failing the import."""
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=DeprecationWarning, message=r".*(Swig|swig).*")
        from ortools.constraint_solver import pywrapcp, routing_enums_pb2
    return pywrapcp, routing_enums_pb2


def _result(
    engine: str,
    kind: str,
    status: str,
    reported: bool | None,
    verification: TypedVerification,
    objective: float | int | None,
    solution: Any,
    started: float,
    diagnostics: dict[str, str] | None = None,
) -> TypedResult:
    return TypedResult(
        engine,
        kind,
        status,
        reported,
        verification,
        objective,
        solution,
        max(0.0, time.perf_counter() - started),
        diagnostics or {},
    )


# =============================================================================== min-cost flow
def verify_flow(p: MinCostFlowProblem, flows: tuple[int, ...]) -> tuple[bool, int, str]:
    """(feasible, recomputed cost, detail) in exact integer arithmetic."""
    if len(flows) != len(p.arcs) or any(not isinstance(f, int) for f in flows):
        return False, 0, "flow vector has the wrong length or non-integer entries"
    balance = [0] * p.num_nodes
    cost = 0
    for a, f in zip(p.arcs, flows, strict=True):
        if f < 0 or f > a.capacity:
            return False, 0, f"arc {a.tail}->{a.head}: flow {f} outside [0, {a.capacity}]"
        balance[a.tail] += f
        balance[a.head] -= f
        cost += f * a.unit_cost
    for v in range(p.num_nodes):
        if balance[v] != p.supplies[v]:
            return False, cost, f"node {v}: net outflow {balance[v]} != supply {p.supplies[v]}"
    return True, cost, "all arcs within capacity and every node balanced"


def has_negative_residual_cycle(p: MinCostFlowProblem, flows: tuple[int, ...]) -> bool:
    """Exact optimality test for a feasible flow: negative-cost cycle in the residual graph?"""
    edges: list[tuple[int, int, int]] = []
    for a, f in zip(p.arcs, flows, strict=True):
        if f < a.capacity:
            edges.append((a.tail, a.head, a.unit_cost))
        if f > 0:
            edges.append((a.head, a.tail, -a.unit_cost))
    dist = [0] * p.num_nodes  # virtual source at distance 0 to every node
    for _ in range(p.num_nodes):
        changed = False
        for u, v, c in edges:
            if dist[u] + c < dist[v]:
                dist[v] = dist[u] + c
                changed = True
        if not changed:
            return False
    return True


def solve_min_cost_flow(p: MinCostFlowProblem) -> TypedResult:
    t0 = time.perf_counter()
    from ortools.graph.python import min_cost_flow

    smcf = min_cost_flow.SimpleMinCostFlow()
    for a in p.arcs:
        smcf.add_arc_with_capacity_and_unit_cost(a.tail, a.head, a.capacity, a.unit_cost)
    for v, s in enumerate(p.supplies):
        smcf.set_node_supply(v, s)
    status = smcf.solve()
    names = {
        smcf.OPTIMAL: "OPTIMAL",
        smcf.FEASIBLE: "FEASIBLE",
        smcf.INFEASIBLE: "INFEASIBLE",
        smcf.UNBALANCED: "UNBALANCED",
        smcf.BAD_RESULT: "BAD_RESULT",
        smcf.BAD_COST_RANGE: "BAD_COST_RANGE",
        smcf.BAD_CAPACITY_RANGE: "BAD_CAPACITY_RANGE",
        smcf.NOT_SOLVED: "NOT_SOLVED",
    }
    name = names.get(status, str(status))
    reported = status == smcf.OPTIMAL
    if status not in (smcf.OPTIMAL, smcf.FEASIBLE):
        return _result(
            FLOW_ENGINE, "MIN_COST_FLOW", name, False, TypedVerification.NO_SOLUTION, None, None, t0
        )
    flows = tuple(int(smcf.flow(i)) for i in range(len(p.arcs)))
    ok, cost, detail = verify_flow(p, flows)
    diag = {"verification_detail": detail, "solver_reported_cost": str(smcf.optimal_cost())}
    if not ok:
        return _result(
            FLOW_ENGINE,
            "MIN_COST_FLOW",
            name,
            reported,
            TypedVerification.REFUTED,
            None,
            flows,
            t0,
            diag,
        )
    if has_negative_residual_cycle(p, flows):
        diag["optimality"] = "a negative-cost residual cycle exists: the flow is not optimal"
        verification = TypedVerification.VERIFIED_FEASIBLE
    else:
        diag["optimality"] = "no negative-cost residual cycle (exact integer certificate)"
        verification = TypedVerification.CERTIFIED_OPTIMAL
    if int(smcf.optimal_cost()) != cost:
        diag["objective_consistency"] = "solver cost differs from the recomputed cost"
        verification = min(verification, TypedVerification.VERIFIED_FEASIBLE, key=_RANK.__getitem__)
    return _result(
        FLOW_ENGINE, "MIN_COST_FLOW", name, reported, verification, cost, flows, t0, diag
    )


_RANK = {v: i for i, v in enumerate(TypedVerification)}


# ==================================================================================== routing
def verify_routes(p: RoutingProblem, routes: list[list[int]]) -> tuple[bool, int, str]:
    """(feasible, recomputed total distance, detail). Routes are full walks depot ... depot."""
    n = len(p.distance)
    if len(routes) > p.num_vehicles:
        return False, 0, f"{len(routes)} routes exceed {p.num_vehicles} vehicle(s)"
    seen: list[int] = []
    total = 0
    for k, r in enumerate(routes):
        if len(r) < 2 or r[0] != p.depot or r[-1] != p.depot:
            return False, 0, f"route {k} does not start and end at the depot"
        if any(not (isinstance(v, int) and 0 <= v < n) for v in r):
            return False, 0, f"route {k} has an invalid node"
        inner = r[1:-1]
        if p.depot in inner:
            return False, 0, f"route {k} passes through the depot"
        seen += inner
        total += sum(p.distance[a][b] for a, b in pairwise(r))
        if p.demands is not None and p.capacity is not None:
            load = sum(p.demands[v] for v in inner)
            if load > p.capacity:
                return False, 0, f"route {k} load {load} exceeds capacity {p.capacity}"
    if sorted(seen) != sorted(p.customers):
        return False, 0, "customers are not each visited exactly once"
    return True, total, "every customer visited once, depot start/end, capacities respected"


def solve_routing(p: RoutingProblem, improve_seconds: float = 0.0, seed: int = 0) -> TypedResult:
    """First-solution heuristic plus local search. ``improve_seconds == 0`` stops at a local
    optimum (greedy descent, deterministic); a positive value runs guided local search for that
    long. Never claims optimality."""
    del seed  # OR-Tools routing search is deterministic for a fixed model and limits
    t0 = time.perf_counter()
    pywrapcp, routing_enums_pb2 = _import_routing()

    n = len(p.distance)
    manager = pywrapcp.RoutingIndexManager(n, p.num_vehicles, p.depot)
    routing = pywrapcp.RoutingModel(manager)

    def dist(i: int, j: int) -> int:
        return int(p.distance[manager.IndexToNode(i)][manager.IndexToNode(j)])

    cb = routing.RegisterTransitCallback(dist)
    routing.SetArcCostEvaluatorOfAllVehicles(cb)
    if p.demands is not None and p.capacity is not None:
        demands = p.demands

        def demand(i: int) -> int:
            return int(demands[manager.IndexToNode(i)])

        dcb = routing.RegisterUnaryTransitCallback(demand)
        routing.AddDimensionWithVehicleCapacity(dcb, 0, [p.capacity] * p.num_vehicles, True, "Load")
    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    if improve_seconds > 0:
        params.local_search_metaheuristic = (
            routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
        )
        params.time_limit.FromMilliseconds(int(improve_seconds * 1000))
    else:
        params.local_search_metaheuristic = (
            routing_enums_pb2.LocalSearchMetaheuristic.GREEDY_DESCENT
        )
        params.time_limit.FromSeconds(30)  # a safety bound; greedy descent ends far earlier
    solution = routing.SolveWithParameters(params)
    status = {
        0: "NOT_SOLVED",
        1: "SUCCESS",
        2: "PARTIAL_SUCCESS_LOCAL_OPTIMUM_NOT_REACHED",
        3: "FAIL",
        4: "FAIL_TIMEOUT",
        5: "INVALID",
        6: "INFEASIBLE",
        7: "OPTIMAL",
    }.get(routing.status(), str(routing.status()))
    if solution is None:
        return _result(
            ROUTING_ENGINE, "ROUTING", status, None, TypedVerification.NO_SOLUTION, None, None, t0
        )
    routes: list[list[int]] = []
    for v in range(p.num_vehicles):
        idx = routing.Start(v)
        walk = [manager.IndexToNode(idx)]
        while not routing.IsEnd(idx):
            idx = solution.Value(routing.NextVar(idx))
            walk.append(manager.IndexToNode(idx))
        if len(walk) > 2:  # unused vehicles are dropped
            routes.append(walk)
    ok, total, detail = verify_routes(p, routes)
    diag = {"verification_detail": detail, "solver_reported_cost": str(solution.ObjectiveValue())}
    if not ok:
        return _result(
            ROUTING_ENGINE,
            "ROUTING",
            status,
            None,
            TypedVerification.REFUTED,
            None,
            routes,
            t0,
            diag,
        )
    if int(solution.ObjectiveValue()) != total:
        diag["objective_consistency"] = "solver cost differs from the recomputed distance"
    return _result(
        ROUTING_ENGINE,
        "ROUTING",
        status,
        None,
        TypedVerification.VERIFIED_FEASIBLE,
        total,
        routes,
        t0,
        diag,
    )


# ======================================================================================== QP
def check_convex(p: QuadraticProblem) -> None:
    P = np.array(p.P, dtype=float)
    scale = max(1.0, float(np.max(np.abs(P))))
    if float(np.min(np.linalg.eigvalsh((P + P.T) / 2))) < -QP_CONVEXITY_TOL * scale:
        raise ProblemError("QP_NOT_CONVEX", "P is not positive semidefinite")


def verify_qp(
    p: QuadraticProblem, x: np.ndarray, y: np.ndarray | None
) -> tuple[bool, float, bool, dict[str, str]]:
    """(feasible, recomputed objective, KKT holds, diagnostics) with the documented tolerances."""
    P, q, A = np.array(p.P), np.array(p.q), np.array(p.A).reshape(p.m, p.n)
    lo = np.array([-math.inf if v is None else v for v in p.lower])
    hi = np.array([math.inf if v is None else v for v in p.upper])
    ax = A @ x if p.m else np.zeros(0)
    scale = max(1.0, float(np.max(np.abs(ax))) if p.m else 1.0)
    viol = float(max(np.max(lo - ax, initial=0.0), np.max(ax - hi, initial=0.0))) if p.m else 0.0
    feasible = viol <= QP_FEASIBILITY_TOL * scale
    objective = float(0.5 * x @ P @ x + q @ x)
    diag = {"max_constraint_violation": repr(viol), "recomputed_objective": repr(objective)}
    kkt = False
    if feasible and y is not None and len(y) == p.m:
        px, aty = P @ x, (A.T @ y if p.m else np.zeros(p.n))
        data_scale = max(
            1.0, float(np.max(np.abs(px))), float(np.max(np.abs(q))), float(np.max(np.abs(aty)))
        )
        stationarity = float(np.max(np.abs(px + q + aty)))
        tol = QP_KKT_TOL * data_scale
        comp = 0.0
        for i in range(p.m):
            if y[i] > tol:  # upper bound must be active
                comp = max(comp, math.inf if math.isinf(hi[i]) else abs(ax[i] - hi[i]))
            elif y[i] < -tol:  # lower bound must be active
                comp = max(comp, math.inf if math.isinf(lo[i]) else abs(ax[i] - lo[i]))
        diag["kkt_stationarity"] = repr(stationarity)
        diag["kkt_complementarity"] = repr(comp)
        kkt = stationarity <= tol and comp <= QP_KKT_TOL * scale
    return feasible, objective, kkt, diag


def solve_qp(p: QuadraticProblem, time_limit_seconds: float = 10.0) -> TypedResult:
    t0 = time.perf_counter()
    check_convex(p)  # raises ProblemError: a non-convex problem is rejected, never "solved"
    import osqp
    import scipy.sparse as sp

    P = sp.csc_matrix(np.triu(np.array(p.P)))
    A = sp.csc_matrix(np.array(p.A).reshape(p.m, p.n))
    inf = 1e30
    lo = np.array([-inf if v is None else v for v in p.lower])
    hi = np.array([inf if v is None else v for v in p.upper])
    prob = osqp.OSQP()
    prob.setup(
        P, np.array(p.q), A, lo, hi,
        verbose=False, eps_abs=1e-9, eps_rel=1e-9, max_iter=200000,
        time_limit=float(time_limit_seconds), polishing=True,
    )  # fmt: skip
    res = prob.solve(raise_error=False)  # report failures through the status, never raise
    status = str(res.info.status)
    reported = status == "solved"
    if status.startswith(_QP_NO_POINT_STATUSES):
        # OSQP returns an arbitrary iterate with these statuses. Such a point may even pass the
        # feasibility check (an unbounded problem has feasible points), but it is not a solution:
        # report no solution and keep the engine's claim as an uncertified diagnostic.
        claim = "UNBOUNDED" if status.startswith("dual infeasible") else "INFEASIBLE"
        return _result(
            QP_ENGINE,
            "QP",
            status,
            False,
            TypedVerification.NO_SOLUTION,
            None,
            None,
            t0,
            {"solver_claim": claim, "claim_certificate": "none (engine status only)"},
        )
    x = getattr(res, "x", None)
    if x is None or not np.all(np.isfinite(x)):
        return _result(
            QP_ENGINE, "QP", status, False, TypedVerification.NO_SOLUTION, None, None, t0
        )
    y = getattr(res, "y", None)
    feasible, objective, kkt, diag = verify_qp(
        p, np.array(x, dtype=float), None if y is None else np.array(y, dtype=float)
    )
    diag["solver_reported_objective"] = repr(float(res.info.obj_val))
    if not feasible:
        verification = TypedVerification.REFUTED
    elif kkt:
        verification = TypedVerification.KKT_NUMERICAL
    else:
        verification = TypedVerification.VERIFIED_FEASIBLE
    return _result(
        QP_ENGINE,
        "QP",
        status,
        reported,
        verification,
        objective if feasible else None,
        tuple(float(v) for v in x),
        t0,
        diag,
    )


__all__ = [
    "FLOW_ENGINE",
    "QP_ENGINE",
    "ROUTING_ENGINE",
    "FlowArc",
    "check_convex",
    "has_negative_residual_cycle",
    "solve_min_cost_flow",
    "solve_qp",
    "solve_routing",
    "verify_flow",
    "verify_qp",
    "verify_routes",
]
