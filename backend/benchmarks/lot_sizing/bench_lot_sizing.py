"""Lot-sizing benchmark (Phase 3). SYNTHETIC, seeded instances; every plan independently verified.

Families (>= 5 instances each):
  CLSP_SETUP_TIMES   multi-product multi-machine with setup costs and setup times
  ENERGY_TOU         time-of-use energy tariff (peak every third period)
  MAINTENANCE_LABOR  maintenance windows plus a labor-hours limit and storage limit
  STOCHASTIC_DEMAND  two-stage stochastic demand: RP, EV, EEV, WS, VSS, EVPI

Deterministic instances run on every installed engine that can represent them (explicit engine
preference, one engine per run, 1 thread, same time limit) so the comparison is like for like. Each
run records the engine, status, solver objective, the independently recomputed cost, whether the
plan
verified, and wall time; engines that cannot represent the model are recorded as rejected.

    python benchmarks/lot_sizing/bench_lot_sizing.py --out
    benchmarks/lot_sizing/results/lot_sizing.json
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import time
from pathlib import Path
from typing import Any

from qorvexa.industrial.lot_sizing.formulation import formulate
from qorvexa.industrial.lot_sizing.methods import select_method
from qorvexa.industrial.lot_sizing.solve import PlanStatus, default_orchestrator, solve_lot_sizing
from qorvexa.industrial.lot_sizing.stochastic import analyze_value_of_stochastic_solution
from qorvexa.industrial.lot_sizing.synthetic import generate
from qorvexa.solver_fabric.engine_registry import EngineRegistry, ProblemKind

DEADLINE = 60.0

FAMILIES: dict[str, list[tuple[int, int, int, int, dict[str, Any]]]] = {
    "CLSP_SETUP_TIMES": [
        (101, 3, 2, 4, {}),
        (102, 4, 2, 6, {}),
        (103, 5, 3, 6, {}),
        (104, 6, 3, 8, {}),
        (105, 8, 4, 8, {"tightness": "1.25"}),
        (106, 10, 4, 10, {"tightness": "1.25"}),
    ],
    "ENERGY_TOU": [
        (201, 3, 2, 6, {"energy_peak": True}),
        (202, 4, 2, 9, {"energy_peak": True}),
        (203, 5, 3, 9, {"energy_peak": True}),
        (204, 6, 3, 12, {"energy_peak": True}),
        (205, 8, 4, 12, {"energy_peak": True}),
    ],
    "MAINTENANCE_LABOR": [
        (301, 3, 2, 5, {"maintenance": True, "labor": True, "storage": True}),
        (302, 4, 2, 6, {"maintenance": True, "labor": True, "storage": True}),
        (303, 5, 3, 6, {"maintenance": True, "labor": True, "storage": True}),
        (304, 6, 3, 8, {"maintenance": True, "labor": True, "storage": True}),
        (305, 8, 4, 8, {"maintenance": True, "labor": True, "storage": True}),
    ],
    "STOCHASTIC_DEMAND": [
        (401, 2, 1, 4, {"scenarios": 3}),
        (402, 3, 2, 4, {"scenarios": 3}),
        (403, 3, 2, 6, {"scenarios": 5}),
        (404, 4, 2, 6, {"scenarios": 5}),
        (405, 5, 3, 6, {"scenarios": 7}),
    ],
}


def run_deterministic(
    engines: list[str], fam: str, case: tuple[int, int, int, int, dict[str, Any]]
) -> dict[str, Any]:
    seed, p, m, t, kw = case
    prob = generate(seed, p, m, t, **kw)
    form = formulate(prob)
    row: dict[str, Any] = {
        "family": fam,
        "instance": prob.problem_id,
        "products": p,
        "machines": m,
        "periods": t,
        "variables": len(form.variables),
        "binaries": sum(1 for k in form.variables.values() if k.kind.value == "y"),
        "method": select_method(prob).method,
        "engines": {},
    }
    for eng in engines:
        t0 = time.perf_counter()
        r = solve_lot_sizing(prob, orchestrator=default_orchestrator(eng, DEADLINE))
        wall = time.perf_counter() - t0
        if r.engine is None and r.engine_candidates == ():
            row["engines"][eng] = {"rejected": dict(r.rejected_engines).get(eng, r.notes)}
            continue
        row["engines"][eng] = {
            "status": r.status,
            "wall_ms": round(1000 * wall, 2),
            "solver_outcome": r.solver_outcome,
            "optimality": r.optimality,
            "solver_objective": r.solver_objective,
            "verified_cost": None if r.verified_cost is None else float(r.verified_cost),
            "verified": r.status == PlanStatus.VERIFIED_PLAN,
            "max_violation": None
            if r.verification is None
            else float(r.verification.max_violation),
        }
    return row


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--out", type=Path, default=Path("benchmarks/lot_sizing/results/lot_sizing.json")
    )
    args = ap.parse_args()
    reg = EngineRegistry.default()
    engines = [s.name for s in reg.available(ProblemKind.MILP)]
    rows: list[dict[str, Any]] = []
    for fam in ("CLSP_SETUP_TIMES", "ENERGY_TOU", "MAINTENANCE_LABOR"):
        for case in FAMILIES[fam]:
            rows.append(run_deterministic(engines, fam, case))
            e = rows[-1]["engines"]
            print(
                rows[-1]["instance"],
                {
                    k: (v.get("wall_ms"), v.get("verified_cost")) if "status" in v else "rejected"
                    for k, v in e.items()
                },
                flush=True,
            )
    stoch: list[dict[str, Any]] = []
    for seed, p, m, t, kw in FAMILIES["STOCHASTIC_DEMAND"]:
        prob = generate(seed, p, m, t, **kw)
        t0 = time.perf_counter()
        a = analyze_value_of_stochastic_solution(prob)
        wall = time.perf_counter() - t0
        stoch.append(
            {
                "family": "STOCHASTIC_DEMAND",
                "instance": prob.problem_id,
                "scenarios": len(prob.scenarios),
                "de_variables": len(a.recourse.formulation.variables)
                if a.recourse.formulation
                else None,
                "engine": a.recourse.engine,
                "wall_ms_all_solves": round(1000 * wall, 2),
                "RP": float(a.rp),
                "EV": float(a.ev),
                "EEV": float(a.eev),
                "WS": float(a.ws),
                "VSS": float(a.vss),
                "EVPI": float(a.evpi),
                "VSS_percent_of_RP": round(100 * float(a.vss) / max(1.0, float(a.rp)), 3),
                "relations_hold": a.relations_hold,
            }
        )
        print(
            stoch[-1]["instance"],
            stoch[-1]["VSS"],
            stoch[-1]["EVPI"],
            stoch[-1]["relations_hold"],
            flush=True,
        )
    walls: dict[str, dict[str, list[float]]] = {}
    for r in rows:
        for e, v in r["engines"].items():
            if v.get("verified"):
                walls.setdefault(r["family"], {}).setdefault(e, []).append(v["wall_ms"])
    summary = {
        f: {
            e: {"verified_runs": len(w), "p50_ms": round(statistics.median(w), 2)}
            for e, w in d.items()
        }
        for f, d in walls.items()
    }
    doc = {
        "data": "SYNTHETIC (qorvexa.industrial.lot_sizing.synthetic, seeded); not factory data",
        "machine": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
        },
        "versions": {s.name: s.version() for s in reg.available(ProblemKind.MILP)},
        "configuration": {
            "threads": 1,
            "deadline_seconds": DEADLINE,
            "mip_relative_gap": 1e-4,
            "reps": 1,
            "timing": "wall time of the whole pipeline (formulate, ingress, solve, both "
            "verifications)",
        },
        "deterministic": rows,
        "stochastic": stoch,
        "summary_p50_by_family": summary,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(doc, indent=1, default=str), encoding="utf-8")
    print("wrote", args.out)


if __name__ == "__main__":
    main()
