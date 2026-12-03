"""Seeded SYNTHETIC lot-sizing instances for tests and benchmarks (labelled; not factory data).

Numbers are generated as integers or short decimals so the formulation stays exact. Capacity is set
from the demand's machine-time requirement times a tightness factor, so instances range from loose
to tight without being trivially infeasible.
"""

from __future__ import annotations

import random
from decimal import Decimal
from typing import Any

from qorvexa.industrial.lot_sizing.model import LotSizingProblem, Provenance, build_problem


def generate(
    seed: int,
    products: int,
    machines: int,
    periods: int,
    *,
    tightness: str = "1.4",
    setups: bool = True,
    energy_peak: bool = False,
    maintenance: bool = False,
    labor: bool = False,
    storage: bool = False,
    end_backlog_allowed: bool = False,
    scenarios: int = 0,
    routes_per_product: int = 2,
) -> LotSizingProblem:
    rng = random.Random(seed)  # noqa: S311 - seeded synthetic data, not security
    pids = [f"P{i + 1}" for i in range(products)]
    mids = [f"M{j + 1}" for j in range(machines)]
    demand = {p: [rng.randint(0, 40) for _ in range(periods)] for p in pids}
    routes: list[dict[str, Any]] = []
    for i, p in enumerate(pids):
        chosen = sorted(
            {mids[(i + k) % machines] for k in range(min(routes_per_product, machines))}
        )
        for m in chosen:
            routes.append(
                {
                    "product": p,
                    "machine": m,
                    "process_time": Decimal(rng.randint(5, 20)) / 10,
                    "setup_time": Decimal(rng.randint(2, 12)) if setups else 0,
                    "unit_cost": rng.randint(4, 15),
                    "setup_cost": rng.randint(50, 300) if setups else 0,
                    "energy_per_unit": Decimal(rng.randint(5, 30)) / 10,
                    "labor_per_unit": Decimal(rng.randint(2, 8)) / 10 if labor else 0,
                }
            )
    # machine time needed if every product used its first route, spread over machines
    need = 0.0
    for p in pids:
        first = next(r for r in routes if r["product"] == p)
        need += float(first["process_time"]) * sum(demand[p])
    per_period = need / max(1, machines * periods)
    cap = Decimal(str(round(per_period * float(tightness) + (12 if setups else 0), 1)))
    machines_doc = [{"id": m, "capacity": [cap] * periods} for m in mids]
    price = [Decimal("0.12")] * periods
    if energy_peak:
        for t in range(periods):
            if t % 3 == 1:
                price[t] = Decimal("0.45")
    windows = []
    if maintenance:
        windows = [
            {
                "machine": mids[k % machines],
                "period": 1 + (2 * k + 1) % periods,
                "available_fraction": "0.25",
            }
            for k in range(max(1, machines // 2))
        ]
    prods = [
        {
            "id": p,
            "holding_cost": Decimal(rng.randint(1, 6)) / 2,
            "backlog_cost": rng.randint(15, 40),
            "initial_inventory": rng.randint(0, 15),
            "storage_per_unit": 1,
        }
        for p in pids
    ]
    scen = []
    if scenarios:
        probs = [Decimal(1) / scenarios] * scenarios
        probs = [Decimal(str(round(float(x), 4))) for x in probs]
        probs[-1] = Decimal(1) - sum(probs[:-1])
        for k in range(scenarios):
            factor = 0.6 + 0.8 * k / max(1, scenarios - 1)
            scen.append(
                {
                    "id": f"S{k + 1}",
                    "probability": probs[k],
                    "demand": {
                        p: [max(0, round(d * factor + rng.randint(-3, 3))) for d in demand[p]]
                        for p in pids
                    },
                }
            )
    total_cap = float(cap) * periods
    return build_problem(
        problem_id=f"SYN-{seed}-{products}x{machines}x{periods}",
        periods=periods,
        products=prods,
        machines=machines_doc,
        routes=routes,
        demand=demand,
        energy_price=price,
        provenance=Provenance.SYNTHETIC,
        storage_capacity=[Decimal(str(round(total_cap)))] * periods if storage else None,
        labor_capacity=[Decimal(str(round(need / periods * 0.6 + 5, 1)))] * periods
        if labor
        else None,
        maintenance=windows,
        end_backlog_allowed=end_backlog_allowed or bool(scenarios),
        scenarios=scen,
    )
