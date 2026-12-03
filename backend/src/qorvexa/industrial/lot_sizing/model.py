"""Multi-period, multi-product, multi-machine capacitated lot-sizing: domain model and validation.

This is the input contract of Phase 3's first production-planning vertical slice. All numbers are
exact (``Fraction`` built from ``int``, ``Decimal`` or decimal strings; binary floats are refused)
so the independent verifier can recompute every constraint and the objective exactly.

Notation (t = 1..T periods, p products, m machines, r = (p, m) a route = "p can run on m"):

* ``demand[p][t]``           units of p due in period t (>= 0)
* ``capacity[m][t]``         machine time available (>= 0), reduced by maintenance windows
* route: ``process_time``    machine time per unit,     ``setup_time`` machine time per setup
         ``unit_cost``       currency per unit,         ``setup_cost`` currency per setup
         ``energy_per_unit`` kWh per unit,              ``labor_per_unit`` labor hours per unit
* ``energy_price[t]``        currency per kWh in period t (time-of-use tariff)
* product: ``holding_cost``  currency per unit and period held, ``backlog_cost`` per unit and
           period late, ``initial_inventory``, ``storage_per_unit`` (storage units per unit)
* optional ``storage_capacity[t]`` and ``labor_capacity[t]``

Every data set built by this repository's tests and benchmarks is synthetic and is labelled so
through ``provenance``; nothing here is real factory data.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from typing import Final

Number = int | Decimal | str | Fraction

_ID_RE: Final = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
MAX_PERIODS: Final = 52
MAX_PRODUCTS: Final = 60
MAX_MACHINES: Final = 30
MAX_SCENARIOS: Final = 50
MAX_ABS_VALUE: Final = Fraction(10**12)


class Provenance(StrEnum):
    SYNTHETIC = "SYNTHETIC"  # generated for tests/benchmarks; never presented as factory data
    USER_SUPPLIED = "USER_SUPPLIED"  # supplied by a caller; QORVEXA has not validated it on site


class LotSizingError(ValueError):
    """Input refused. ``issues`` lists every problem found as (code, message)."""

    def __init__(self, issues: Sequence[tuple[str, str]]) -> None:
        self.issues = tuple(issues)
        super().__init__("; ".join(f"{c}: {m}" for c, m in self.issues))


def exact(value: Number, what: str = "value") -> Fraction:
    """Convert to an exact Fraction. Floats and bools are refused (binary64 is not exact data)."""
    if isinstance(value, bool | float):
        raise LotSizingError([("NOT_EXACT", f"{what} must be int, Decimal or a decimal string")])
    if isinstance(value, Fraction):
        out = value
    elif isinstance(value, int):
        out = Fraction(value)
    elif isinstance(value, Decimal):
        if not value.is_finite():
            raise LotSizingError([("NOT_FINITE", f"{what} must be finite")])
        out = Fraction(value)
    elif isinstance(value, str):
        try:
            d = Decimal(value)
        except Exception as exc:  # decimal.InvalidOperation and friends
            raise LotSizingError([("NOT_A_NUMBER", f"{what}={value!r}")]) from exc
        if not d.is_finite():
            raise LotSizingError([("NOT_FINITE", f"{what} must be finite")])
        out = Fraction(d)
    else:
        raise LotSizingError([("NOT_EXACT", f"{what} has unsupported type {type(value).__name__}")])
    if abs(out) > MAX_ABS_VALUE:
        raise LotSizingError([("OUT_OF_RANGE", f"{what} exceeds 1e12 in magnitude")])
    return out


@dataclass(frozen=True)
class Product:
    id: str
    holding_cost: Fraction
    backlog_cost: Fraction
    initial_inventory: Fraction = Fraction(0)
    storage_per_unit: Fraction = Fraction(1)
    name: str = ""
    unit: str = "unit"


@dataclass(frozen=True)
class Machine:
    id: str
    capacity: tuple[Fraction, ...]  # machine time per period, before maintenance
    name: str = ""
    time_unit: str = "h"


@dataclass(frozen=True)
class Route:
    product: str
    machine: str
    process_time: Fraction
    setup_time: Fraction = Fraction(0)
    unit_cost: Fraction = Fraction(0)
    setup_cost: Fraction = Fraction(0)
    energy_per_unit: Fraction = Fraction(0)
    labor_per_unit: Fraction = Fraction(0)


@dataclass(frozen=True)
class MaintenanceWindow:
    """Planned maintenance: only ``available_fraction`` of the machine's time is usable."""

    machine: str
    period: int  # 1-based
    available_fraction: Fraction = Fraction(0)
    reason: str = "planned maintenance"


@dataclass(frozen=True)
class DemandScenario:
    id: str
    probability: Fraction
    demand: Mapping[str, tuple[Fraction, ...]]


@dataclass(frozen=True)
class LotSizingProblem:
    problem_id: str
    periods: int
    products: tuple[Product, ...]
    machines: tuple[Machine, ...]
    routes: tuple[Route, ...]
    demand: Mapping[str, tuple[Fraction, ...]]
    energy_price: tuple[Fraction, ...]
    provenance: Provenance
    storage_capacity: tuple[Fraction, ...] | None = None
    labor_capacity: tuple[Fraction, ...] | None = None
    maintenance: tuple[MaintenanceWindow, ...] = ()
    end_backlog_allowed: bool = False
    scenarios: tuple[DemandScenario, ...] = ()
    currency: str = "EUR"
    notes: tuple[str, ...] = field(default=())

    # ------------------------------------------------------------------ derived data
    def product(self, pid: str) -> Product:
        return next(p for p in self.products if p.id == pid)

    def route(self, pid: str, mid: str) -> Route | None:
        return next((r for r in self.routes if r.product == pid and r.machine == mid), None)

    def routes_sorted(self) -> list[Route]:
        return sorted(self.routes, key=lambda r: (r.product, r.machine))

    def effective_capacity(self, mid: str, t: int) -> Fraction:
        """Machine time in period t (1-based) after maintenance windows."""
        cap = next(m for m in self.machines if m.id == mid).capacity[t - 1]
        for w in self.maintenance:
            if w.machine == mid and w.period == t:
                cap *= w.available_fraction
        return cap

    def unit_variable_cost(self, r: Route, t: int) -> Fraction:
        """Unit cost plus energy cost at period t's tariff."""
        return r.unit_cost + r.energy_per_unit * self.energy_price[t - 1]

    @property
    def needs_setups(self) -> bool:
        """True when a binary setup decision changes cost or capacity (else the model is an LP)."""
        return any(r.setup_cost > 0 or r.setup_time > 0 for r in self.routes)

    def total_demand(
        self, pid: str, demand: Mapping[str, tuple[Fraction, ...]] | None = None
    ) -> Fraction:
        d = self.demand if demand is None else demand
        return sum(d[pid], Fraction(0))

    def with_demand(
        self, demand: Mapping[str, tuple[Fraction, ...]], suffix: str
    ) -> LotSizingProblem:
        """The same problem with another demand profile and no scenarios (validated again)."""
        from dataclasses import replace

        return validate(
            replace(
                self,
                demand=dict(demand),
                scenarios=(),
                problem_id=(self.problem_id[: 32 - len(suffix)] + suffix),
            )
        )

    def mean_demand(self) -> dict[str, tuple[Fraction, ...]]:
        """Probability-weighted expected demand over the scenarios (exact)."""
        return {
            p.id: tuple(
                sum((s.probability * s.demand[p.id][t] for s in self.scenarios), Fraction(0))
                for t in range(self.periods)
            )
            for p in self.products
        }


# ---------------------------------------------------------------------- validation
def _check_id(issues: list[tuple[str, str]], kind: str, value: str) -> None:
    if not _ID_RE.match(value):
        issues.append(("BAD_ID", f"{kind} id {value!r} must match [A-Za-z0-9_-]{{1,32}}"))


def _series(
    issues: list[tuple[str, str]], what: str, values: Sequence[Fraction], periods: int
) -> None:
    if len(values) != periods:
        issues.append(("BAD_LENGTH", f"{what} has {len(values)} values, expected {periods}"))
    if any(v < 0 for v in values):
        issues.append(("NEGATIVE", f"{what} must be >= 0"))


def validate(p: LotSizingProblem) -> LotSizingProblem:
    """Collect every structural/data problem and raise once; return the problem unchanged if "
    "valid."""
    issues: list[tuple[str, str]] = []
    if not isinstance(p.provenance, Provenance):
        issues.append(("NO_PROVENANCE", "provenance must state SYNTHETIC or USER_SUPPLIED"))
    if not 1 <= p.periods <= MAX_PERIODS:
        issues.append(("BAD_HORIZON", f"periods must be 1..{MAX_PERIODS}"))
    if not 1 <= len(p.products) <= MAX_PRODUCTS:
        issues.append(("SIZE", f"1..{MAX_PRODUCTS} products required"))
    if not 1 <= len(p.machines) <= MAX_MACHINES:
        issues.append(("SIZE", f"1..{MAX_MACHINES} machines required"))
    _check_id(issues, "problem", p.problem_id)
    pids = [x.id for x in p.products]
    mids = [x.id for x in p.machines]
    for kind, ids in (("product", pids), ("machine", mids)):
        for i in ids:
            _check_id(issues, kind, i)
        if len(set(ids)) != len(ids):
            issues.append(("DUPLICATE_ID", f"duplicate {kind} ids"))
    for x in p.products:
        if min(x.holding_cost, x.backlog_cost, x.initial_inventory) < 0 or x.storage_per_unit < 0:
            issues.append(
                ("NEGATIVE", f"product {x.id}: costs, inventory and storage use must be >= 0")
            )
    for mch in p.machines:
        _series(issues, f"capacity of {mch.id}", mch.capacity, p.periods)
    seen: set[tuple[str, str]] = set()
    for r in p.routes:
        key = (r.product, r.machine)
        if r.product not in pids or r.machine not in mids:
            issues.append(
                ("BAD_REFERENCE", f"route {key} references an unknown product or machine")
            )
        if key in seen:
            issues.append(("DUPLICATE_ROUTE", f"route {key} declared twice"))
        seen.add(key)
        if r.process_time <= 0:
            issues.append(("BAD_ROUTE", f"route {key}: process_time must be > 0"))
        values = (r.setup_time, r.unit_cost, r.setup_cost, r.energy_per_unit, r.labor_per_unit)
        if any(v < 0 for v in values):
            issues.append(("NEGATIVE", f"route {key}: times, costs, energy and labor must be >= 0"))
    for pid in pids:
        if not any(r.product == pid for r in p.routes):
            issues.append(("NO_ROUTE", f"product {pid} has no machine that can make it"))
    if set(p.demand) != set(pids):
        issues.append(("BAD_DEMAND", "demand must list exactly the declared products"))
    else:
        for pid in pids:
            _series(issues, f"demand of {pid}", p.demand[pid], p.periods)
    _series(issues, "energy_price", p.energy_price, p.periods)
    if p.storage_capacity is not None:
        _series(issues, "storage_capacity", p.storage_capacity, p.periods)
    if p.labor_capacity is not None:
        _series(issues, "labor_capacity", p.labor_capacity, p.periods)
    for w in p.maintenance:
        if w.machine not in mids or not 1 <= w.period <= p.periods:
            issues.append(("BAD_MAINTENANCE", f"window {w.machine}@{w.period} is out of range"))
        if not 0 <= w.available_fraction <= 1:
            issues.append(("BAD_MAINTENANCE", "available_fraction must be within [0, 1]"))
    if p.scenarios:
        _validate_scenarios(p, pids, issues)
    if issues:
        raise LotSizingError(issues)
    return p


def _validate_scenarios(
    p: LotSizingProblem, pids: list[str], issues: list[tuple[str, str]]
) -> None:
    if len(p.scenarios) > MAX_SCENARIOS:
        issues.append(("SIZE", f"at most {MAX_SCENARIOS} scenarios"))
    sids = [s.id for s in p.scenarios]
    for sid in sids:
        _check_id(issues, "scenario", sid)
    if len(set(sids)) != len(sids):
        issues.append(("DUPLICATE_ID", "duplicate scenario ids"))
    if any(s.probability <= 0 for s in p.scenarios):
        issues.append(("BAD_PROBABILITY", "scenario probabilities must be > 0"))
    if sum((s.probability for s in p.scenarios), Fraction(0)) != 1:
        issues.append(("BAD_PROBABILITY", "scenario probabilities must sum to exactly 1"))
    for s in p.scenarios:
        if set(s.demand) != set(pids):
            issues.append(
                ("BAD_DEMAND", f"scenario {s.id} must list exactly the declared products")
            )
            continue
        for pid in pids:
            _series(issues, f"scenario {s.id} demand of {pid}", s.demand[pid], p.periods)
    # Relatively complete recourse: with production fixed, inventory/backlog must always absorb the
    # scenario's demand. That holds only when unmet demand may stay backlogged at the horizon
    # end and
    # no storage limit can make surplus infeasible. Anything else is refused, not approximated.
    if not p.end_backlog_allowed:
        issues.append(("RECOURSE", "scenario planning requires end_backlog_allowed=True"))
    if p.storage_capacity is not None:
        issues.append(
            ("UNSUPPORTED_FEATURE", "storage capacity is not supported with scenarios yet")
        )


# ---------------------------------------------------------------------- builder helpers
def _fr_series(values: Iterable[Number], what: str) -> tuple[Fraction, ...]:
    return tuple(exact(v, what) for v in values)


def build_problem(
    *,
    problem_id: str,
    periods: int,
    products: Sequence[Mapping[str, object]],
    machines: Sequence[Mapping[str, object]],
    routes: Sequence[Mapping[str, object]],
    demand: Mapping[str, Sequence[Number]],
    energy_price: Sequence[Number],
    provenance: Provenance,
    storage_capacity: Sequence[Number] | None = None,
    labor_capacity: Sequence[Number] | None = None,
    maintenance: Sequence[Mapping[str, object]] = (),
    end_backlog_allowed: bool = False,
    scenarios: Sequence[Mapping[str, object]] = (),
    currency: str = "EUR",
) -> LotSizingProblem:
    """Build and validate a problem from plain mappings (exact numbers only)."""

    def f(d: Mapping[str, object], key: str, default: Number = 0) -> Fraction:
        return exact(d.get(key, default), key)  # type: ignore[arg-type]

    prods = tuple(
        Product(
            id=str(x["id"]),
            holding_cost=f(x, "holding_cost"),
            backlog_cost=f(x, "backlog_cost"),
            initial_inventory=f(x, "initial_inventory"),
            storage_per_unit=f(x, "storage_per_unit", 1),
            name=str(x.get("name", x["id"])),
        )
        for x in products
    )
    machs = tuple(
        Machine(
            id=str(x["id"]),
            capacity=_fr_series(x["capacity"], "capacity"),  # type: ignore[arg-type]
            name=str(x.get("name", x["id"])),
        )
        for x in machines
    )
    rts = tuple(
        Route(
            product=str(x["product"]),
            machine=str(x["machine"]),
            process_time=f(x, "process_time"),
            setup_time=f(x, "setup_time"),
            unit_cost=f(x, "unit_cost"),
            setup_cost=f(x, "setup_cost"),
            energy_per_unit=f(x, "energy_per_unit"),
            labor_per_unit=f(x, "labor_per_unit"),
        )
        for x in routes
    )
    windows = tuple(
        MaintenanceWindow(
            machine=str(w["machine"]),
            period=int(w["period"]),  # type: ignore[call-overload]
            available_fraction=f(w, "available_fraction"),
            reason=str(w.get("reason", "planned maintenance")),
        )
        for w in maintenance
    )
    scen = tuple(
        DemandScenario(
            id=str(s["id"]),
            probability=f(s, "probability"),
            demand={
                k: _fr_series(v, f"scenario demand {k}")
                for k, v in s["demand"].items()  # type: ignore[attr-defined]
            },
        )
        for s in scenarios
    )
    return validate(
        LotSizingProblem(
            problem_id=problem_id,
            periods=periods,
            products=prods,
            machines=machs,
            routes=rts,
            demand={k: _fr_series(v, f"demand {k}") for k, v in demand.items()},
            energy_price=_fr_series(energy_price, "energy_price"),
            provenance=provenance,
            storage_capacity=None
            if storage_capacity is None
            else _fr_series(storage_capacity, "storage"),
            labor_capacity=None if labor_capacity is None else _fr_series(labor_capacity, "labor"),
            maintenance=windows,
            end_backlog_allowed=end_backlog_allowed,
            scenarios=scen,
            currency=currency,
        )
    )
