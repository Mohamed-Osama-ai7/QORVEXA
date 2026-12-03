"""HiGHS vs CP-SAT on integer models both engines can represent exactly.

Stages are timed separately for each (instance, engine): compile (spec -> exact model -> IR), solve
(the adapter call, in process, one thread), independent incumbent verification
(``milp_verify.check_incumbent``), and the end-to-end orchestrator run that also reports the
verified objective and statuses. A run that hits the time limit is not repeated.

Usage (from ``backend/``)::

    .venv/Scripts/python.exe benchmarks/solver_cpsat/bench_cpsat.py \
        --out benchmarks/solver_cpsat/results/cpsat.json

The numbers belong to one machine, one OR-Tools and one HiGHS version, one thread each and these
generated instances. They compare the two engines on these models only; they are not a statement
that either engine is faster in general.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import time
from importlib import metadata
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.test_sf_milp import con, dvar, lit, mul, spec, var

from qorvexa.solver_fabric import LPOrchestrator
from qorvexa.solver_fabric.canonical_lp import lower_ranged_lp
from qorvexa.solver_fabric.cpsat_adapter import CpSatAdapter
from qorvexa.solver_fabric.encoding_a import build_model_from_derived
from qorvexa.solver_fabric.highs_adapter import HighsAdapter
from qorvexa.solver_fabric.lp_intake import derive_problem_forms
from qorvexa.solver_fabric.milp_verify import check_incumbent
from qorvexa.solver_fabric.orchestrator import OrchestratorConfig
from qorvexa.solver_fabric.raw_ingress import parse_problem_spec_json
from qorvexa.solver_fabric.solver_router import (
    RoutingAdapter,
    RoutingPolicy,
    SolverPreference,
    profile_model,
    select_engine,
)
from qorvexa.solver_fabric.verifier import VerificationPolicy
from qorvexa.solver_fabric.worker_contract import (
    LoweredLPPayload,
    SolverOptions,
    WorkerRequest,
)

TIME_LIMIT = 20.0


def add(*terms: Any) -> dict[str, Any]:
    """Balanced sum: the raw-ingress nesting limit (64) rules out a left-leaning chain."""
    if len(terms) == 1:
        return dict(terms[0])
    mid = len(terms) // 2
    return {
        "type": "binary_op",
        "operator": "add",
        "left": add(*terms[:mid]),
        "right": add(*terms[mid:]),
    }


def knapsack_doc(n: int, rows: int, seed: int) -> str:
    ids = [f"X{k}" for k in range(n)]
    cons = [
        con(
            f"R{i}",
            add(*[mul((i * 7 + k * 13 + seed) % 17 + 1, var(ids[k])) for k in range(n)]),
            "<=",
            (n * 3) // 2 + i,
        )
        for i in range(rows)
    ]
    value = [mul((k * 11 + seed * 5) % 19 + 3, var(ids[k])) for k in range(n)]
    return spec([dvar(i, "binary", None, None) for i in ids], add(*value), cons)


def assignment_doc(n: int) -> str:
    """n jobs to n machines (binary, 0/1 cardinality rows), minimize cost."""
    ids = [[f"A{i}_{j}" for j in range(n)] for i in range(n)]
    cost = [[(i * 7 + j * 11 + i * j) % 23 + 1 for j in range(n)] for i in range(n)]
    cons = [con(f"J{i}", add(*[var(ids[i][j]) for j in range(n)]), "==", 1) for i in range(n)]
    cons += [con(f"M{j}", add(*[var(ids[i][j]) for i in range(n)]), "==", 1) for j in range(n)]
    obj = add(*[mul(cost[i][j], var(ids[i][j])) for i in range(n) for j in range(n)])
    return spec([dvar(x, "binary", None, None) for r in ids for x in r], obj, cons, "minimize")


def gap_doc(jobs: int, machines: int) -> str:
    """Generalised assignment: each job on exactly one machine, machine capacity rows."""
    ids = [[f"G{i}_{j}" for j in range(machines)] for i in range(jobs)]
    cons = [
        con(f"J{i}", add(*[var(ids[i][j]) for j in range(machines)]), "==", 1) for i in range(jobs)
    ]
    for j in range(machines):
        w = [(i * 5 + j * 3) % 9 + 3 for i in range(jobs)]
        cap = (sum(w) * 2) // machines // 2 + 6
        cons.append(con(f"C{j}", add(*[mul(w[i], var(ids[i][j])) for i in range(jobs)]), "<=", cap))
    cost = [[(i * 7 + j * 13) % 17 + 2 for j in range(machines)] for i in range(jobs)]
    obj = add(*[mul(cost[i][j], var(ids[i][j])) for i in range(jobs) for j in range(machines)])
    return spec([dvar(x, "binary", None, None) for r in ids for x in r], obj, cons, "minimize")


def scheduling_doc(n: int) -> str:
    """Single machine, weighted completion time, disjunctive big-M with integer start times."""
    p = [(i * 3) % 7 + 2 for i in range(n)]
    w = [(i * 5) % 6 + 1 for i in range(n)]
    horizon = sum(p)
    s = [f"S{i}" for i in range(n)]
    variables = [dvar(x, "integer", 0, horizon) for x in s]
    cons = []
    for i in range(n):
        for j in range(i + 1, n):
            y = f"Y{i}_{j}"
            variables.append(dvar(y, "binary", None, None))
            # y=1: i before j : s_j >= s_i + p_i ; y=0: j before i : s_i >= s_j + p_j
            cons.append(
                con(
                    f"A{i}_{j}",
                    add(var(s[j]), mul(-1, var(s[i])), mul(-horizon, var(y))),
                    ">=",
                    p[i] - horizon,
                )
            )
            cons.append(
                con(
                    f"B{i}_{j}",
                    add(var(s[i]), mul(-1, var(s[j])), mul(horizon, var(y))),
                    ">=",
                    p[j],
                )
            )
    obj = add(*[mul(w[i], var(s[i])) for i in range(n)], lit(sum(w[i] * p[i] for i in range(n))))
    return spec(variables, obj, cons, "minimize")


def integer_doc(n: int, rows: int) -> str:
    ids = [f"Z{k}" for k in range(n)]
    cons = [
        con(
            f"R{i}",
            add(*[mul(((i + 2) * (k + 3)) % 11 + 1, var(ids[k])) for k in range(n)]),
            "<=",
            4 * n + 3 * i,
        )
        for i in range(rows)
    ]
    obj = add(*[mul((k * 13) % 17 + 4, var(ids[k])) for k in range(n)])
    return spec([dvar(i, "integer", 0, 9) for i in ids], obj, cons)


def fractional_doc(n: int) -> str:
    ids = [f"F{k}" for k in range(n)]
    coef = [0.25, 0.5, 1.5, 0.75, 2.25]
    cons = [
        con(
            f"R{i}",
            add(*[mul(coef[(i + k) % 5], var(ids[k])) for k in range(n)]),
            "<=",
            float(n) + 0.25 * i,
        )
        for i in range(4)
    ]
    obj = add(*[mul(coef[(k * 2) % 5] + 0.25, var(ids[k])) for k in range(n)], lit(-3.5))
    return spec([dvar(i, "integer", 0, 6) for i in ids], obj, cons)


INSTANCES: list[tuple[str, str]] = [
    *[
        (f"knapsack-{n}x{r}-s{sd}", knapsack_doc(n, r, sd))
        for n, r, sd in [(20, 1, 1), (30, 3, 2), (40, 12, 0), (35, 6, 3), (25, 2, 4), (45, 8, 5)]
    ],
    ("assignment-10x10", assignment_doc(10)),
    ("assignment-14x14", assignment_doc(14)),
    *[(f"gap-{j}jobs-{m}machines", gap_doc(j, m)) for j, m in [(12, 4), (20, 5), (16, 4), (24, 6)]],
    *[(f"scheduling-{n}jobs-bigM", scheduling_doc(n)) for n in (4, 5, 6, 7, 8, 9)],
    *[
        (f"integer-{n}x{r}", integer_doc(n, r))
        for n, r in [(15, 5), (30, 8), (20, 6), (25, 5), (40, 10)]
    ],
    ("fractional-12x4", fractional_doc(12)),
    ("fractional-16x4", fractional_doc(16)),
]


def ms(x: float) -> float:
    return round(x * 1000.0, 3)


def compile_doc(doc: str) -> tuple[Any, Any]:
    spec_ = parse_problem_spec_json(doc)
    model = build_model_from_derived(derive_problem_forms(spec_))
    ir, _ = lower_ranged_lp(model)
    return model, ir


def run_engine(doc: str, engine: str, reps: int) -> dict[str, Any]:
    options = SolverOptions(time_limit_seconds=TIME_LIMIT, threads=1)
    adapter: Any = CpSatAdapter() if engine == "CP-SAT" else HighsAdapter(in_process=True)
    pref = SolverPreference.CPSAT if engine == "CP-SAT" else SolverPreference.HIGHS
    routed = RoutingAdapter(HighsAdapter(in_process=True), CpSatAdapter(), RoutingPolicy(pref))
    compile_t, solve_t, verify_t, total_t = [], [], [], []
    last: dict[str, Any] = {}
    for _ in range(reps):
        t0 = time.perf_counter()
        model, ir = compile_doc(doc)
        compile_t.append(time.perf_counter() - t0)
        req = WorkerRequest(
            request_id="bench",
            model_sha256=model.model_sha256,
            ir_sha256=ir.ir_sha256,
            compiler_version="bench",
            problem=LoweredLPPayload.from_lowered(ir),
            options=options,
        )
        t0 = time.perf_counter()
        resp = adapter.solve(req)
        solve_t.append(time.perf_counter() - t0)
        v_time = 0.0
        if resp.primal_solution is not None:
            t0 = time.perf_counter()
            check_incumbent(model, resp.primal_solution, VerificationPolicy())
            v_time = time.perf_counter() - t0
        verify_t.append(v_time)
        t0 = time.perf_counter()
        out = LPOrchestrator(routed, OrchestratorConfig(solver_options=options)).solve_json(
            doc, job_id="bench"
        )
        total_t.append(time.perf_counter() - t0)
        res = out.result
        md = dict(res.metadata) if res is not None else {}
        last = {
            "raw_solver_status": resp.raw_solver_status,
            "termination": resp.termination.value,
            "milp_status": md.get("milp_status"),
            "incumbent_verification": md.get("incumbent_verification"),
            "verified_objective": res.objective_value if res is not None else None,
            "outcome": res.outcome.value if res is not None else None,
            "engine_used": md.get("solver_name"),
        }
        if resp.termination.value == "TIME_LIMIT":
            break
    return {
        "reps": len(solve_t),
        "compile_ms": ms(statistics.median(compile_t)),
        "solve_ms": ms(statistics.median(solve_t)),
        "verify_ms": ms(statistics.median(verify_t)),
        "end_to_end_ms": ms(statistics.median(total_t)),
        "stages_sum_ms": ms(
            statistics.median(compile_t) + statistics.median(solve_t) + statistics.median(verify_t)
        ),
        **last,
    }


def write_evidence(rows: list[dict[str, Any]], path: Path, doc: dict[str, Any]) -> None:
    """Per-family routing evidence: how often and by how much each engine was faster.

    An instance counts for an engine only if its median solve time is at least FASTER_MARGIN
    better; a run that hit the time limit counts as slower. Used by ``solver_router``."""
    from qorvexa.solver_fabric.solver_router import FASTER_MARGIN

    fams: dict[str, dict[str, Any]] = {}
    for r in rows:
        h, c = r["HiGHS"], r["CP-SAT"]
        f = fams.setdefault(r["family"], {"ratios": [], "cpsat_faster": 0, "highs_faster": 0})
        ratio = max(h["solve_ms"], 1e-3) / max(c["solve_ms"], 1e-3)
        f["ratios"].append(ratio)
        if ratio >= FASTER_MARGIN:
            f["cpsat_faster"] += 1
        elif ratio <= 1.0 / FASTER_MARGIN:
            f["highs_faster"] += 1
    out = {
        fam: {
            "samples": len(v["ratios"]),
            "cpsat_faster": v["cpsat_faster"],
            "highs_faster": v["highs_faster"],
            "median_speedup_cpsat": round(statistics.median(v["ratios"]), 3),
            "ratio_min": round(min(v["ratios"]), 3),
            "ratio_max": round(max(v["ratios"]), 3),
        }
        for fam, v in sorted(fams.items())
    }
    payload = {
        "source": "benchmarks/solver_cpsat/bench_cpsat.py",
        "versions": doc["versions"],
        "machine": doc["machine"],
        "configuration": doc["configuration"],
        "faster_margin": FASTER_MARGIN,
        "families": out,
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {path}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--write-evidence", type=Path, default=None)
    args = ap.parse_args()
    router = RoutingAdapter(HighsAdapter(in_process=True), CpSatAdapter())
    rows = []
    for name, doc in INSTANCES:
        _, ir = compile_doc(doc)
        prof = profile_model(ir)
        entry: dict[str, Any] = {
            "instance": name,
            "variables": prof.num_variables,
            "constraints": prof.num_rows,
            "binary": prof.num_binary,
            "integer": prof.num_integer,
            "structure": prof.structure.value,
            "family": prof.structure.value,
            "auto_route": None,
        }
        d = select_engine(ir, RoutingPolicy(), router._capabilities_by_engine())
        entry["auto_route"] = f"{d.engine} ({d.reason})"
        for engine in ("HiGHS", "CP-SAT"):
            entry[engine] = run_engine(doc, engine, args.reps)
        print(
            f"{name:26s} HiGHS {entry['HiGHS']['solve_ms']:>10.1f} ms "
            f"{entry['HiGHS']['verified_objective']}  | "
            f"CP-SAT {entry['CP-SAT']['solve_ms']:>10.1f} ms "
            f"{entry['CP-SAT']['verified_objective']}  auto={entry['auto_route']}",
            flush=True,
        )
        rows.append(entry)
    doc = {
        "machine": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
        },
        "versions": {
            "highspy": metadata.version("highspy"),
            "ortools": metadata.version("ortools"),
        },
        "configuration": {
            "threads": 1,
            "time_limit_seconds": TIME_LIMIT,
            "mip_relative_gap": SolverOptions().mip_relative_gap,
            "mip_absolute_gap": SolverOptions().mip_absolute_gap,
            "presolve": True,
            "highs_mode": "in-process",
            "cpsat_mode": "in-process",
        },
        "instances": rows,
    }
    if args.write_evidence is not None:
        write_evidence(rows, args.write_evidence, doc)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
