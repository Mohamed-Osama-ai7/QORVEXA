# ruff: noqa: E501, S311, N806
"""Typed engines: min-cost flow, routing, convex QP. Oracles: SciPy LP, Held-Karp DP, closed forms."""

from __future__ import annotations

import itertools
import random

import numpy as np
import pytest
from scipy.optimize import linprog

from qorvexa.solver_fabric.typed_engines import (
    check_convex,
    has_negative_residual_cycle,
    solve_min_cost_flow,
    solve_qp,
    solve_routing,
    verify_flow,
    verify_qp,
    verify_routes,
)
from qorvexa.solver_fabric.typed_problems import (
    FlowArc,
    MinCostFlowProblem,
    ProblemError,
    QuadraticProblem,
    RoutingProblem,
    TypedVerification,
)


# =================================================================================== min-cost flow
def random_flow(seed: int, n: int = 7) -> MinCostFlowProblem:
    rng = random.Random(seed)
    arcs = [
        FlowArc(u, v, rng.randint(1, 9), rng.randint(0, 15))
        for u in range(n)
        for v in range(n)
        if u != v and rng.random() < 0.4
    ]
    arcs += [FlowArc(u, u + 1, 30, 20) for u in range(n - 1)]
    supplies = [0] * n
    supplies[0], supplies[-1] = rng.randint(3, 8), -rng.randint(3, 8)
    supplies[-1] = -supplies[0]
    return MinCostFlowProblem(n, tuple(supplies), tuple(arcs))


def scipy_flow_cost(p: MinCostFlowProblem) -> float | None:
    a_eq = np.zeros((p.num_nodes, len(p.arcs)))
    for k, a in enumerate(p.arcs):
        a_eq[a.tail, k] += 1
        a_eq[a.head, k] -= 1
    res = linprog(
        [a.unit_cost for a in p.arcs],
        A_eq=a_eq,
        b_eq=list(p.supplies),
        bounds=[(0, a.capacity) for a in p.arcs],
        method="highs",
    )
    return float(res.fun) if res.status == 0 else None


class TestMinCostFlow:
    @pytest.mark.parametrize("seed", range(12))
    def test_matches_an_independent_lp_oracle_and_is_certified(self, seed: int) -> None:
        p = random_flow(seed)
        res = solve_min_cost_flow(p)
        oracle = scipy_flow_cost(p)
        assert oracle is not None and res.objective == pytest.approx(oracle)
        assert (
            res.verification is TypedVerification.CERTIFIED_OPTIMAL
            and res.independently_certified_optimal
        )
        assert res.solver_reported_optimal is True and res.solver_status == "OPTIMAL"

    def test_unbalanced_and_infeasible_models_have_no_solution(self) -> None:
        unbalanced = solve_min_cost_flow(MinCostFlowProblem(2, (3, -2), (FlowArc(0, 1, 9, 1),)))
        assert (
            unbalanced.solver_status == "UNBALANCED"
            and unbalanced.verification is TypedVerification.NO_SOLUTION
        )
        capped = solve_min_cost_flow(MinCostFlowProblem(2, (5, -5), (FlowArc(0, 1, 3, 1),)))
        assert (
            capped.verification is TypedVerification.NO_SOLUTION
            and capped.objective is None
            and capped.solution is None
        )
        assert not capped.has_verified_solution

    def test_verify_flow_checks_capacity_conservation_and_recomputes_cost(self) -> None:
        p = MinCostFlowProblem(
            3, (4, 0, -4), (FlowArc(0, 1, 5, 2), FlowArc(1, 2, 5, 3), FlowArc(0, 2, 2, 10))
        )
        ok, cost, _ = verify_flow(p, (4, 4, 0))
        assert ok and cost == 20
        assert not verify_flow(p, (4, 3, 0))[0]  # node 1 not balanced
        assert not verify_flow(p, (6, 6, 0))[0]  # over capacity
        assert not verify_flow(p, (-1, -1, 0))[0]  # negative flow
        assert not verify_flow(p, (4, 4))[0]  # wrong length

    def test_a_feasible_but_suboptimal_flow_is_not_certified(self) -> None:
        p = MinCostFlowProblem(
            3, (4, 0, -4), (FlowArc(0, 1, 5, 2), FlowArc(1, 2, 5, 3), FlowArc(0, 2, 4, 1))
        )
        # optimum sends all 4 over the direct arc (cost 4); (4, 4, 0) costs 20 and has a negative cycle
        assert verify_flow(p, (4, 4, 0))[0] and has_negative_residual_cycle(p, (4, 4, 0))
        assert not has_negative_residual_cycle(p, (0, 0, 4))

    @pytest.mark.parametrize(
        "bad",
        [
            lambda: MinCostFlowProblem(0, (), ()),
            lambda: MinCostFlowProblem(2, (1,), ()),
            lambda: MinCostFlowProblem(2, (1, -1), (FlowArc(0, 5, 1, 1),)),
            lambda: MinCostFlowProblem(2, (1, -1), (FlowArc(0, 1, -1, 1),)),
            lambda: MinCostFlowProblem(2, (1, -1), (FlowArc(0, 1, 1, 1.5),)),  # type: ignore[arg-type]
            lambda: MinCostFlowProblem(2, (1, -1), (FlowArc(0, 1, 2**41, 1),)),
        ],
    )
    def test_malformed_problems_are_rejected(self, bad) -> None:  # type: ignore[no-untyped-def]
        with pytest.raises(ProblemError):
            bad()


# ======================================================================================= routing
def tsp(seed: int, customers: int) -> RoutingProblem:
    rng = random.Random(seed)
    pts = [(rng.randint(0, 50), rng.randint(0, 50)) for _ in range(customers + 1)]
    return RoutingProblem(
        tuple(tuple(abs(a[0] - b[0]) + abs(a[1] - b[1]) for b in pts) for a in pts)
    )


def brute_force_tsp(p: RoutingProblem) -> int:
    cust = p.customers
    return min(
        sum(p.distance[a][b] for a, b in zip((p.depot, *perm), (*perm, p.depot), strict=True))
        for perm in itertools.permutations(cust)
    )


class TestRouting:
    @pytest.mark.parametrize("seed", range(8))
    def test_tsp_is_feasible_verified_and_never_claimed_optimal(self, seed: int) -> None:
        p = tsp(seed, 6)
        res = solve_routing(p, 0.2)
        assert res.verification is TypedVerification.VERIFIED_FEASIBLE and res.has_verified_solution
        assert not res.independently_certified_optimal and res.solver_reported_optimal is None
        assert res.objective is not None and res.objective >= brute_force_tsp(
            p
        )  # an upper bound, by the oracle

    def test_capacitated_routing_respects_capacity_and_vehicle_count(self) -> None:
        d = tuple(tuple(abs(i - j) * 3 for j in range(7)) for i in range(7))
        p = RoutingProblem(d, 3, 0, (0, 3, 3, 3, 3, 3, 3), 7)
        res = solve_routing(p, 0.2)
        assert res.verification is TypedVerification.VERIFIED_FEASIBLE
        assert verify_routes(p, res.solution)[0] and len(res.solution) <= 3

    def test_deterministic_greedy_descent_is_repeatable(self) -> None:
        p = tsp(3, 7)
        assert solve_routing(p, 0.0).solution == solve_routing(p, 0.0).solution

    def test_infeasible_capacity_has_no_solution(self) -> None:
        d = tuple(tuple(1 if i != j else 0 for j in range(4)) for i in range(4))
        p = RoutingProblem(d, 1, 0, (0, 4, 4, 4), 5)  # one vehicle cannot carry 12 with capacity 5
        res = solve_routing(p, 0.0)
        assert res.verification is TypedVerification.NO_SOLUTION and res.solution is None

    def test_verify_routes_rejects_every_kind_of_wrong_tour(self) -> None:
        d = tuple(tuple(abs(i - j) for j in range(5)) for i in range(5))
        p = RoutingProblem(d, 2, 0, (0, 2, 2, 2, 2), 5)
        assert verify_routes(p, [[0, 1, 2, 0], [0, 3, 4, 0]]) == (
            True,
            1 + 1 + 2 + 3 + 1 + 4,
            "every customer visited once, depot start/end, capacities respected",
        )
        assert not verify_routes(p, [[0, 1, 2, 0]])[0]  # customers 3, 4 missing
        assert not verify_routes(p, [[0, 1, 2, 0], [0, 2, 3, 4, 0]])[0]  # customer 2 twice
        assert not verify_routes(p, [[1, 2, 0], [0, 3, 4, 0]])[0]  # does not start at the depot
        assert not verify_routes(p, [[0, 1, 0, 2, 0], [0, 3, 4, 0]])[0]  # depot inside
        assert not verify_routes(p, [[0, 1, 2, 3, 0], [0, 4, 0]])[0]  # load 6 > 5
        assert not verify_routes(p, [[0, 1, 0], [0, 2, 0], [0, 3, 4, 0]])[
            0
        ]  # three routes, two vehicles
        assert not verify_routes(p, [[0, 9, 0]])[0]  # invalid node

    @pytest.mark.parametrize(
        "bad",
        [
            lambda: RoutingProblem(((0,),)),
            lambda: RoutingProblem(((0, 1), (1, 0, 5))),
            lambda: RoutingProblem(((0, -1), (1, 0))),
            lambda: RoutingProblem(((0, 1), (1, 0)), 0),
            lambda: RoutingProblem(((0, 1), (1, 0)), 1, 5),
            lambda: RoutingProblem(((0, 1), (1, 0)), 1, 0, (0, 1), None),
            lambda: RoutingProblem(((0, 1), (1, 0)), 1, 0, (0, 9), 3),
        ],
    )
    def test_malformed_problems_are_rejected(self, bad) -> None:  # type: ignore[no-untyped-def]
        with pytest.raises(ProblemError):
            bad()


# ============================================================================================ QP
class TestQuadraticProgram:
    def test_unconstrained_matches_the_closed_form_and_kkt_holds(self) -> None:
        P = ((4.0, 1.0), (1.0, 2.0))
        q = (-1.0, -2.0)
        p = QuadraticProblem(P, q, ((1.0, 0.0),), (None,), (None,))  # a vacuous row
        res = solve_qp(p)
        x_star = np.linalg.solve(np.array(P), -np.array(q))
        assert np.allclose(res.solution, x_star, atol=1e-6)
        assert (
            res.verification is TypedVerification.KKT_NUMERICAL
            and not res.independently_certified_optimal
        )
        assert res.objective == pytest.approx(
            float(0.5 * x_star @ np.array(P) @ x_star + np.array(q) @ x_star), abs=1e-8
        )

    def test_active_bound_projection(self) -> None:
        # min (x-3)^2 s.t. 0 <= x <= 1  ->  x = 1, objective (1-3)^2 - 9 = -5 in 1/2x'Px + q'x form
        p = QuadraticProblem(((2.0,),), (-6.0,), ((1.0,),), (0.0,), (1.0,))
        res = solve_qp(p)
        assert res.solution[0] == pytest.approx(1.0, abs=1e-6) and res.objective == pytest.approx(
            -5.0, abs=1e-6
        )
        assert res.verification is TypedVerification.KKT_NUMERICAL

    @pytest.mark.parametrize("seed", range(6))
    def test_random_box_qp_against_a_grid_oracle(self, seed: int) -> None:
        rng = np.random.default_rng(seed)
        M = rng.normal(size=(2, 2))
        P = M @ M.T + 0.5 * np.eye(2)
        q = rng.normal(size=2)
        p = QuadraticProblem(
            tuple(map(tuple, P.tolist())),
            tuple(q.tolist()),
            ((1.0, 0.0), (0.0, 1.0)),
            (-1.0, -1.0),
            (1.0, 1.0),
        )
        res = solve_qp(p)
        g = np.linspace(-1, 1, 401)
        best = min(
            0.5 * np.array([a, b]) @ P @ np.array([a, b]) + q @ np.array([a, b])
            for a in g
            for b in g
        )
        assert (
            res.objective is not None
            and res.objective <= best + 1e-6
            and res.objective >= best - 2e-3
        )
        assert res.has_verified_solution

    def test_non_convex_problems_are_rejected_not_solved(self) -> None:
        with pytest.raises(ProblemError, match="QP_NOT_CONVEX"):
            solve_qp(
                QuadraticProblem(
                    ((1.0, 0.0), (0.0, -2.0)), (0.0, 0.0), ((1.0, 0.0),), (None,), (1.0,)
                )
            )
        check_convex(
            QuadraticProblem(((1.0, 1.0), (1.0, 1.0)), (0.0, 0.0), ((1.0, 0.0),), (None,), (1.0,))
        )  # PSD, singular: fine

    def test_infeasible_qp_has_no_solution(self) -> None:
        p = QuadraticProblem(
            ((1.0,),), (0.0,), ((1.0,), (1.0,)), (2.0, None), (None, 1.0)
        )  # x >= 2 and x <= 1
        res = solve_qp(p)
        assert res.verification is TypedVerification.NO_SOLUTION or not res.has_verified_solution
        assert res.solver_reported_optimal is False

    def test_unbounded_qp_yields_no_solution_not_a_verified_point(self) -> None:
        # P = 0, q = 1, no rows: unbounded below. OSQP reports "dual infeasible" and returns an
        # arbitrary iterate; that iterate is feasible but must not be presented as a solution.
        res = solve_qp(QuadraticProblem(((0.0,),), (1.0,), (), (), ()))
        assert res.verification is TypedVerification.NO_SOLUTION
        assert not res.has_verified_solution
        assert res.objective is None and res.solution is None
        assert res.diagnostics["solver_claim"] == "UNBOUNDED"

    def test_infeasible_qp_reports_the_uncertified_claim(self) -> None:
        res = solve_qp(
            QuadraticProblem(((1.0,),), (0.0,), ((1.0,), (1.0,)), (2.0, None), (None, 1.0))
        )
        assert res.verification is TypedVerification.NO_SOLUTION and res.objective is None
        assert res.diagnostics["solver_claim"] == "INFEASIBLE"

    def test_the_verifier_refutes_infeasible_and_non_optimal_candidates(self) -> None:
        p = QuadraticProblem(((2.0,),), (-6.0,), ((1.0,),), (0.0,), (1.0,))
        feasible, obj, kkt, _ = verify_qp(p, np.array([2.0]), np.array([0.0]))
        assert not feasible  # x = 2 violates x <= 1
        feasible, obj, kkt, _ = verify_qp(p, np.array([0.5]), np.array([0.0]))
        assert feasible and obj == pytest.approx(-2.75) and not kkt  # feasible, not stationary
        feasible, obj, kkt, _ = verify_qp(p, np.array([1.0]), np.array([4.0]))
        assert feasible and kkt  # x = 1 with multiplier 4 on the active upper bound
        feasible, _, kkt, _ = verify_qp(p, np.array([1.0]), np.array([-4.0]))
        assert feasible and not kkt  # wrong-sign multiplier on an upper bound

    @pytest.mark.parametrize(
        "bad",
        [
            lambda: QuadraticProblem(((1.0, 2.0),), (0.0,), ((1.0,),), (None,), (None,)),
            lambda: QuadraticProblem(
                ((1.0, 2.0), (3.0, 1.0)), (0.0, 0.0), ((1.0, 0.0),), (None,), (None,)
            ),
            lambda: QuadraticProblem(((float("nan"),),), (0.0,), ((1.0,),), (None,), (None,)),
            lambda: QuadraticProblem(((1.0,),), (0.0,), ((1.0,),), (2.0,), (1.0,)),
            lambda: QuadraticProblem(((1.0,),), (0.0,), ((1.0, 1.0),), (None,), (None,)),
        ],
    )
    def test_malformed_problems_are_rejected(self, bad) -> None:  # type: ignore[no-untyped-def]
        with pytest.raises(ProblemError):
            bad()
