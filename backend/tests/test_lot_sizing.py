"""Phase 3 lot sizing: validation, formulation, method selection, independent verification, oracles.

Oracles (independent of the formulation module and of the Solver Fabric):
* Wagner-Whitin dynamic programming for uncapacitated single-item lot sizing (exact, Fractions);
* exhaustive enumeration of every setup pattern + an LP per pattern built directly from the domain
  data with SciPy ``linprog`` (a separate model builder; SciPy's bundled HiGHS is a different build
  and code path from the fabric's, so this oracle is independent of our IR but not of HiGHS itself).
All data is SYNTHETIC.
"""

from __future__ import annotations

import itertools
from decimal import Decimal
from fractions import Fraction
from typing import Any

import numpy as np
import pytest
from scipy.optimize import linprog

from qorvexa.industrial.lot_sizing import (
    LotSizingError,
    Method,
    PlanStatus,
    ProductionPlan,
    Provenance,
    build_problem,
    select_method,
    verify_plan,
)
from qorvexa.industrial.lot_sizing.formulation import VarKind, big_m, formulate, needs_setup, render
from qorvexa.industrial.lot_sizing.model import LotSizingProblem
from qorvexa.industrial.lot_sizing.solve import solve_lot_sizing as _solve
from qorvexa.industrial.lot_sizing.stochastic import (
    analyze_value_of_stochastic_solution as _analyze,
)
from qorvexa.industrial.lot_sizing.synthetic import generate
from qorvexa.solver_fabric.planning import planning_orchestrator

REL = 1e-6


def solve_lot_sizing(problem, *, method=None, solver=None):  # type: ignore[no-untyped-def]
    # the composition root's job: the domain receives its solver through the port
    return _solve(problem, method=method, solver=solver or planning_orchestrator())


def analyze_value_of_stochastic_solution(problem):  # type: ignore[no-untyped-def]
    return _analyze(problem, solver=planning_orchestrator())


def close(a: float, b: float, rel: float = REL) -> bool:
    return abs(a - b) <= rel * max(1.0, abs(a), abs(b))


def single_item(demand: list[int], setup: int, hold: str, unit: int = 3) -> LotSizingProblem:
    return build_problem(
        problem_id="WW",
        periods=len(demand),
        products=[{"id": "A", "holding_cost": hold, "backlog_cost": 1000}],
        machines=[{"id": "M", "capacity": [10**6] * len(demand)}],
        routes=[
            {
                "product": "A",
                "machine": "M",
                "process_time": 1,
                "setup_cost": setup,
                "unit_cost": unit,
            }
        ],
        demand={"A": demand},
        energy_price=[0] * len(demand),
        provenance=Provenance.SYNTHETIC,
    )


def wagner_whitin(demand: list[int], setup: Fraction, hold: Fraction, unit: Fraction) -> Fraction:
    horizon = len(demand)
    f = [Fraction(0)] + [Fraction(10**18)] * horizon
    for t in range(1, horizon + 1):
        if demand[t - 1] == 0:
            f[t] = min(f[t], f[t - 1])
        for j in range(1, t + 1):  # produce in j for periods j..t
            hold_cost = sum((hold * (k - j) * demand[k - 1] for k in range(j, t + 1)), Fraction(0))
            f[t] = min(f[t], f[j - 1] + setup + hold_cost)
    return f[horizon] + unit * sum(demand)


def brute_force(problem: LotSizingProblem) -> float | None:
    """min (expected) cost over all setup patterns. Each pattern's LP is built here from the domain
    data
    (not from the IR): production is shared; inventory/backlog exist per scenario (one scenario with
    probability 1 when the problem is deterministic)."""
    horizon = problem.periods
    routes = problem.routes_sorted()
    prods = sorted(problem.products, key=lambda p: p.id)
    scen = [(s.probability, s.demand) for s in problem.scenarios] or [(Fraction(1), problem.demand)]
    setup_routes = [r for r in routes if needs_setup(r)]
    nx = len(routes) * horizon
    ni = len(prods) * horizon
    n = nx + 2 * ni * len(scen)

    def xi(ri: int, t: int) -> int:
        return ri * horizon + (t - 1)

    def ii(si: int, pi: int, t: int) -> int:
        return nx + 2 * ni * si + pi * horizon + (t - 1)

    def bi(si: int, pi: int, t: int) -> int:
        return nx + 2 * ni * si + ni + pi * horizon + (t - 1)

    best: float | None = None
    for pattern in itertools.product((0, 1), repeat=len(setup_routes) * horizon):
        on = {
            (r.product, r.machine, t): pattern[k * horizon + t - 1]
            for k, r in enumerate(setup_routes)
            for t in range(1, horizon + 1)
        }
        c = np.zeros(n)
        lo_hi: list[tuple[float, float | None]] = [(0.0, None)] * n
        fixed = 0.0
        for ri, r in enumerate(routes):
            for t in range(1, horizon + 1):
                c[xi(ri, t)] = float(problem.unit_variable_cost(r, t))
                if needs_setup(r):
                    fixed += float(r.setup_cost) * on[(r.product, r.machine, t)]
                    if not on[(r.product, r.machine, t)]:
                        lo_hi[xi(ri, t)] = (0.0, 0.0)
        a_eq, b_eq = [], []
        for si, (prob, dem) in enumerate(scen):
            for pi, p in enumerate(prods):
                for t in range(1, horizon + 1):
                    c[ii(si, pi, t)] = float(prob * p.holding_cost)
                    c[bi(si, pi, t)] = float(prob * p.backlog_cost)
                    if t == horizon and not problem.end_backlog_allowed:
                        lo_hi[bi(si, pi, t)] = (0.0, 0.0)
                    row = np.zeros(n)
                    for ri, r in enumerate(routes):
                        if r.product == p.id:
                            row[xi(ri, t)] = 1
                    row[ii(si, pi, t)] = -1
                    row[bi(si, pi, t)] = 1
                    rhs = float(dem[p.id][t - 1])
                    if t == 1:
                        rhs -= float(p.initial_inventory)
                    else:
                        row[ii(si, pi, t - 1)] = 1
                        row[bi(si, pi, t - 1)] = -1
                    a_eq.append(row)
                    b_eq.append(rhs)
        a_ub, b_ub = [], []
        for mch in problem.machines:
            for t in range(1, horizon + 1):
                row = np.zeros(n)
                used = 0.0
                for ri, r in enumerate(routes):
                    if r.machine == mch.id:
                        row[xi(ri, t)] = float(r.process_time)
                        if needs_setup(r) and on[(r.product, r.machine, t)]:
                            used += float(r.setup_time)
                a_ub.append(row)
                b_ub.append(float(problem.effective_capacity(mch.id, t)) - used)
        if problem.labor_capacity is not None:
            for t in range(1, horizon + 1):
                row = np.zeros(n)
                for ri, r in enumerate(routes):
                    row[xi(ri, t)] = float(r.labor_per_unit)
                a_ub.append(row)
                b_ub.append(float(problem.labor_capacity[t - 1]))
        if problem.storage_capacity is not None:
            for t in range(1, horizon + 1):
                row = np.zeros(n)
                for pi, p in enumerate(prods):
                    row[ii(0, pi, t)] = float(p.storage_per_unit)
                a_ub.append(row)
                b_ub.append(float(problem.storage_capacity[t - 1]))
        res = linprog(
            c,
            A_ub=np.array(a_ub),
            b_ub=b_ub,
            A_eq=np.array(a_eq),
            b_eq=b_eq,
            bounds=lo_hi,
            method="highs",
        )
        if res.status == 0:
            val = float(res.fun) + fixed
            best = val if best is None or val < best else best
    return best


def capacitated(seed: int, **kw: Any) -> LotSizingProblem:
    return generate(seed, kw.pop("products", 2), kw.pop("machines", 1), kw.pop("periods", 3), **kw)


# ============================================================================ validation
class TestValidation:
    def test_floats_are_refused(self) -> None:
        with pytest.raises(LotSizingError, match="NOT_EXACT"):
            single_item([1, 2], 10, 0.5)  # type: ignore[arg-type]

    def test_all_issues_are_reported_together(self) -> None:
        with pytest.raises(LotSizingError) as e:
            build_problem(
                problem_id="bad id!",
                periods=2,
                products=[{"id": "A", "holding_cost": -1, "backlog_cost": 1}],
                machines=[{"id": "M", "capacity": [5]}],
                routes=[{"product": "A", "machine": "X", "process_time": 0}],
                demand={"A": [1, 2]},
                energy_price=[0, 0],
                provenance=Provenance.SYNTHETIC,
            )
        codes = {c for c, _ in e.value.issues}
        # product A has a route (to an unknown machine), so it is a BAD_REFERENCE, not NO_ROUTE
        assert {"BAD_ID", "NEGATIVE", "BAD_LENGTH", "BAD_REFERENCE", "BAD_ROUTE"} <= codes
        assert "NO_ROUTE" not in codes

    def test_scenarios_must_be_a_probability_distribution_with_complete_recourse(self) -> None:
        base: dict[str, Any] = dict(
            problem_id="S",
            periods=1,
            products=[{"id": "A", "holding_cost": 1, "backlog_cost": 5}],
            machines=[{"id": "M", "capacity": [9]}],
            routes=[{"product": "A", "machine": "M", "process_time": 1}],
            demand={"A": [3]},
            energy_price=[0],
            provenance=Provenance.SYNTHETIC,
        )
        sc = [
            {"id": "L", "probability": "0.5", "demand": {"A": [1]}},
            {"id": "H", "probability": "0.4", "demand": {"A": [5]}},
        ]
        with pytest.raises(LotSizingError) as e:
            build_problem(**base, scenarios=sc)
        codes = {c for c, _ in e.value.issues}
        assert {"BAD_PROBABILITY", "RECOURSE"} <= codes
        sc[1]["probability"] = "0.5"
        with pytest.raises(LotSizingError, match="UNSUPPORTED_FEATURE"):
            build_problem(**base, scenarios=sc, end_backlog_allowed=True, storage_capacity=[10])
        assert build_problem(**base, scenarios=sc, end_backlog_allowed=True).scenarios

    def test_maintenance_reduces_effective_capacity(self) -> None:
        p = capacitated(1, maintenance=True)
        w = p.maintenance[0]
        cap = next(m for m in p.machines if m.id == w.machine).capacity[w.period - 1]
        assert p.effective_capacity(w.machine, w.period) == cap * w.available_fraction


# ============================================================================ formulation
class TestFormulation:
    def test_ingress_accepts_and_output_is_deterministic(self) -> None:
        p = capacitated(3, products=3, machines=2, periods=4, labor=True, storage=True)
        f1, f2 = formulate(p), formulate(p)
        assert f1.spec_json == f2.spec_json and f1.spec_sha256 == f2.spec_sha256
        spec = f1.to_spec()
        assert spec.problem_type == "mixed_integer_linear_programming" and f1.has_binaries
        kinds = {k.kind for k in f1.variables.values()}
        assert kinds == {VarKind.PRODUCTION, VarKind.SETUP, VarKind.INVENTORY, VarKind.BACKLOG}

    def test_without_setups_the_model_is_an_lp(self) -> None:
        f = formulate(capacitated(4, setups=False))
        assert not f.has_binaries and f.to_spec().problem_type == "linear_programming"

    def test_big_m_is_a_rounded_up_valid_bound(self) -> None:
        p = capacitated(5, products=2, machines=2, periods=3)
        for r in p.routes:
            for t in range(1, p.periods + 1):
                m = big_m(p, r, t)
                exact_time = (
                    max(Fraction(0), p.effective_capacity(r.machine, t) - r.setup_time)
                    / r.process_time
                )
                assert m >= min(exact_time, p.total_demand(r.product)) and m * 10**6 == int(
                    m * 10**6
                )

    def test_render_is_exact_and_refuses_repeating_decimals(self) -> None:
        assert render(Fraction(1, 8)) == "0.125" and render(Fraction(-5)) == "-5"
        with pytest.raises(ValueError):
            render(Fraction(1, 3))

    def test_stochastic_formulation_shares_first_stage_and_splits_recourse(self) -> None:
        p = capacitated(6, scenarios=3)
        f = formulate(p)
        scen = {k.scenario for k in f.variables.values() if k.kind is VarKind.INVENTORY}
        assert f.stochastic and scen == {"S1", "S2", "S3"}
        assert all(
            k.scenario is None
            for k in f.variables.values()
            if k.kind in (VarKind.PRODUCTION, VarKind.SETUP)
        )


# ============================================================================ method selection
class TestMethodSelection:
    def test_structure_decides_lp_milp_or_stochastic(self) -> None:
        assert select_method(capacitated(1, setups=False)).method is Method.DETERMINISTIC_LP
        assert select_method(capacitated(1)).method is Method.DETERMINISTIC_MILP
        d = select_method(capacitated(1, scenarios=2))
        assert d.method is Method.TWO_STAGE_STOCHASTIC_DE and d.assumptions and d.rationale
        assert any(m is Method.DETERMINISTIC_MILP for m, _ in d.rejected)

    def test_a_method_that_cannot_represent_the_model_is_refused_not_relaxed(self) -> None:
        d = select_method(capacitated(1), Method.DETERMINISTIC_LP)
        assert d.refused and d.reason == "REQUESTED_METHOD_CANNOT_REPRESENT_MODEL"
        d2 = select_method(capacitated(1), Method.TWO_STAGE_STOCHASTIC_DE)
        assert d2.refused
        r = solve_lot_sizing(capacitated(1), method=Method.DETERMINISTIC_LP)
        assert r.status == PlanStatus.REFUSED and r.formulation is None

    def test_too_large_for_a_monolithic_solve_is_refused_with_the_needed_method(self) -> None:
        big = generate(1, 40, 10, 30, scenarios=8)
        d = select_method(big)
        assert (
            d.refused
            and d.reason == "MODEL_TOO_LARGE_FOR_MONOLITHIC_SOLVE"
            and "decomposition" in d.rationale[0]
        )

    def test_engine_choice_is_separate_and_explicit_engines_are_never_replaced(self) -> None:
        p = capacitated(2)
        r = solve_lot_sizing(p, solver=planning_orchestrator("CP-SAT"))
        assert (
            r.status == PlanStatus.NO_VERIFIED_PLAN and r.engine is None
        )  # continuous x: CP-SAT cannot
        assert r.engine_candidates == () and r.method.method is Method.DETERMINISTIC_MILP
        ok = solve_lot_sizing(p)
        assert ok.status == PlanStatus.VERIFIED_PLAN and ok.engine in ("HiGHS", "SCIP")
        assert "CP-SAT" in dict(ok.rejected_engines)


# ============================================================================ oracles
class TestOracles:
    @pytest.mark.parametrize("seed", range(10))
    def test_uncapacitated_single_item_matches_wagner_whitin(self, seed: int) -> None:
        rng = np.random.default_rng(seed)
        horizon = int(rng.integers(3, 9))
        demand = [int(v) for v in rng.integers(0, 30, size=horizon)]
        setup, hold = int(rng.integers(20, 120)), f"{int(rng.integers(1, 9)) / 2}"
        r = solve_lot_sizing(single_item(demand, setup, hold))
        assert r.status == PlanStatus.VERIFIED_PLAN, r.notes
        exact = wagner_whitin(demand, Fraction(setup), Fraction(Decimal(hold)), Fraction(3))
        assert r.verified_cost is not None and close(float(r.verified_cost), float(exact), 2e-4)

    @pytest.mark.parametrize(
        ("seed", "kw"),
        [
            (11, {}),
            (12, {"tightness": "1.1"}),
            (13, {"machines": 2, "periods": 2}),
            (14, {"labor": True}),
            (15, {"storage": True}),
            (16, {"maintenance": True}),
            (17, {"energy_peak": True}),
            (18, {"end_backlog_allowed": True, "tightness": "0.8"}),
        ],
    )
    def test_capacitated_instances_match_exhaustive_enumeration(
        self, seed: int, kw: dict[str, Any]
    ) -> None:
        p = capacitated(seed, **kw)
        expected = brute_force(p)
        r = solve_lot_sizing(p)
        if expected is None:
            assert r.status in (PlanStatus.INFEASIBLE_REPORTED, PlanStatus.NO_VERIFIED_PLAN)
            return
        assert r.status == PlanStatus.VERIFIED_PLAN, r.notes
        assert r.verified_cost is not None and close(float(r.verified_cost), expected, 2e-4)

    def test_lp_variant_matches_enumeration(self) -> None:
        p = capacitated(21, setups=False)
        r = solve_lot_sizing(p)
        assert r.status == PlanStatus.VERIFIED_PLAN and "LP optimum" in r.optimality
        expected = brute_force(p)
        assert (
            expected is not None
            and r.verified_cost is not None
            and close(float(r.verified_cost), expected)
        )


# ============================================================================ verification
class TestIndependentVerification:
    def test_verified_cost_breakdown_adds_up_and_matches_the_solver(self) -> None:
        p = capacitated(31, products=3, machines=2, periods=4, energy_peak=True, labor=True)
        r = solve_lot_sizing(p)
        assert r.status == PlanStatus.VERIFIED_PLAN and r.verification is not None
        c = r.verification.cost
        assert (
            c is not None and c.total == c.production + c.energy + c.setup + c.holding + c.backlog
        )
        assert r.solver_objective is not None and close(float(c.total), r.solver_objective)
        assert sum(r.verification.energy_kwh.values()) > 0

    def test_tampered_plans_are_rejected(self) -> None:
        p = capacitated(32)
        r = solve_lot_sizing(p)
        assert r.plan is not None
        prod, setups = dict(r.plan.production), dict(r.plan.setups)
        k = max(prod, key=lambda q: prod[q])
        bad_setup = ProductionPlan(prod, {**setups, k: 0})
        assert not verify_plan(p, bad_setup).feasible
        over = ProductionPlan({**prod, k: prod[k] + 10**4}, setups)
        v = verify_plan(p, over)
        assert not v.feasible and any("over capacity" in s for s in v.violations)
        frac = ProductionPlan.from_floats(
            {q: float(v2) for q, v2 in prod.items()},
            {**{q: float(s) for q, s in setups.items()}, k: 0.5},
        )
        assert not verify_plan(p, frac).feasible
        short = ProductionPlan({q: Fraction(0) for q in prod}, setups)
        assert not verify_plan(p, short).feasible  # end backlog forbidden

    def test_infeasible_instance_is_reported_and_independently_explained(self) -> None:
        p = build_problem(
            problem_id="INF",
            periods=2,
            products=[{"id": "A", "holding_cost": 1, "backlog_cost": 9}],
            machines=[{"id": "M", "capacity": [5, 5]}],
            routes=[
                {
                    "product": "A",
                    "machine": "M",
                    "process_time": 1,
                    "setup_time": 1,
                    "setup_cost": 10,
                }
            ],
            demand={"A": [6, 6]},
            energy_price=[0, 0],
            provenance=Provenance.SYNTHETIC,
        )
        r = solve_lot_sizing(p)
        assert (
            r.status in (PlanStatus.INFEASIBLE_REPORTED, PlanStatus.NO_VERIFIED_PLAN)
            and r.plan is None
        )
        # independent reason: total machine time after setups (2 * (5 - 1)) is below total
        # demand (12)
        assert 2 * (5 - 1) < 12 and brute_force(p) is None

    def test_maintenance_window_with_no_capacity_forces_zero_production(self) -> None:
        p = build_problem(
            problem_id="MNT",
            periods=3,
            products=[{"id": "A", "holding_cost": "0.5", "backlog_cost": 50}],
            machines=[{"id": "M", "capacity": [40, 40, 40]}],
            routes=[
                {"product": "A", "machine": "M", "process_time": 1, "setup_cost": 5, "unit_cost": 1}
            ],
            demand={"A": [10, 10, 10]},
            energy_price=[0, 0, 0],
            provenance=Provenance.SYNTHETIC,
            maintenance=[{"machine": "M", "period": 2, "available_fraction": 0}],
        )
        r = solve_lot_sizing(p)
        assert r.status == PlanStatus.VERIFIED_PLAN and r.plan is not None
        assert r.plan.production[("A", "M", 2)] <= Fraction(1, 10**6)

    def test_energy_peak_shifts_production_away_from_expensive_periods(self) -> None:
        def make(peak: str) -> LotSizingProblem:
            return build_problem(
                problem_id="NRG",
                periods=3,
                products=[{"id": "A", "holding_cost": "0.1", "backlog_cost": 50}],
                machines=[{"id": "M", "capacity": [100, 100, 100]}],
                routes=[{"product": "A", "machine": "M", "process_time": 1, "energy_per_unit": 10}],
                demand={"A": [10, 10, 10]},
                energy_price=["0.1", peak, "0.1"],
                provenance=Provenance.SYNTHETIC,
            )

        flat, spiky = solve_lot_sizing(make("0.1")), solve_lot_sizing(make("2"))
        assert flat.verification is not None and spiky.verification is not None
        assert spiky.verification.energy_kwh[2] < flat.verification.energy_kwh[2]
        assert spiky.verification.energy_kwh[2] == 0  # producing in t1 and holding is cheaper

    def test_wide_coefficient_ranges_still_verify(self) -> None:
        p = build_problem(
            problem_id="NUM",
            periods=3,
            products=[{"id": "A", "holding_cost": "0.0001", "backlog_cost": 100000}],
            machines=[{"id": "M", "capacity": ["2500.5", "0.75", "2500.5"]}],
            routes=[
                {
                    "product": "A",
                    "machine": "M",
                    "process_time": "0.0025",
                    "setup_cost": 1000000,
                    "unit_cost": "0.001",
                    "energy_per_unit": "0.0001",
                }
            ],
            demand={"A": [100000, 0, 250000]},
            energy_price=["0.2", "0.2", "0.2"],
            provenance=Provenance.SYNTHETIC,
        )
        r = solve_lot_sizing(p)
        assert r.status == PlanStatus.VERIFIED_PLAN, r.notes
        assert r.verification is not None and r.verification.max_violation < Fraction(1, 10**3)

    def test_recommendation_is_advisory_and_labels_synthetic_data(self) -> None:
        r = solve_lot_sizing(capacitated(33))
        assert r.recommendation is not None and r.recommendation.requires_human_approval
        assert r.recommendation.actuation is None
        assert any("SYNTHETIC" in s for s in r.recommendation.summary)


# ============================================================================ stochastic
class TestStochastic:
    @pytest.mark.parametrize("seed", [41, 42, 43])
    def test_value_of_stochastic_solution_relations_hold(self, seed: int) -> None:
        p = capacitated(seed, scenarios=3, tightness="1.2")
        a = analyze_value_of_stochastic_solution(p)
        assert a.relations_hold, a.notes
        assert a.vss >= -a.tolerance and a.evpi >= -a.tolerance
        rp_obj = a.recourse.solver_objective
        assert rp_obj is not None and close(float(a.rp), rp_obj)  # expected cost recomputed exactly

    def test_single_scenario_collapses_rp_eev_and_ws(self) -> None:
        p = generate(44, 2, 1, 3, scenarios=1)
        a = analyze_value_of_stochastic_solution(p)
        assert close(float(a.rp), float(a.ws), 2e-4) and close(float(a.rp), float(a.eev), 2e-4)

    @pytest.mark.parametrize("seed", [45, 46, 47])
    def test_recourse_problem_matches_enumeration_of_the_deterministic_equivalent(
        self, seed: int
    ) -> None:
        p = generate(seed, 2, 1, 3, scenarios=3, tightness="1.2")
        r = solve_lot_sizing(p)
        assert r.status == PlanStatus.VERIFIED_PLAN and r.verification is not None, r.notes
        expected = brute_force(p)
        assert expected is not None and r.verified_cost is not None
        assert close(float(r.verified_cost), expected, 2e-4)
