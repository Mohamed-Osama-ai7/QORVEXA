"""MILP performance breakdown.

Stages timed separately: compile, direct HiGHS, spawn-per-job, warm pool, verification, end to end.

Usage (from ``backend/``)::

    .venv/Scripts/python.exe benchmarks/solver_milp/bench_milp.py \
        --out benchmarks/solver_milp/results/milp.json

Workloads reuse the deterministic generators of ``tests/test_sf_milp.py`` (imported from the tests
directory, no copy): ``small`` = 20-item binary knapsack, ``hard`` = 40 binaries, 12 knapsack rows
(about 1 s and 99 branch-and-bound nodes on the reference machine). Each stage is timed separately
(median and min-max over ``--reps`` repetitions of the same inputs); the pool is warm (startup is
reported once). Numbers are for one machine and are not a general performance claim.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
from qorvexa.solver_fabric import LPOrchestrator
from qorvexa.solver_fabric.canonical_lp import lower_ranged_lp
from qorvexa.solver_fabric.encoding_a import build_model_from_derived
from qorvexa.solver_fabric.highs_adapter import HighsAdapter, solve_with_highs
from qorvexa.solver_fabric.lp_intake import derive_problem_forms
from qorvexa.solver_fabric.milp_verify import check_incumbent
from qorvexa.solver_fabric.pool import PoolConfig, SolverPool
from qorvexa.solver_fabric.raw_ingress import parse_problem_spec_json
from qorvexa.solver_fabric.verifier import VerificationPolicy, verify_lowering
from qorvexa.solver_fabric.worker_contract import (
    LoweredLPPayload,
    SolverOptions,
    WorkerRequest,
)
from test_sf_milp import add, con, dvar, knapsack, mul, spec, var


def hard_doc() -> str:
    n = 40
    ids = [f"X{k}" for k in range(n)]
    cons = [
        con(
            f"R{i}",
            add(*[mul((i * 7 + k * 13) % 17 + 1, var(ids[k])) for k in range(n)]),
            "<=",
            60 + i,
        )
        for i in range(12)
    ]
    return spec(
        [dvar(i, "binary", None, None) for i in ids],
        add(*[mul((k * 11) % 19 + 1, var(ids[k])) for k in range(n)]),
        cons,
    )


def timed(fn: Any, reps: int) -> tuple[list[float], Any]:
    out, last = [], None
    for _ in range(reps):
        t = time.perf_counter()
        last = fn()
        out.append(time.perf_counter() - t)
    return out, last


def stat(xs: list[float]) -> dict[str, float]:
    return {
        "median_ms": statistics.median(xs) * 1000,
        "min_ms": min(xs) * 1000,
        "max_ms": max(xs) * 1000,
    }


def build_request(doc: str) -> tuple[Any, WorkerRequest]:
    spec_obj = parse_problem_spec_json(doc)
    model = build_model_from_derived(derive_problem_forms(spec_obj))
    ir, report = lower_ranged_lp(model)
    if not verify_lowering(model, ir, report).valid:
        raise RuntimeError("benchmark model failed the independent lowering check")
    req = WorkerRequest(
        request_id="bench", model_sha256=model.model_sha256, ir_sha256=ir.ir_sha256,
        compiler_version=report.compiler_version, problem=LoweredLPPayload.from_lowered(ir),
        options=SolverOptions(time_limit_seconds=120),
    )  # fmt: skip
    return model, req


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--reps", type=int, default=5)
    args = ap.parse_args()
    workloads = {
        "small": (knapsack(1, 20)[0], args.reps),
        "hard": (hard_doc(), max(3, args.reps // 2)),
    }
    t0 = time.perf_counter()
    pool = SolverPool(PoolConfig(max_workers=1))
    pool.wait_ready(120)
    startup_s = time.perf_counter() - t0
    report: dict[str, Any] = {
        "environment": {"os": platform.platform(), "python": platform.python_version(),
                        "logical_cpus": os.cpu_count(), "highs_threads": 1},
        "pool_startup_s": startup_s, "workloads": {},
    }  # fmt: skip
    try:
        for name, (doc, reps) in workloads.items():
            model, req = build_request(doc)
            compile_t, _ = timed(lambda d=doc: build_request(d), reps)
            direct_t, direct = timed(lambda r=req: solve_with_highs(r), reps)
            spawn_t, _ = timed(lambda r=req: HighsAdapter().solve(r), max(2, reps // 2))
            pool_t, _ = timed(lambda r=req: pool.solve(r), reps)
            if direct.primal_solution is None:
                raise RuntimeError("benchmark solve returned no incumbent")
            policy = VerificationPolicy()
            verify_t, _ = timed(
                lambda m=model, x=direct.primal_solution, pol=policy: check_incumbent(m, x, pol),
                reps,
            )
            e2e_direct, res = timed(
                lambda d=doc: LPOrchestrator(HighsAdapter(in_process=True)).solve_json(d), reps
            )
            e2e_pool, res_pool = timed(lambda d=doc: LPOrchestrator(pool).solve_json(d), reps)
            r = res.result
            report["workloads"][name] = {
                "variables": model.num_variables, "rows": model.num_rows,
                "integer_columns": sum(1 for t in model.var_types if t != "C"),
                "bnb_nodes_reported": direct.mip_node_count, "reps": reps,
                "compile_ms": stat(compile_t), "direct_highs_ms": stat(direct_t),
                "spawn_per_job_ms": stat(spawn_t), "warm_pool_roundtrip_ms": stat(pool_t),
                "pool_overhead_vs_direct_ms": (
                    statistics.median(pool_t) * 1000 - statistics.median(direct_t) * 1000
                ),
                "incumbent_exact_verification_ms": stat(verify_t),
                "end_to_end_in_process_ms": stat(e2e_direct), "end_to_end_pool_ms": stat(e2e_pool),
                "end_to_end_non_solver_ms": (
                    statistics.median(e2e_direct) * 1000 - statistics.median(direct_t) * 1000
                ),
                "outcome": r.outcome.value, "milp_status": r.metadata.get("milp_status"),
                "pool_outcome_matches": res_pool.result.objective_value == r.objective_value,
            }  # fmt: skip
            print(
                name,
                json.dumps(
                    {
                        k: v
                        for k, v in report["workloads"][name].items()
                        if k.endswith("_ms") and isinstance(v, dict)
                    },
                    default=str,
                )[:400],
                flush=True,
            )
    finally:
        rep = pool.shutdown(drain=False)
        report["orphans_after_shutdown"] = list(rep.unterminated_pids)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
