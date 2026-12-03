# ruff: noqa: N806
"""Reproducible multi-engine benchmark suite across eight problem families.

Families: production planning (LP), product mix (integer), assignment, job-shop scheduling (big-M),
workforce scheduling (integer covering), integer optimisation (knapsack / general integer),
routing (typed, OR-Tools Routing) and network flow (typed, OR-Tools MinCostFlow).

Generic families run every engine that can represent the model (HiGHS, SCIP, CP-SAT) through the
real adapters with one thread, an explicit time limit and the independent exact verification
(`milp_verify.check_incumbent`); typed families run their engine and verifier. Per run it records
compile, solve, verification and total time, status, verification verdict, objective, engine
version, configuration and the process peak working set after the run (a process-wide, monotone
number, not a per-run measurement). Runs feed `PerformanceHistory`; p50 is reported from 5
samples and p95 from 20 (so many cells have no p95: that is stated, not interpolated).

Usage (from ``backend/``)::

    .venv/Scripts/python.exe benchmarks/solver_fabric/bench_suite.py \
        --out benchmarks/solver_fabric/results/suite.json \
        --history benchmarks/solver_fabric/results/history.json

Numbers belong to one machine and these generated instances; they are not a general ranking and no
latency guarantee follows from them.
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import platform
import statistics
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parent / "solver_cpsat"))
import bench_cpsat as base  # noqa: E402
from tests.test_sf_milp import con, dvar, mul, spec, var  # noqa: E402

from qorvexa.solver_fabric.engine_registry import EngineRegistry  # noqa: E402
from qorvexa.solver_fabric.milp_verify import check_incumbent  # noqa: E402
from qorvexa.solver_fabric.performance_history import (  # noqa: E402
    MIN_SAMPLES,
    P95_MIN_SAMPLES,
    PerformanceHistory,
    RunRecord,
)
from qorvexa.solver_fabric.problem_features import analyze  # noqa: E402
from qorvexa.solver_fabric.typed_engines import (  # noqa: E402
    has_negative_residual_cycle,
    solve_min_cost_flow,
    solve_qp,
    solve_routing,
)
from qorvexa.solver_fabric.typed_problems import (  # noqa: E402
    FlowArc,
    MinCostFlowProblem,
    QuadraticProblem,
    RoutingProblem,
)
from qorvexa.solver_fabric.verifier import VerificationPolicy  # noqa: E402
from qorvexa.solver_fabric.worker_contract import (  # noqa: E402
    LoweredLPPayload,
    SolverOptions,
    WorkerRequest,
)

add = base.add
TIME_LIMIT = 10.0


# ------------------------------------------------------------------------------ generators
def production_planning_doc(products: int, resources: int, seed: int) -> str:
    """Continuous LP: maximise margin over capacity rows and demand caps."""
    ids = [f"P{k}" for k in range(products)]
    cons = [
        con(
            f"R{r}",
            add(*[mul(((r + 2) * (k + 3) + seed) % 7 + 1, var(ids[k])) for k in range(products)]),
            "<=",
            40 + 9 * r + seed,
        )
        for r in range(resources)
    ]
    obj = add(*[mul((k * 5 + seed * 3) % 11 + 4, var(ids[k])) for k in range(products)])
    return spec(
        [dvar(i, "continuous", 0, 25) for i in ids], obj, cons, problem_type="linear_programming"
    )


def product_mix_doc(products: int, resources: int, seed: int) -> str:
    """Integer product mix (whole units)."""
    ids = [f"M{k}" for k in range(products)]
    cons = [
        con(
            f"R{r}",
            add(*[mul(((r + 1) * (k + 2) + seed) % 6 + 1, var(ids[k])) for k in range(products)]),
            "<=",
            30 + 7 * r + seed,
        )
        for r in range(resources)
    ]
    obj = add(*[mul((k * 7 + seed * 2) % 13 + 5, var(ids[k])) for k in range(products)])
    return spec([dvar(i, "integer", 0, 12) for i in ids], obj, cons)


def job_shop_doc(jobs: int) -> str:
    """Two machines, each job visits machine 1 then 2; big-M disjunctions; minimise makespan."""
    p1 = [(i * 3) % 5 + 2 for i in range(jobs)]
    p2 = [(i * 2) % 4 + 2 for i in range(jobs)]
    horizon = sum(p1) + sum(p2)
    variables = [dvar(f"A{i}", "integer", 0, horizon) for i in range(jobs)]
    variables += [dvar(f"B{i}", "integer", 0, horizon) for i in range(jobs)]
    variables.append(dvar("CMAX", "integer", 0, horizon))
    cons = []
    for i in range(jobs):
        cons.append(con(f"F{i}", add(var(f"B{i}"), mul(-1, var(f"A{i}"))), ">=", p1[i]))
        cons.append(con(f"C{i}", add(var("CMAX"), mul(-1, var(f"B{i}"))), ">=", p2[i]))
    for i, j in itertools.combinations(range(jobs), 2):
        for tag, s, pp in (("A", "A", p1), ("B", "B", p2)):
            y = f"Y{tag}{i}_{j}"
            variables.append(dvar(y, "binary", None, None))
            cons.append(
                con(
                    f"{tag}1_{i}_{j}",
                    add(var(f"{s}{j}"), mul(-1, var(f"{s}{i}")), mul(-horizon, var(y))),
                    ">=",
                    pp[i] - horizon,
                )
            )
            cons.append(
                con(
                    f"{tag}2_{i}_{j}",
                    add(var(f"{s}{i}"), mul(-1, var(f"{s}{j}")), mul(horizon, var(y))),
                    ">=",
                    pp[j],
                )
            )
    return spec(variables, var("CMAX"), cons, "minimize")


def workforce_doc(days: int, shifts: int, seed: int) -> str:
    """Integer staffing: choose headcount per (shift pattern); cover each day's demand."""
    ids = [f"W{s}" for s in range(shifts)]
    cons = []
    for d in range(days):
        on = [s for s in range(shifts) if (s + d + seed) % 3 != 0]
        cons.append(con(f"D{d}", add(*[var(ids[s]) for s in on]), ">=", 6 + (d * 5 + seed) % 7))
    obj = add(*[mul(8 + (s * 3 + seed) % 5, var(ids[s])) for s in range(shifts)])
    return spec([dvar(i, "integer", 0, 12) for i in ids], obj, cons, "minimize")


def flow_problem(nodes: int, seed: int) -> MinCostFlowProblem:
    import random

    rng = random.Random(seed)  # noqa: S311
    arcs = []
    for u in range(nodes):
        for v in range(nodes):
            if u != v and rng.random() < 0.35:
                arcs.append(FlowArc(u, v, rng.randint(2, 12), rng.randint(1, 20)))
    for u in range(nodes - 1):  # a backbone so a feasible flow exists
        arcs.append(FlowArc(u, u + 1, 40, 25))
    supplies = [0] * nodes
    supplies[0], supplies[-1] = 9, -9
    return MinCostFlowProblem(nodes, tuple(supplies), tuple(arcs))


def routing_problem(customers: int, seed: int, vehicles: int = 1) -> RoutingProblem:
    import random

    rng = random.Random(seed)  # noqa: S311
    pts = [(rng.randint(0, 60), rng.randint(0, 60)) for _ in range(customers + 1)]
    d = tuple(tuple(abs(a[0] - b[0]) + abs(a[1] - b[1]) for b in pts) for a in pts)
    if vehicles == 1:
        return RoutingProblem(d, 1)
    demands = (0, *[rng.randint(1, 4) for _ in range(customers)])
    return RoutingProblem(d, vehicles, 0, demands, max(8, sum(demands) // vehicles + 3))


def qp_problem(n: int, m: int, seed: int) -> tuple[QuadraticProblem, float]:
    """Strictly convex equality-constrained QP and its optimum from the KKT system (numpy solve).

    minimize 1/2 x'Px + q'x  s.t.  A x = b.  P = M'M + I (positive definite), A has full row rank
    with probability one; the KKT matrix [[P, A'], [A, 0]] is then non-singular."""
    import numpy as np

    rng = np.random.default_rng(seed)
    mm = rng.normal(size=(n, n))
    pm = mm.T @ mm + np.eye(n)
    q = rng.normal(size=n)
    a = rng.normal(size=(m, n))
    b = rng.normal(size=m)
    kkt = np.block([[pm, a.T], [a, np.zeros((m, m))]])
    sol = np.linalg.solve(kkt, np.concatenate([-q, b]))
    x = sol[:n]
    opt = float(0.5 * x @ pm @ x + q @ x)
    prob = QuadraticProblem(
        P=tuple(tuple(float(v) for v in row) for row in pm),
        q=tuple(float(v) for v in q),
        A=tuple(tuple(float(v) for v in row) for row in a),
        lower=tuple(float(v) for v in b),
        upper=tuple(float(v) for v in b),
    )
    return prob, opt


def held_karp(p: RoutingProblem) -> int:
    """Exact TSP optimum by dynamic programming (single vehicle, n <= ~12): the oracle."""
    n = len(p.distance)
    cust = [i for i in range(n) if i != p.depot]
    k = len(cust)
    INF = 1 << 60
    dp = [[INF] * k for _ in range(1 << k)]
    for j in range(k):
        dp[1 << j][j] = p.distance[p.depot][cust[j]]
    for mask in range(1 << k):
        for j in range(k):
            if dp[mask][j] >= INF or not mask & (1 << j):
                continue
            for t in range(k):
                if not mask & (1 << t):
                    nm = mask | (1 << t)
                    dp[nm][t] = min(dp[nm][t], dp[mask][j] + p.distance[cust[j]][cust[t]])
    full = (1 << k) - 1
    return min(dp[full][j] + p.distance[cust[j]][p.depot] for j in range(k))


GENERIC: list[tuple[str, str, str]] = [
    *[
        (
            f"production-planning-{p}x{r}-s{s}",
            "PRODUCTION_PLANNING",
            production_planning_doc(p, r, s),
        )
        for p, r, s in [(8, 4, 1), (15, 6, 2), (30, 10, 3), (50, 14, 4), (80, 20, 5), (120, 25, 6)]
    ],
    *[
        (f"product-mix-{p}x{r}-s{s}", "PRODUCT_MIX", product_mix_doc(p, r, s))
        for p, r, s in [(6, 3, 1), (10, 4, 2), (14, 5, 3), (18, 6, 4), (22, 6, 5), (26, 7, 6)]
    ],
    *[(f"assignment-{n}", "ASSIGNMENT", base.assignment_doc(n)) for n in (6, 8, 10, 12, 14)],
    *[(f"gap-{j}x{m}", "ASSIGNMENT", base.gap_doc(j, m)) for j, m in [(12, 4), (16, 4), (20, 5)]],
    *[(f"job-shop-{n}jobs", "JOB_SHOP", job_shop_doc(n)) for n in (3, 4, 5, 6, 7)],
    *[
        (f"workforce-{d}d-{s}s-s{sd}", "WORKFORCE", workforce_doc(d, s, sd))
        for d, s, sd in [(7, 6, 1), (7, 8, 2), (14, 8, 3), (14, 10, 4), (21, 12, 5), (28, 12, 6)]
    ],
    *[
        (f"knapsack-{n}x{r}-s{s}", "INTEGER_OPTIMIZATION", base.knapsack_doc(n, r, s))
        for n, r, s in [(20, 1, 1), (30, 3, 2), (35, 6, 3), (25, 2, 4), (45, 8, 5)]
    ],
    *[
        (f"integer-{n}x{r}", "INTEGER_OPTIMIZATION", base.integer_doc(n, r))
        for n, r in [(15, 5), (30, 8), (20, 6), (25, 5)]
    ],
]


# ----------------------------------------------------------------------------------- running
def peak_mb() -> float | None:
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                ] + [
                    (n, ctypes.c_size_t)
                    for n in (
                        "WorkingSetSize",
                        "QuotaPeakPagedPoolUsage",
                        "QuotaPagedPoolUsage",
                        "QuotaPeakNonPagedPoolUsage",
                        "QuotaNonPagedPoolUsage",
                        "PagefileUsage",
                        "PeakPagefileUsage",
                    )
                ]

            c = Counters()
            c.cb = ctypes.sizeof(c)
            ctypes.windll.psapi.GetProcessMemoryInfo(
                ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(c), c.cb
            )
            return round(c.PeakWorkingSetSize / 2**20, 1)
        import resource

        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except Exception:
        return None


def run_generic(
    registry: EngineRegistry, engine: str, doc: str, reps: int
) -> dict[str, Any] | None:
    ir_feats = None
    compile_t, solve_t, verify_t, total_t = [], [], [], []
    last: dict[str, Any] = {}
    options = SolverOptions(time_limit_seconds=TIME_LIMIT, threads=1)
    adapter = registry.instance(engine)
    for _ in range(reps):
        t0 = time.perf_counter()
        model, ir = base.compile_doc(doc)
        compile_t.append(time.perf_counter() - t0)
        if ir_feats is None:
            ir_feats = analyze(ir)
            spec_ = registry.spec(engine)
            if ir_feats.kind not in spec_.kinds or (spec_.supports and spec_.supports(ir)):
                return None  # the engine cannot represent this model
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
        v = 0.0
        verified = False
        objective = None
        if resp.primal_solution is not None:
            t0 = time.perf_counter()
            inc = check_incumbent(model, resp.primal_solution, VerificationPolicy())
            verified = inc.feasible
            v = time.perf_counter() - t0
        verify_t.append(v)
        total_t.append(compile_t[-1] + solve_t[-1] + v)
        last = {
            "status": f"{resp.status.value}/{resp.termination.value}",
            "verified": verified,
            "objective": resp.objective_value,
        }
        objective = resp.objective_value
        del objective
        if resp.termination.value == "TIME_LIMIT":
            break
    return {
        "reps": len(solve_t),
        "compile_ms": base.ms(statistics.median(compile_t)),
        "solve_ms": base.ms(statistics.median(solve_t)),
        "verify_ms": base.ms(statistics.median(verify_t)),
        "total_ms": base.ms(statistics.median(total_t)),
        "peak_working_set_mb": peak_mb(),
        **last,
        "_family_features": ir_feats,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--history", type=Path, required=True)
    ap.add_argument("--reps", type=int, default=3)
    args = ap.parse_args()
    registry = EngineRegistry.default()
    versions = {n: registry.spec(n).version() or "n/a" for n in registry.names()}
    history = PerformanceHistory()
    rows: list[dict[str, Any]] = []
    for name, family, doc in GENERIC:
        row: dict[str, Any] = {"instance": name, "family": family, "engines": {}}
        for engine in ("HiGHS", "SCIP", "CP-SAT"):
            if not registry.spec(engine).available:
                continue
            r = run_generic(registry, engine, doc, args.reps)
            if r is None:
                row["engines"][engine] = {"unsupported": True}
                continue
            feats = r.pop("_family_features")
            row.setdefault("structure", feats.family)
            row.setdefault("variables", feats.profile.num_variables)
            row.setdefault("constraints", feats.profile.num_rows)
            row.setdefault("binary", feats.profile.num_binary)
            row.setdefault("integer", feats.profile.num_integer)
            row["engines"][engine] = r
            for _ in range(r["reps"]):
                history.add(
                    RunRecord(
                        feats.family,
                        engine,
                        name,
                        r["solve_ms"],
                        r["total_ms"],
                        bool(r["verified"]),
                        r["status"],
                        r["objective"],
                        {engine: versions[engine]},
                        {"threads": 1, "time_limit_s": TIME_LIMIT},
                    )
                )
        print(
            f"{name:28s} "
            + "  ".join(
                f"{e}:{v['solve_ms']:.1f}ms" for e, v in row["engines"].items() if "solve_ms" in v
            ),
            flush=True,
        )
        rows.append(row)

    typed: list[dict[str, Any]] = []
    for seed, nodes in enumerate((6, 8, 10, 14, 20, 30), start=1):
        p = flow_problem(nodes, seed)
        ts = []
        for _ in range(args.reps):
            t0 = time.perf_counter()
            res = solve_min_cost_flow(p)
            ts.append(time.perf_counter() - t0)
        typed.append(
            {
                "family": "NETWORK_FLOW",
                "instance": f"flow-{nodes}n-{len(p.arcs)}arcs",
                "engine": res.engine,
                "solve_ms": base.ms(statistics.median(ts)),
                "status": res.solver_status,
                "verification": res.verification.value,
                "objective": res.objective,
                "certified_optimal": res.independently_certified_optimal,
                "residual_negative_cycle": (
                    has_negative_residual_cycle(p, res.solution) if res.solution else None
                ),
                "peak_working_set_mb": peak_mb(),
            }
        )
        print(typed[-1]["instance"], typed[-1]["solve_ms"], typed[-1]["verification"], flush=True)
    for seed, (cust, veh, improve) in enumerate(
        [
            (6, 1, 0.0),
            (8, 1, 0.0),
            (10, 1, 0.3),
            (11, 1, 0.3),
            (12, 1, 0.5),
            (20, 3, 0.5),
            (30, 4, 0.5),
        ],
        start=1,
    ):
        p = routing_problem(cust, seed, veh)
        ts = []
        for _ in range(args.reps):
            t0 = time.perf_counter()
            res = solve_routing(p, improve)
            ts.append(time.perf_counter() - t0)
        opt = held_karp(p) if veh == 1 else None
        gap = (
            None
            if opt is None or res.objective is None
            else round(100.0 * (res.objective - opt) / max(opt, 1), 3)
        )
        typed.append(
            {
                "family": "ROUTING",
                "instance": f"routing-{cust}c-{veh}v",
                "engine": res.engine,
                "improve_seconds": improve,
                "solve_ms": base.ms(statistics.median(ts)),
                "status": res.solver_status,
                "verification": res.verification.value,
                "objective": res.objective,
                "exact_optimum_held_karp": opt,
                "gap_to_optimum_percent": gap,
                "certified_optimal": res.independently_certified_optimal,
                "peak_working_set_mb": peak_mb(),
            }
        )
        print(
            typed[-1]["instance"], typed[-1]["solve_ms"], typed[-1]["verification"], gap, flush=True
        )

    for seed, (n, m) in enumerate([(4, 1), (8, 3), (12, 4), (20, 6), (30, 10), (40, 12)], start=1):
        qp, opt = qp_problem(n, m, seed)
        ts = []
        for _ in range(args.reps):
            t0 = time.perf_counter()
            res = solve_qp(qp)
            ts.append(time.perf_counter() - t0)
        rel = None if res.objective is None else abs(res.objective - opt) / max(1.0, abs(opt))
        typed.append(
            {
                "family": "CONVEX_QP",
                "instance": f"qp-{n}x-{m}eq",
                "engine": res.engine,
                "solve_ms": base.ms(statistics.median(ts)),
                "status": res.solver_status,
                "verification": res.verification.value,
                "objective": res.objective,
                "kkt_closed_form_optimum": opt,
                "relative_objective_error": rel,
                "certified_optimal": res.independently_certified_optimal,
                "peak_working_set_mb": peak_mb(),
            }
        )
        print(
            typed[-1]["instance"], typed[-1]["solve_ms"], typed[-1]["verification"], rel, flush=True
        )

    summary: dict[str, Any] = {}
    for fam in sorted({r.family for r in history.records}):
        for eng in sorted({r.engine for r in history.records if r.family == fam}):
            st = history.stats(fam, eng)
            summary.setdefault(fam, {})[eng] = {
                "runs": st.runs,
                "verified_runs": st.verified_runs,
                "success_rate": round(st.success_rate, 3),
                "p50_ms": None if st.p50_ms is None else round(st.p50_ms, 2),
                "p95_ms": None if st.p95_ms is None else round(st.p95_ms, 2),
            }
    doc = {
        "machine": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
        },
        "versions": versions,
        "configuration": {
            "threads": 1,
            "time_limit_seconds": TIME_LIMIT,
            "reps": args.reps,
            "min_samples_p50": MIN_SAMPLES,
            "min_samples_p95": P95_MIN_SAMPLES,
            "memory": "process peak working set after the run (process-wide, monotone)",
        },
        "generic_instances": rows,
        "typed_instances": typed,
        "history_summary_by_structure": summary,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(doc, indent=1, default=str), encoding="utf-8")
    history.save(args.history)
    print(f"wrote {args.out} and {args.history}")


if __name__ == "__main__":
    main()
