# Solver Fabric — Adaptive Multi-Engine Layer

Code (all in `backend/src/qorvexa/solver_fabric/`): `engine_registry.py`, `problem_features.py`,
`performance_history.py`, `adaptive_selector.py`, `adaptive_orchestrator.py`, `scip_adapter.py`,
`typed_problems.py`, `typed_engines.py`. Tests: `test_sf_adaptive.py`, `test_sf_typed.py` (plus
`test_sf_cpsat.py`). Benchmarks: `backend/benchmarks/solver_fabric/` (`bench_suite.py`, `results/suite_final.json` (current; the earlier run without the QP family is kept in `results/suite.json`),
`results/history_final.json`). It sits on top of Native MILP and CP-SAT (`SOLVER_FABRIC_NATIVE_MILP.md`) without changing their
contracts: every generic engine is a `SolverAdapter` and every candidate goes through the same exact verification.

## Engines (what is actually integrated)
| Engine | Interface | Solves | Result semantics | Notes |
|---|---|---|---|---|
| HiGHS 1.16.0 | generic IR | LP, MILP | LP: verifiable optimum (`SOLVED`); MILP: solver-reported, incumbent verified | linear only; QP is not wired into the linear IR |
| SCIP via PySCIPOpt 6.3.0 | generic IR | linear MILP | solver-reported, incumbent verified, never `SOLVED` | MIT wrapper; SCIP is Apache-2.0 from v9; MINLP **not** used; no LP duals so LP is not routed here; single-threaded, time limit only (no mid-solve cancel) |
| CP-SAT (OR-Tools 9.15.6755) | generic IR | pure integer/binary linear | solver-reported, incumbent verified | exact int64 conversion; real cancel via `stop_search` |
| OSQP 1.1.3 | typed | convex QP | feasibility + numerical KKT verified (`KKT_NUMERICAL`), no exact certificate | non-convex is rejected |
| OR-Tools Routing 9.15.6755 | typed | TSP / CVRP (integer distances) | heuristic; routes verified, never claimed optimal | no time windows / pickup-delivery |
| OR-Tools MinCostFlow 9.15.6755 | typed | integer min-cost flow | **exact certificate**: no negative residual cycle (`CERTIFIED_OPTIMAL`) | integer data only |
Gurobi and IPOPT are listed in `KNOWN_EXTENSIONS` as **NOT IMPLEMENTED**: they are never registered, selectable or counted.
`EngineRegistry.register(EngineSpec(...))` is the extension point (an owner supplies the factory and, for Gurobi, the licence).
Each `EngineSpec` states kinds, restrictions, dependency, licence and result semantics; availability and version come from the
installed distribution. `EngineRegistry.describe()` prints it all.

## Pipeline
`analyze` (features: kind, family, size class, coefficient range, exact CP-SAT convertibility) -> `plan_selection` (capable
engines, ordered, every rejection and the choice explained) -> `AdaptiveOrchestrator` (budgeted execution) -> existing
`LPOrchestrator` verification per attempt -> best verified result.

* **Selection.** Capability first (installed, declares the kind, accepts the exact model). Explicit preference: honoured or
  rejected (`EXPLICIT_*`), never replaced. Automatic: measured history (`PerformanceHistory`) orders engines only when every
  candidate has >= 5 verified runs; engines level with the leader (same success rate, p50 within 1.2x) keep default priority,
  slower ones go behind; otherwise default priority (HiGHS, SCIP, CP-SAT) with the reason stated. No learned model.
* **Modes** (default `SINGLE`, so engines are never all run): `SEQUENTIAL_FALLBACK` (<= 3 engines; next engine only after an
  execution FAILURE; after a time limit without a verified incumbent only with `sequential_on_time_limit`, inside the
  remaining budget; a verified incumbent always stops the chain) and `PARALLEL_PORTFOLIO` (<= 4 engines, <= `max_parallel`
  threads, one deadline).
* **Budget.** One wall-clock deadline; each attempt's solver limit is `min(configured, remaining)`; nothing starts after it.
* **Cancellation.** The first decisive result (certificate, or a verified incumbent the solver reports within its gap) cancels
  the others: CP-SAT is interrupted (`stop_search`, repeated until it returns); engines without a cancel hook are
  *abandoned* (recorded in `abandoned`) and end at their budget-bounded time limit, so threads are never killed.
* **Retention.** A verified incumbent beats everything; among incumbents the better objective in the model's sense wins, then
  stronger status, then speed. A verified incumbent contradicting another engine's certified "infeasible" is recorded in
  `conflicts`.
* **Verification vocabulary.** Generic engines: `incumbent_verification` (`VERIFIED_EXACT` ...), `milp_status`,
  `optimality_status` (`SOLVER_REPORTED_WITHIN_GAP` | `NOT_PROVEN`), `optimality_independently_verified=false`; only the LP
  path can yield an independently certified optimum. Typed engines: `TypedVerification`
  (`NO_SOLUTION` < `REFUTED` < `VERIFIED_FEASIBLE` < `KKT_NUMERICAL` < `CERTIFIED_OPTIMAL`), with the solver's own status kept
  in `solver_status` / `solver_reported_optimal`. Nothing is promoted to a certificate.

## Benchmarks (`bench_suite.py`)
Windows-11-10.0.26200-SP0, 12 logical CPUs, Python 3.12.10; one thread per engine, in process, time limit
10 s, medians of 3 runs per instance. Each run is verified exactly (`check_incumbent`);
all 40 generic instances were solved and verified by every engine that can represent them, and
the verified objectives agree across engines. p50 needs >= 5 instances and p95 >= 20, so most cells show p50 only ("-").
Per-instance compile, solve, verification, total time, status, objective and the process peak working set (process-wide, monotone,
not per-run) are in `results/suite_final.json`; the run history in `results/history_final.json`.

| Family | Instances | HiGHS p50 / p95 ms | SCIP p50 / p95 ms | CP-SAT p50 / p95 ms |
|---|---:|---:|---:|---:|
| PRODUCTION_PLANNING | 6 | 1.5 / - | n/a | n/a |
| PRODUCT_MIX | 6 | 14.4 / - | 6.2 / - | 6.1 / - |
| ASSIGNMENT | 8 | 13.3 / - | 7.6 / - | 11.6 / - |
| JOB_SHOP | 5 | 61.7 / - | 16.9 / - | 9.4 / - |
| WORKFORCE | 6 | 17.7 / - | 5.7 / - | 4.9 / - |
| INTEGER_OPTIMIZATION | 9 | 28.6 / - | 8.4 / - | 12.7 / - |

Network flow (typed, OR-Tools MinCostFlow; each result verified in exact integer arithmetic):

| Instance | Solve ms | Verification | Cost |
|---|---:|---|---:|
| flow-6n-15arcs | 0.149 | CERTIFIED_OPTIMAL | 346 |
| flow-8n-15arcs | 0.132 | CERTIFIED_OPTIMAL | 63 |
| flow-10n-33arcs | 0.137 | CERTIFIED_OPTIMAL | 124 |
| flow-14n-80arcs | 0.221 | CERTIFIED_OPTIMAL | 193 |
| flow-20n-151arcs | 0.363 | CERTIFIED_OPTIMAL | 87 |
| flow-30n-341arcs | 0.724 | CERTIFIED_OPTIMAL | 140 |

Routing (typed, OR-Tools Routing; single-vehicle optima from Held-Karp dynamic programming):

| Instance | Local-search s | Solve ms | Verification | Distance | Exact optimum |
|---|---:|---:|---|---:|---|
| routing-6c-1v | 0 | 1.6 | VERIFIED_FEASIBLE | 212 | 212 (0.0% gap) |
| routing-8c-1v | 0 | 1.8 | VERIFIED_FEASIBLE | 232 | 232 (0.0% gap) |
| routing-10c-1v | 0.3 | 301.1 | VERIFIED_FEASIBLE | 210 | 210 (0.0% gap) |
| routing-11c-1v | 0.3 | 301.3 | VERIFIED_FEASIBLE | 252 | 252 (0.0% gap) |
| routing-12c-1v | 0.5 | 501.2 | VERIFIED_FEASIBLE | 266 | 266 (0.0% gap) |
| routing-20c-3v | 0.5 | 501.3 | VERIFIED_FEASIBLE | 362 | n/a (multi-vehicle) |
| routing-30c-4v | 0.5 | 502.0 | VERIFIED_FEASIBLE | 592 | n/a (multi-vehicle) |

Convex QP (typed, OSQP; reference optimum from the closed-form KKT system of an equality-constrained,
strictly convex QP solved with numpy - an oracle independent of OSQP):

| Instance | Solve ms | Verification | Relative objective error vs KKT optimum |
|---|---:|---|---:|
| qp-4x-1eq | 2.94 | KKT_NUMERICAL | 4.4e-16 |
| qp-8x-3eq | 2.87 | KKT_NUMERICAL | 0.0e+00 |
| qp-12x-4eq | 2.93 | KKT_NUMERICAL | 0.0e+00 |
| qp-20x-6eq | 3.16 | KKT_NUMERICAL | 1.6e-16 |
| qp-30x-10eq | 3.46 | KKT_NUMERICAL | 1.3e-15 |
| qp-40x-12eq | 3.71 | KKT_NUMERICAL | 4.0e-15 |

Family distribution (every family >= 5 instances): ASSIGNMENT 8, CONVEX_QP 6, INTEGER_OPTIMIZATION 9, JOB_SHOP 5, NETWORK_FLOW 6, PRODUCTION_PLANNING 6, PRODUCT_MIX 6, ROUTING 7, WORKFORCE 6. Instances where an engine cannot represent the
model are recorded as `unsupported` (SCIP and CP-SAT on the continuous LP family), never omitted or timed. No
run timed out or failed; the suite would record `status`, `verified=false` and the error otherwise.

Reading the numbers: on these generated instances SCIP and CP-SAT had lower p50 solve time than HiGHS on every MILP family; LP models can only be solved by HiGHS. SCIP was much slower than the others on the 7-job job-shop (2.3 s vs 0.05-0.4 s).
**Evidence conflict:** the `INTEGER_BIG_M` structure family contains both the single-machine models of `bench_cpsat.py`
(HiGHS faster than CP-SAT) and these two-machine job-shop models (CP-SAT faster), so one verdict per family is not safe; the
two-engine router keeps its HiGHS default for it, and finer features (machine count, big-M size) are required before any
engine is preferred. The 7-30 instance samples do not support latency promises: the supported claim is "best verified
feasible result within a stated budget", not a fixed one-minute guarantee.

## SCIP evaluation and decision
* Evaluated: PySCIPOpt 6.3.0 bundling SCIP 10.0 (`Model().version()`), Python 3.12.10, Windows 11.
* Wheels in `uv.lock` for CPython 3.12: win_amd64, manylinux_2_28 x86_64/aarch64, macOS 11 arm64/x86_64; no
  source build needed on CI (`ubuntu-latest`). The project pins Python 3.12 only.
* Licences: PySCIPOpt MIT; SCIP Apache-2.0 (from 9.0). The Windows wheel also bundles Ipopt (EPL-2.0), MUMPS
  (CeCILL-C), Intel Fortran/OpenMP runtimes and the MSVC runtime, but ships only the MIT licence file. Their
  redistribution terms inside a proprietary product have **not** been reviewed.
* Decision: **integrated as an OPTIONAL engine, redistribution PENDING owner/legal review.** `pyscipopt` moved
  from `dependencies` to the `scip` extra; CI installs it (`uv sync --locked --extra scip`) so it stays tested.
  Without it the registry reports SCIP unavailable, automatic selection skips it and an explicit request is
  rejected (`EXPLICIT_ENGINE_UNUSABLE`), never substituted (tested). Without the extra: 283 passed, 27 skipped in
  the adaptive/typed/CP-SAT tests. Action for the owner: approve or refuse bundling SCIP's native dependencies.

## Limitations and next phase
* **Process isolation (next-phase requirement).** CP-SAT, SCIP and the typed engines run in process: no memory limit,
  supervisor kill or crash containment (HiGHS keeps its subprocess/pool path). Required next: run every engine behind the
  existing pool protocol with a per-engine worker module, memory limits and hard-kill cancellation. Not done here to avoid
  destabilising the tested pool.
* SCIP and HiGHS (in process) cannot be interrupted mid-solve; a portfolio abandons them to their time limit.
* No GIL/parallel-speedup claim: engines run in threads and rely on their native code releasing the GIL.
* Typed engines are not yet reachable from raw JSON problem specs; callers build `MinCostFlowProblem`, `RoutingProblem` or
  `QuadraticProblem` directly. Routing has no time windows or pickup-delivery; flow data must be integer; QP is dense input.
* The performance history is a static benchmark file; nothing is learned online. `history_final.json` is not loaded automatically.
* Windows only. Gurobi and IPOPT remain unimplemented extension points.

## Reproduce
```powershell
cd D:\QORVEXA\cp-sat-worktree\backend
.\.venv\Scripts\python.exe -m pytest tests/test_sf_adaptive.py tests/test_sf_typed.py tests/test_sf_cpsat.py tests/test_sf_milp.py -q -p no:cacheprovider
.\.venv\Scripts\python.exe benchmarks/solver_fabric/bench_suite.py --out benchmarks/solver_fabric/results/suite_final.json --history benchmarks/solver_fabric/results/history_final.json
```
