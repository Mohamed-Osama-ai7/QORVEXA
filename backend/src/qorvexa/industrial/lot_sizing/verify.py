"""Independent verification of a production plan against the *domain data* (not the IR, not the
solver).

A plan is the first-stage decision: production ``x[p,m,t]`` and setups ``y[p,m,t]``. Inventory and
backlog are not trusted from the solver; they follow from the plan in closed form. With net
inventory
``N[p,t] = I0[p] + sum_{k<=t} (sum_m x[p,m,k] - d[p,k])`` and holding/backlog costs >= 0, the
cheapest
admissible split is ``I = max(N, 0)``, ``B = max(-N, 0)`` (holding both is dominated), so:

* the plan is feasible iff capacity, linking, labor and storage hold for that split and, when end
  backlog is not allowed, ``N[p,T] >= 0``;
* its exact cost (deterministic) or exact expected cost over the scenarios is a closed-form sum.

Solver values are taken as the exact rationals of their binary64 values (``Fraction(float)``), so
the
reported violations are the true violations of the numbers the solver returned. A small absolute and
relative tolerance (default 1e-6) separates floating-point noise from a wrong plan; the maximum
violation is always reported.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from fractions import Fraction

from qorvexa.industrial.lot_sizing.formulation import needs_setup
from qorvexa.industrial.lot_sizing.model import LotSizingProblem

Key = tuple[str, str, int]  # (product, machine, period)

DEFAULT_TOL: Fraction = Fraction(1, 10**6)


@dataclass(frozen=True)
class ProductionPlan:
    production: Mapping[Key, Fraction]
    setups: Mapping[Key, int]

    @classmethod
    def from_floats(
        cls, production: Mapping[Key, float], setups: Mapping[Key, float]
    ) -> ProductionPlan:
        """Exact rationals of the solver's binary64 values; setups rounded only if within 1e-6."""
        prod = {k: Fraction(v) for k, v in production.items()}
        st: dict[Key, int] = {}
        for k, v in setups.items():
            nearest = round(v)
            st[k] = (
                nearest if abs(v - nearest) <= 1e-6 and nearest in (0, 1) else -1
            )  # -1 = not binary
        return cls(prod, st)


@dataclass(frozen=True)
class CostBreakdown:
    production: Fraction
    energy: Fraction
    setup: Fraction
    holding: Fraction
    backlog: Fraction

    @property
    def total(self) -> Fraction:
        return self.production + self.energy + self.setup + self.holding + self.backlog


@dataclass(frozen=True)
class PlanVerification:
    feasible: bool
    violations: tuple[str, ...]
    max_violation: Fraction
    cost: CostBreakdown | None  # deterministic cost, or expected cost with scenarios
    scenario_costs: Mapping[str, Fraction] = field(default_factory=dict)
    inventory: Mapping[tuple[str, int], Fraction] = field(default_factory=dict)
    backlog: Mapping[tuple[str, int], Fraction] = field(default_factory=dict)
    utilization: Mapping[tuple[str, int], Fraction] = field(default_factory=dict)
    energy_kwh: Mapping[int, Fraction] = field(default_factory=dict)
    fill_rate: Fraction | None = None  # share of demand met in its own period (deterministic)

    @property
    def total_cost(self) -> Fraction | None:
        return None if self.cost is None else self.cost.total


def _net_inventory(
    problem: LotSizingProblem, plan: ProductionPlan, demand: Mapping[str, tuple[Fraction, ...]]
) -> dict[tuple[str, int], Fraction]:
    out: dict[tuple[str, int], Fraction] = {}
    for p in problem.products:
        n = p.initial_inventory
        for t in range(1, problem.periods + 1):
            made = sum(
                (
                    plan.production.get((p.id, r.machine, t), Fraction(0))
                    for r in problem.routes
                    if r.product == p.id
                ),
                Fraction(0),
            )
            n += made - demand[p.id][t - 1]
            out[(p.id, t)] = n
    return out


def _recourse_cost(
    problem: LotSizingProblem, net: Mapping[tuple[str, int], Fraction]
) -> tuple[Fraction, Fraction]:
    hold = Fraction(0)
    late = Fraction(0)
    for p in problem.products:
        for t in range(1, problem.periods + 1):
            n = net[(p.id, t)]
            if n > 0:
                hold += p.holding_cost * n
            else:
                late += p.backlog_cost * (-n)
    return hold, late


def verify_plan(
    problem: LotSizingProblem, plan: ProductionPlan, tol: Fraction = DEFAULT_TOL
) -> PlanVerification:
    """Check every domain constraint and recompute the cost exactly (expected cost with "
    "scenarios)."""
    horizon = problem.periods
    issues: list[str] = []
    worst = Fraction(0)

    def violate(amount: Fraction, scale: Fraction, msg: str) -> None:
        nonlocal worst
        allowed = tol * (1 + abs(scale))
        worst = max(worst, amount)
        if amount > allowed:
            issues.append(f"{msg} (violation {float(amount):.3g})")

    route_keys = {(r.product, r.machine) for r in problem.routes}
    for k in plan.production:
        if (k[0], k[1]) not in route_keys or not 1 <= k[2] <= horizon:
            issues.append(f"production {k} is not a declared route/period")
    for k, v in plan.setups.items():
        if v not in (0, 1):
            issues.append(f"setup {k} is not binary")

    def x(pid: str, mid: str, t: int) -> Fraction:
        return plan.production.get((pid, mid, t), Fraction(0))

    def y(pid: str, mid: str, t: int) -> int:
        return plan.setups.get((pid, mid, t), 0)

    production = energy = setup = Fraction(0)
    energy_kwh: dict[int, Fraction] = {}
    util: dict[tuple[str, int], Fraction] = {}
    for t in range(1, horizon + 1):
        energy_kwh[t] = Fraction(0)
        for r in problem.routes:
            q = x(r.product, r.machine, t)
            violate(
                -q if q < 0 else Fraction(0),
                Fraction(0),
                f"negative production {r.product}/{r.machine}/t{t}",
            )
            production += r.unit_cost * q
            energy += r.energy_per_unit * problem.energy_price[t - 1] * q
            energy_kwh[t] += r.energy_per_unit * q
            if needs_setup(r):
                on = y(r.product, r.machine, t)
                setup += r.setup_cost * max(on, 0)
                if on != 1:
                    violate(
                        max(q, Fraction(0)),
                        Fraction(0),
                        f"{r.product} runs on {r.machine} in t{t} without a setup",
                    )
        for mch in problem.machines:
            used = Fraction(0)
            for r in problem.routes:
                if r.machine != mch.id:
                    continue
                used += r.process_time * x(r.product, r.machine, t)
                if needs_setup(r) and y(r.product, r.machine, t) == 1:
                    used += r.setup_time
            cap = problem.effective_capacity(mch.id, t)
            violate(max(used - cap, Fraction(0)), cap, f"machine {mch.id} over capacity in t{t}")
            util[(mch.id, t)] = (
                used / cap if cap > 0 else (Fraction(0) if used == 0 else Fraction(-1))
            )
        if problem.labor_capacity is not None:
            hours = sum(
                (r.labor_per_unit * x(r.product, r.machine, t) for r in problem.routes), Fraction(0)
            )
            cap_l = problem.labor_capacity[t - 1]
            violate(max(hours - cap_l, Fraction(0)), cap_l, f"labor over capacity in t{t}")

    def check_net(net: Mapping[tuple[str, int], Fraction], label: str) -> None:
        for p in problem.products:
            if not problem.end_backlog_allowed:
                n_end = net[(p.id, horizon)]
                violate(
                    max(-n_end, Fraction(0)),
                    problem.total_demand(p.id),
                    f"{label}end backlog of {p.id}",
                )
        if problem.storage_capacity is not None:
            for t in range(1, horizon + 1):
                stored = sum(
                    (
                        p.storage_per_unit * max(net[(p.id, t)], Fraction(0))
                        for p in problem.products
                    ),
                    Fraction(0),
                )
                cap_s = problem.storage_capacity[t - 1]
                violate(
                    max(stored - cap_s, Fraction(0)), cap_s, f"{label}storage over capacity in t{t}"
                )

    scen_costs: dict[str, Fraction] = {}
    inventory: dict[tuple[str, int], Fraction] = {}
    backlog: dict[tuple[str, int], Fraction] = {}
    fill: Fraction | None = None
    if problem.scenarios:
        hold_e = late_e = Fraction(0)
        for s in problem.scenarios:
            net = _net_inventory(problem, plan, s.demand)
            check_net(net, f"scenario {s.id}: ")
            h, b = _recourse_cost(problem, net)
            scen_costs[s.id] = production + energy + setup + h + b
            hold_e += s.probability * h
            late_e += s.probability * b
        holding, late = hold_e, late_e
    else:
        net = _net_inventory(problem, plan, problem.demand)
        check_net(net, "")
        holding, late = _recourse_cost(problem, net)
        inventory = {k: max(v, Fraction(0)) for k, v in net.items()}
        backlog = {k: max(-v, Fraction(0)) for k, v in net.items()}
        total_d = sum((problem.total_demand(p.id) for p in problem.products), Fraction(0))
        if total_d > 0:
            late_units = Fraction(0)
            for p in problem.products:
                prev = Fraction(0)
                for t in range(1, horizon + 1):
                    late_units += max(backlog[(p.id, t)] - prev, Fraction(0))
                    prev = backlog[(p.id, t)]
            fill = 1 - late_units / total_d
    cost = CostBreakdown(production, energy, setup, holding, late)
    return PlanVerification(
        feasible=not issues,
        violations=tuple(issues),
        max_violation=worst,
        cost=cost,
        scenario_costs=scen_costs,
        inventory=inventory,
        backlog=backlog,
        utilization=util,
        energy_kwh=energy_kwh,
        fill_rate=fill,
    )
