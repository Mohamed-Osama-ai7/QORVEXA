# Native MILP — Completion Report

Branch `feat/mohamed/native-milp-support` · baseline `632d626` (Multi-Worker Solver Pool) · reference docs:
`SOLVER_FABRIC_NATIVE_MILP.md` (behaviour), `ARCHITECTURE_STATUS.md` (maturity), `SOLVER_FABRIC_WORKER_POOL.md` (pool).

## 1. Initial state and baseline
* Worktree `D:\QORVEXA\core`, branch `feat/mohamed/native-milp-support`, clean tree. Baseline `632d626` is an ancestor of
  `HEAD`; the branch held exactly two commits above it when this assignment began: `2ae2434` (native MILP) and `9481614`
  (solver-reported optimality is never `SOLVED`). No pre-existing uncommitted or foreign changes.
* Frozen contracts were not modified: `contracts/solver_fabric.py` (already declares `integer`/`binary` domains and the
  `mixed_integer_linear_programming` problem type) and `contracts/solver_runtime.py` (`SolverRuntimeResult`, `MathOutcome`, claims).

## 2. Existing implementation discovered, and what was missing
Implemented before this assignment (`2ae2434`, `9481614`): domain intake and rejection rules, variable types carried through
`ColumnSpec` → canonical model → IR → worker payload (hashed only when present, so LP identities are unchanged), independent
lowering check of integrality, explicit LP/MILP capability check, native HiGHS integrality and MIP gaps, exact incumbent
verification, infeasibility certification via the LP relaxation, status vocabulary, pool support, 53 MILP tests.

Gaps found by auditing against this assignment, and closed now:
1. **Metadata consistency (item 10) was missing**, then added in a first version that was wrong in two ways found in the
   final review: it assumed the bound is below the incumbent for *every* sense, and it accepted a `max(1, |p|)` gap
   denominator. Both are corrected (section 6).
2. **Candidate snapping was too permissive**: a fractional binary `0.5` was snapped to `0` and verified. Snapping now applies
   only to points already integral within tolerance, and the raw candidate is always the one returned.
3. Infinite solver metadata was silently dropped by the typed response; it is now preserved in the diagnostics.
4. Missing test categories: pure-integer and binary+integer+continuous oracles, candidate-level refutations, metadata
   consistency, MILP cancellation / interruption / crash / timeout / malformed IPC through a real pool.
5. No performance measurements.

## 3. Files changed in this assignment
| File | Why |
|---|---|
| `solver_fabric/milp_verify.py` | sense-aware `check_mip_metadata`, `MetadataCheck`, tolerances; raw-candidate preservation and recorded normalization; snapping restricted to near-integral points |
| `solver_fabric/highs_adapter.py` | raw non-finite bound/gap kept as `mip_dual_bound_raw` / `mip_gap_raw` diagnostics |
| `tests/test_sf_milp.py` | 53 → 124 tests |
| `benchmarks/solver_milp/bench_milp.py`, `results/milp.json` | reproducible performance breakdown |
| `docs/qorvexa/SOLVER_FABRIC_NATIVE_MILP.md`, `ARCHITECTURE_STATUS.md` | behaviour, tolerances, coverage, reproduction; MILP row |
| `docs/qorvexa/NATIVE_MILP_COMPLETION_REPORT.md` | this report |

## 4. Architecture and execution flow
`raw JSON → ingress → intake (domains) → canonical model (var types in identity) → binary64 IR → independent lowering check
(incl. integrality) → capability check → adapter (HiGHS direct, subprocess, or SolverPool) → WorkerResponse → milp_verify`.
HiGHS receives native integrality (`HighsVarType.kInteger`); nothing is relaxed or rounded. The pool is unchanged apart from a
capability declaration. The design stays solver-agnostic: adapters declare `ProblemClass` capabilities, and the verifier works
on the canonical model, so another backend can be added without touching verification (CP-SAT is not implemented).

## 5. Result-status mapping (frozen contract unchanged)
The only independent optimality in the frozen contract is optimality tier `GAP_NUMERICAL` (verified numerical dual gap),
which no MILP result can supply, so **an MILP is never `SOLVED`**. A HiGHS `OPTIMAL` termination within the MIP gap is
reported as `milp_status = SOLVER_REPORTED_WITHIN_GAP`, outcome `UNKNOWN`, with the verified incumbent retained.

| Situation | outcome | `milp_status` | `optimality_status` |
|---|---|---|---|
| verified incumbent, HiGHS `OPTIMAL`, metadata consistent or unavailable | `UNKNOWN` | `SOLVER_REPORTED_WITHIN_GAP` | `SOLVER_REPORTED_WITHIN_GAP` |
| verified incumbent, HiGHS `OPTIMAL`, metadata `INCONSISTENT` | `UNKNOWN` | `FEASIBLE` | `NOT_PROVEN` |
| verified incumbent, time/iteration limit or interrupt | `UNKNOWN` | `FEASIBLE` | `NOT_PROVEN` |
| no incumbent, time limit / supervisor kill | `UNKNOWN` | `TIME_LIMIT` | `NOT_APPLICABLE` |
| relaxation proven infeasible (exact Farkas) | `INFEASIBLE` | `INFEASIBLE` | `NOT_APPLICABLE` |
| HiGHS `INFEASIBLE`, no certificate | `UNKNOWN` | `INFEASIBLE` | `NOT_APPLICABLE` |
| HiGHS `UNBOUNDED` | `UNKNOWN` | `UNBOUNDED` | `NOT_APPLICABLE` |
| incumbent refuted / objective inconsistent / `OPTIMAL` without incumbent | `UNKNOWN` | `UNKNOWN` | `NOT_APPLICABLE` |
| worker failure, cancellation, interruption | `FAILED` | `ERROR` / `CANCELLED` / `INTERRUPTED` | — |

Note on vocabulary: the assignment lists `OPTIMAL` among the statuses; the earlier approved decision (a solver `OPTIMAL` is not
independently verified optimality) takes precedence, so that status is named `SOLVER_REPORTED_WITHIN_GAP` instead.
`independently_verified_optimal(result)` is true only for a `SOLVED` result with tier `GAP_NUMERICAL` and a verified `DUAL_GAP`
(the LP path); it is false for every MILP.

## 6. Independent verification and tolerances
Exact rational checks of bounds, rows and integrality, and recomputation of the objective from the incumbent; the solver's
objective must agree within `1e-6 + 1e-6·max(1,|obj|)`. Tolerances: `primal_tolerance`, `integrality_tolerance`,
`absolute_gap_tolerance`, `relative_gap_tolerance`, all 1e-6; independent of the solver's `mip_relative_gap` (1e-4) and
`mip_absolute_gap` (1e-6), which are stopping criteria only.

**Final-review corrections (sense-aware metadata).** The worker reports minimization-form numbers including the offset
(measured against HiGHS 1.16.0). The verified objective and the bound are converted with the model's sense:
`MINIMIZE` requires bound ≤ objective, `MAXIMIZE` requires bound ≥ objective (documented tolerance). The reported gap must equal
HiGHS's `|primal − dual| / |primal|` on the solver's own primal and bound (measured, including |primal| < 1, never
`max(1,|primal|)`); `GAP_ABS_TOL = 1e-9`, `GAP_REL_TOL = 1e-6`. A zero or near-zero primal (`≤ 1e-9`) is never divided by: gap 0
if the bound matches, otherwise the expected gap is infinite and a finite reported gap is a mismatch. Infinite or absent solver
values are explicit (`INFINITE`, `INVALID`, `UNAVAILABLE`), and raw infinities are preserved in diagnostics. An inconsistency
prevents the optimality label and yields `FEASIBLE` only when the incumbent independently verifies. The raw candidate is returned
unmodified; any permitted integer normalization is recorded (`candidate_normalization`, `verified_candidate`,
`candidate_normalization_max_change`, `raw_candidate_integrality_violation`, `verified_candidate_objective`).

## 7. Tests (124 in `test_sf_milp.py`)
* Oracles by exhaustive enumeration with exact fractions: 6 binary knapsacks, 10 pure-integer, 6 mixed integer/continuous,
  6 binary+integer+continuous, one integer-infeasible model with feasible relaxation; relaxation guard against LP-plus-rounding.
* Validation, identity and transport, capability, candidate refutations (bounds, rows, fractional or out-of-domain binaries).
* Termination: classification table, real HiGHS time limits with and without an incumbent.
* Sense-aware metadata: minimize and maximize; positive, negative and zero objectives; offsets (including a bound that dropped
  the offset); correct and wrong bound directions; correct and inconsistent gaps; zero/near-zero primal; infinite, absent and
  invalid metadata; direction and gap tolerance boundaries; real HiGHS with offsets, zero and negative objectives.
* Execution: direct HiGHS, subprocess, concurrent MILP+LP through the pool; real-pool cancellation, interruption, crash,
  supervisor timeout, garbage / bad JSON / wrong sequence / wrong binding / lying workers; LP pool unchanged.

## 8. Test and static-analysis results
All commands run from `backend/` with temp files on `D:\QORVEXA\tmp_pytest`
(`--basetemp=D:\QORVEXA\tmp_pytest\<run>`, `-p no:cacheprovider`).

| Check | Command | Actual result |
|---|---|---|
| MILP tests | `pytest tests/test_sf_milp.py -q` | **124 passed** (28.1 s) |
| Pool tests, isolated, run twice | `pytest tests/test_sf_pool.py -q` | **35 passed** (103.6 s) and **35 passed** (84.6 s) |
| Full backend suite, run 1 | `pytest tests -q` | 2080 passed, **3 failed** (11 min 47 s), see below |
| Full backend suite, run 2 (final code, no changes between runs) | `pytest tests -q` | **2083 passed, 0 failed** (9 min 05 s) |
| Ruff | `ruff check` on solver_fabric, the MILP/pool/intake tests, the benchmark | all checks passed |
| Format | `ruff format --check` (same 20 files) | 20 files already formatted |
| Mypy | `mypy src/qorvexa/solver_fabric` | no issues in 16 source files |

The earlier Solver Fabric figures (711 and 717 tests) belong to the preceding commits; this assignment's final evidence is
the full 2083-test backend run, which includes every Solver Fabric, MILP and pool test.

**Run 1 failures (environment, not code).** Three pool tests failed in `tests/test_sf_pool.py`:
`test_worker_limit_is_never_exceeded` (one worker failed to spawn: `spawn_failures: 1`, `spawned: 3` instead of 2),
`test_round_robin_assignment_is_deterministic` (only one of three workers was READY, so all jobs ran on it) and
`test_memory_limit_is_enforced_not_advisory` (the control worker with NO limit was refused its own 900 MiB allocation:
`MemoryError ... allocation refused`). Cause: the host was under commit-memory pressure (5.3 GB of 32.8 GB commit limit free,
a 3 GB language server resident) and the run was 50% slower than usual. Evidence it is environmental: the same 35 tests pass
twice in isolation, and run 2 of the unchanged code passes in full. The tests were not skipped, weakened or edited. They do
depend on available commit memory (the memory-limit control test unconditionally allocates 900 MiB and the worker-limit test
asserts an exact spawn count), so they can fail on a heavily loaded host; this is recorded as a known risk.

## 9. Performance (`benchmarks/solver_milp/results/milp.json`, one Windows machine, medians, HiGHS threads = 1)
| Stage | Small (20 binaries, 1 row, 1 node) | Hard (40 binaries, 12 rows, 99 nodes) |
|---|---|---|
| compile (ingress → lowering check) | 7.7 ms | 105.6 ms |
| direct HiGHS solve | 9.7 ms | 775.3 ms |
| warm pool round trip | 10.7 ms | 749.0 ms |
| pool overhead vs direct | ≈ 1 ms | not measurable (−26 ms, below run-to-run variance) |
| subprocess per job (spawn) | 1 950 ms | 2 703 ms |
| exact incumbent verification | 0.44 ms | 1.8 ms |
| end to end, in-process adapter | 20.0 ms | 894.0 ms |
| end to end, pool | 20.5 ms | 904.6 ms |

Pool start-up (one worker) took 1.8 s. The non-solver part of an end-to-end run (compile, lowering check, verification,
bookkeeping) is about 10 ms on the small instance and 119 ms on the hard one, dominated by compilation. Exact verification is
negligible. The numbers describe one machine and two instances, not a general claim.

## 10. Known limitations
* No independent MILP optimality, bound or unboundedness certificate; MILP results are never `SOLVED`; integer-only infeasibility
  is `UNKNOWN`. Only HiGHS is integrated. No semi-continuous, SOS, indicator, MIQP, scheduling or CP-SAT support.
* Production Planning still compiles LP only. Verified on Windows only (Linux not testable here; WSL has no distribution).
* The pool suite contains timing- and memory-sensitive tests (see section 8).

## 11. Commit and final classification
* Parent commit: `9481614` (on `feat/mohamed/native-milp-support`, baseline `632d626`). This assignment is committed as one
  focused local commit on that branch; a commit cannot contain its own hash, so the SHA is given in the delivery message and
  by `git log -1`. Nothing was pushed, merged or modified outside the branch.
* **Final classification: `COMPLETE`.** Every required gate passed on the final code: 124 MILP tests, 35 pool tests, the full
  2083-test backend suite (second run), Ruff, formatting and Mypy. One caveat is disclosed rather than hidden: the first full
  run had 3 environment-induced failures in pool tests under host memory pressure (section 8); Linux/POSIX remains unverified.
