"""Compile a ``LotSizingProblem`` into the strict-ingress ``GeneralizedProblemSpec`` JSON.

Two formulations share one builder:

* deterministic (LP if no route needs a setup decision, else MILP), and
* the two-stage stochastic *deterministic equivalent*: production and setups are first-stage
  ("here and now") decisions shared by every scenario; inventory and backlog are second-stage
  recourse per scenario, weighted by the scenario probabilities.

Model (t = 1..T, scenario index s omitted in the deterministic case)::

    min  sum_{r,t} c[r,t] x[r,t] + sum_{r,t} K[r] y[r,t] + sum_{s} pi[s] sum_{p,t} (h[p] I[s,p,t] +
    b[p] B[s,p,t])
    s.t. sum_{m} x[p,m,t] + I[s,p,t-1] - B[s,p,t-1] - I[s,p,t] + B[s,p,t] = d[s,p,t]   (I[.,0]=I0,
    B[.,0]=0)
         sum_{p} (a[p,m] x[p,m,t] + st[p,m] y[p,m,t]) <= cap_eff[m,t]                  machine time
         x[r,t] - M[r,t] y[r,t] <= 0                                                    setup
         linking
         sum_{p} v[p] I[p,t] <= S[t]            (deterministic only)                    storage
         sum_{r} l[r] x[r,t] <= L[t]                                                    labor
         B[s,p,T] = 0 unless end backlog is allowed; x, I, B >= 0; y binary

with c[r,t] = unit cost + energy per unit * energy price[t]. ``y`` exists only for routes with a
positive setup cost or setup time. ``M[r,t] = min(cap_eff/a after the setup time, D[p])`` rounded up
to 1e-6, with D[p] the largest total demand of p over the horizon (over all scenarios). Total
production of p above D[p] - I0[p] is dominated when costs are >= 0 (argument in ``LOT_SIZING.md``),
so the bound removes no optimal plan; the verifier checks the plan against the domain data, never
against M. Each linking row is divided by the power of ten at or above M (same constraint, better
conditioned) so that integrality tolerances cannot masquerade as row violations.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from decimal import Decimal, localcontext
from enum import StrEnum
from fractions import Fraction
from typing import Any, Final

from qorvexa.contracts.solver_fabric import GeneralizedProblemSpec
from qorvexa.industrial.lot_sizing.model import LotSizingProblem, Route
from qorvexa.problem_ir.raw_ingress import parse_problem_spec_json

FORMULATION_ID: Final = "qorvexa-lot-sizing/0.1.0"
BIG_M_DECIMALS: Final = 6


class VarKind(StrEnum):
    PRODUCTION = "x"
    SETUP = "y"
    INVENTORY = "I"
    BACKLOG = "B"


@dataclass(frozen=True)
class VarKey:
    kind: VarKind
    product: str
    period: int
    machine: str | None = None
    scenario: str | None = None


@dataclass(frozen=True)
class LotSizingFormulation:
    spec_json: str
    variables: dict[str, VarKey]  # IR variable id -> meaning
    big_m: dict[tuple[str, str, int], Fraction]
    stochastic: bool
    has_binaries: bool
    spec_sha256: str
    formulation_id: str = FORMULATION_ID

    def to_spec(self) -> GeneralizedProblemSpec:
        return parse_problem_spec_json(self.spec_json)

    def var_id(self, key: VarKey) -> str:
        return var_id(key)


def var_id(k: VarKey) -> str:
    parts = [k.kind.value]
    if k.scenario is not None:
        parts.append(k.scenario)
    parts.append(k.product)
    if k.machine is not None:
        parts.append(k.machine)
    parts.append(f"t{k.period:02d}")
    return ".".join(parts)


def needs_setup(r: Route) -> bool:
    return r.setup_cost > 0 or r.setup_time > 0


# ---------------------------------------------------------------------- exact rendering
def render(v: Fraction) -> str:
    """Exact decimal text for a Fraction whose denominator has only the prime factors 2 and 5."""
    den = v.denominator
    for f in (2, 5):
        while den % f == 0:
            den //= f
    if den != 1:
        raise ValueError(f"{v} has no finite decimal expansion")
    with localcontext() as ctx:
        ctx.prec = 200
        s = format(Decimal(v.numerator) / Decimal(v.denominator), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def ceil_decimal(v: Fraction, places: int = BIG_M_DECIMALS) -> Fraction:
    scale = 10**places
    return Fraction(math.ceil(v * scale), scale)


class _Num:
    """Marker so the JSON writer emits an exact number token instead of a string."""

    __slots__ = ("text",)

    def __init__(self, v: Fraction) -> None:
        self.text = render(v)


def _dump(o: Any) -> str:
    if isinstance(o, dict):
        return "{" + ",".join(f"{json.dumps(k)}:{_dump(v)}" for k, v in o.items()) + "}"
    if isinstance(o, list):
        return "[" + ",".join(_dump(v) for v in o) + "]"
    if isinstance(o, _Num):
        return o.text
    return json.dumps(o, ensure_ascii=True)


def _lit(v: Fraction) -> dict[str, Any]:
    return {"type": "literal", "dataType": "real", "value": _Num(v)}


def _expr(terms: list[tuple[Fraction, str]]) -> dict[str, Any]:
    nodes = [
        {
            "type": "binary_op",
            "operator": "mul",
            "left": _lit(c),
            "right": {"type": "variable_ref", "variableId": v},
        }
        for c, v in terms
        if c != 0
    ]
    if not nodes:
        return _lit(Fraction(0))
    if len(nodes) == 1:
        return nodes[0]
    return {"type": "nary_op", "operator": "sum", "arguments": nodes}


# ---------------------------------------------------------------------- builder
def big_m(problem: LotSizingProblem, r: Route, t: int) -> Fraction:
    cap = problem.effective_capacity(r.machine, t)
    time_bound = max(Fraction(0), cap - r.setup_time) / r.process_time
    demands = [problem.demand] + [s.demand for s in problem.scenarios]
    demand_bound = max(problem.total_demand(r.product, d) for d in demands)
    return ceil_decimal(min(time_bound, demand_bound))


def formulate(problem: LotSizingProblem, *, stochastic: bool | None = None) -> LotSizingFormulation:
    """Build the IR JSON. ``stochastic`` defaults to "the problem has scenarios"."""
    use_scen = bool(problem.scenarios) if stochastic is None else stochastic
    if use_scen and not problem.scenarios:
        raise ValueError("stochastic formulation requested but the problem has no scenarios")
    horizon = problem.periods
    periods = range(1, horizon + 1)
    routes = problem.routes_sorted()
    products = sorted(problem.products, key=lambda p: p.id)
    machines = sorted(problem.machines, key=lambda m: m.id)
    scen = (
        [(s.id, s.probability, s.demand) for s in problem.scenarios]
        if use_scen
        else [(None, Fraction(1), problem.demand)]
    )

    variables: dict[str, VarKey] = {}
    var_json: list[dict[str, Any]] = []
    big: dict[tuple[str, str, int], Fraction] = {}

    def add_var(key: VarKey, domain: str, lo: Fraction, hi: Fraction | None, name: str) -> str:
        vid = var_id(key)
        variables[vid] = key
        var_json.append(
            {
                "id": vid,
                "name": name,
                "symbol": vid,
                "domain": domain,
                "lowerBound": _Num(lo),
                "upperBound": None if hi is None else _Num(hi),
                "epistemicStatus": "extracted_fact",
            }
        )
        return vid

    for r in routes:
        for t in periods:
            m = big_m(problem, r, t)
            big[(r.product, r.machine, t)] = m
            add_var(
                VarKey(VarKind.PRODUCTION, r.product, t, r.machine),
                "continuous",
                Fraction(0),
                m,
                f"Production of {r.product} on {r.machine} in period {t}",
            )
            if needs_setup(r):
                add_var(
                    VarKey(VarKind.SETUP, r.product, t, r.machine),
                    "binary",
                    Fraction(0),
                    Fraction(1),
                    f"Setup of {r.machine} for {r.product} in period {t}",
                )
    for sid, _, _ in scen:
        for p in products:
            for t in periods:
                add_var(
                    VarKey(VarKind.INVENTORY, p.id, t, scenario=sid),
                    "continuous",
                    Fraction(0),
                    None,
                    f"Inventory of {p.id} at end of period {t}",
                )
                end_cap = (
                    Fraction(0) if (t == horizon and not problem.end_backlog_allowed) else None
                )
                add_var(
                    VarKey(VarKind.BACKLOG, p.id, t, scenario=sid),
                    "continuous",
                    Fraction(0),
                    end_cap,
                    f"Backlog of {p.id} at end of period {t}",
                )

    def x(r: Route, t: int) -> str:
        return var_id(VarKey(VarKind.PRODUCTION, r.product, t, r.machine))

    def y(r: Route, t: int) -> str:
        return var_id(VarKey(VarKind.SETUP, r.product, t, r.machine))

    def inv(pid: str, t: int, sid: str | None) -> str:
        return var_id(VarKey(VarKind.INVENTORY, pid, t, scenario=sid))

    def back(pid: str, t: int, sid: str | None) -> str:
        return var_id(VarKey(VarKind.BACKLOG, pid, t, scenario=sid))

    cons: list[dict[str, Any]] = []

    def add_con(
        cid: str, name: str, cat: str, terms: list[tuple[Fraction, str]], rel: str, rhs: Fraction
    ) -> None:
        cons.append(
            {
                "id": cid,
                "name": name,
                "category": cat,
                "relation": rel,
                "expressionSummary": name,
                "expressionAst": _expr(terms),
                "boundValue": _Num(rhs),
                "hardness": "hard",
                "epistemicStatus": "extracted_fact",
            }
        )

    # inventory balance (per scenario)
    for sid, _, dem in scen:
        tag = "" if sid is None else f"{sid}."
        for p in products:
            for t in periods:
                terms = [(Fraction(1), x(r, t)) for r in routes if r.product == p.id]
                terms += [(Fraction(-1), inv(p.id, t, sid)), (Fraction(1), back(p.id, t, sid))]
                rhs = dem[p.id][t - 1]
                if t == 1:
                    rhs -= p.initial_inventory
                else:
                    terms += [
                        (Fraction(1), inv(p.id, t - 1, sid)),
                        (Fraction(-1), back(p.id, t - 1, sid)),
                    ]
                add_con(
                    f"BAL.{tag}{p.id}.t{t:02d}",
                    f"Inventory balance of {p.id} in period {t}",
                    "balance",
                    terms,
                    "==",
                    rhs,
                )
    # machine time
    for mch in machines:
        mr = [r for r in routes if r.machine == mch.id]
        if not mr:
            continue
        for t in periods:
            terms = [(r.process_time, x(r, t)) for r in mr]
            terms += [(r.setup_time, y(r, t)) for r in mr if needs_setup(r) and r.setup_time > 0]
            add_con(
                f"CAP.{mch.id}.t{t:02d}",
                f"Machine time of {mch.id} in period {t}",
                "capacity",
                terms,
                "<=",
                problem.effective_capacity(mch.id, t),
            )
    # setup linking
    for r in routes:
        if not needs_setup(r):
            continue
        for t in periods:
            m = big[(r.product, r.machine, t)]
            # x - M y <= 0 divided by 10^k (smallest power of ten >= M): the same constraint, but
            # a setup variable that is off by the solver's integrality tolerance now violates the
            # row by that tolerance times M/10^k <= 1 instead of times M. Unscaled, a 1.2e-8
            # integrality error times M ~ 100 exceeded the verifier's 1e-6 row tolerance and the
            # (otherwise optimal) incumbent was correctly refused.
            scale = Fraction(1, 10 ** max(0, math.ceil(math.log10(m)))) if m > 1 else Fraction(1)
            add_con(
                f"LINK.{r.product}.{r.machine}.t{t:02d}",
                f"Setup required to run {r.product} on {r.machine}",
                "operational",
                [(scale, x(r, t)), (-m * scale, y(r, t))],
                "<=",
                Fraction(0),
            )
    # storage (deterministic only; refused with scenarios by validation)
    if problem.storage_capacity is not None and not use_scen:
        for t in periods:
            add_con(
                f"STO.t{t:02d}",
                f"Storage in period {t}",
                "capacity",
                [(p.storage_per_unit, inv(p.id, t, None)) for p in products],
                "<=",
                problem.storage_capacity[t - 1],
            )
    # labor
    if problem.labor_capacity is not None and any(r.labor_per_unit > 0 for r in routes):
        for t in periods:
            add_con(
                f"LAB.t{t:02d}",
                f"Labor hours in period {t}",
                "capacity",
                [(r.labor_per_unit, x(r, t)) for r in routes],
                "<=",
                problem.labor_capacity[t - 1],
            )

    # objective
    obj: list[tuple[Fraction, str]] = []
    for r in routes:
        for t in periods:
            obj.append((problem.unit_variable_cost(r, t), x(r, t)))
            if needs_setup(r):
                obj.append((r.setup_cost, y(r, t)))
    for sid, prob, _ in scen:
        for p in products:
            for t in periods:
                obj.append((prob * p.holding_cost, inv(p.id, t, sid)))
                obj.append((prob * p.backlog_cost, back(p.id, t, sid)))

    has_bin = any(k.kind is VarKind.SETUP for k in variables.values())
    doc = {
        "schemaVersion": "1.1.0",
        "problemId": problem.problem_id + (".DE" if use_scen else ""),
        "title": f"Capacitated lot sizing {problem.problem_id}",
        "problemDescription": (
            "Two-stage stochastic deterministic equivalent of a capacitated lot-sizing problem"
            if use_scen
            else "Multi-period multi-product multi-machine capacitated lot-sizing problem"
        ),
        "problemType": "mixed_integer_linear_programming" if has_bin else "linear_programming",
        "timeHorizon": {"isSpecified": False, "notes": f"{horizon} periods"},
        "decisionVariables": var_json,
        "objectives": [
            {
                "id": "OBJ",
                "direction": "minimize",
                "name": "Expected total cost" if use_scen else "Total cost",
                "expressionSummary": "production + energy + setup + holding + backlog cost",
                "expressionAst": _expr(obj),
                "unit": problem.currency,
                "epistemicStatus": "extracted_fact",
            }
        ],
        "constraints": cons,
        "solverHandoffNotes": {"recommendedSolverFamily": "milp" if has_bin else "lp"},
    }
    text = _dump(doc)
    out = LotSizingFormulation(
        spec_json=text,
        variables=variables,
        big_m=big,
        stochastic=use_scen,
        has_binaries=has_bin,
        spec_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )
    out.to_spec()  # the strict ingress must accept our own output
    return out
