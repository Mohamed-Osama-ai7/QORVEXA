# Solver Fabric — Native MILP, CP-SAT and Solver Routing

Code: `solver_fabric/lp_intake.py`, `canonical_lp.py`, `encoding_a.py`, `worker_contract.py`, `highs_adapter.py`,
`orchestrator.py`, `verifier.py`, new `milp_verify.py`, `pool.py` (capability only).
Tests: `backend/tests/test_sf_milp.py` (124) plus the existing Solver Fabric suite. Measurements:
`backend/benchmarks/solver_milp/`. Completion record: `NATIVE_MILP_COMPLETION_REPORT.md`.

Mixed-integer linear programs are solved by **HiGHS's native branch-and-bound MIP solver** (highspy 1.16.0). Nothing is
solved as an LP and rounded. LP and MILP maturity are tracked separately in `ARCHITECTURE_STATUS.md`.

## Supported model class
* Continuous, integer and binary decision variables; linear objective; linear constraints (`<=`, `>=`, `==`, `range`); hard
  constraints only; one objective (same rules as the LP slice).
* `problemType` must be `mixed_integer_linear_programming` for any integer/binary variable. The problem class never changes
  silently:
  * An integer/binary variable in a `linear_programming` problem is rejected (`VARIABLE_DOMAIN_UNSUPPORTED`, same code as
    before MILP support).
  * An MILP with only continuous variables is rejected (`MILP_WITHOUT_INTEGER_VARIABLES`).
* Integer/binary bounds must be integers (`INTEGER_BOUND_NOT_INTEGRAL`; never rounded). Binary bounds default to `[0, 1]` and
  must lie inside it (`BINARY_BOUNDS_INVALID`).
* Rejected domains: `semi_continuous`, `semi_integer`, `categorical`, `discrete_set`, `unknown`, and any
  `discreteValues` list. The rejection happens at intake, before anything is solved.

## Pipeline (domains survive every step)
`raw JSON → ingress → intake (domains validated) → VariableBounds.var_type → ColumnSpec.var_type → CanonicalRangedLP.var_types
→ LoweredLP.var_types → LoweredLPPayload.var_types (bound into irSha256) → HiGHS integrality → WorkerResponse → milp_verify`

* **Identity:** a model whose columns are all continuous stores `var_types = ()` and hashes exactly as before; existing LP
  `model_sha256` / `ir_sha256` values are unchanged. Any integer/binary column makes the types part of both hashes.
* **Independent lowering check** (`verify_lowering`) now also compares the IR's variable types with the exact model. An IR
  that lost integrality is rejected before solving.
* **Capabilities:** `ProblemClass {LP, MILP}`; `HighsAdapter` and `SolverPool` declare both. An adapter without a
  `capabilities` declaration is treated as LP-only, and an MILP sent to it is rejected (`PROBLEM_CLASS_UNSUPPORTED`)
  without calling it.
* **Worker contract** (additive; `CONTRACT_VERSION` stays 1):
  * Request fields: `LoweredLPPayload.varTypes` (null for LP); `SolverOptions.mipRelativeGap` (default 1e-4) and
    `mipAbsoluteGap` (default 1e-6). The gap defaults equal HiGHS's own and are now passed explicitly and recorded in the
    result metadata.
  * Response fields: `mipDualBound`, `mipGap`, `mipNodeCount`, `incumbentAvailable`, each set only when HiGHS reports it.
  * Old LP JSON without these fields still parses. A reader unaware of `varTypes` rejects the request (extra fields are
    forbidden), so an older worker can never solve an MILP as an LP.
* **HiGHS execution:**
  * A primal vector is returned only when HiGHS reports a feasible incumbent (`primal_solution_status`).
  * MILP responses never carry duals or rays.
  * HiGHS reports `-1` iterations for an algorithm that did not run (IPM inside MIP); such counters are now excluded
    instead of producing a negative count.
* **Multi-Worker Pool:** works unchanged. The pool forwards the request JSON (including `varTypes`) to persistent workers
  that call the same `solve_with_highs`.

## Result semantics (frozen `SolverRuntimeResult` contract unchanged)
In the frozen contract, independently verified optimality exists only as `optimalityTier = GAP_NUMERICAL`. That tier needs
a VERIFIED numerical `DUAL_GAP` claim and `gapEvidence`, and no MILP result can provide them. A HiGHS `OPTIMAL` termination
within the configured MIP gap is therefore **solver-reported optimality** (`SOLVER_REPORTED_WITHIN_GAP`), and **an MILP is
never `SOLVED`**. A verified incumbent is still returned in full: incumbent, recomputed objective, a VERIFIED
`PRIMAL_FEASIBILITY` claim and the raw termination, under outcome `UNKNOWN`.

| Situation | `outcome` | `milp_status` | `optimality_status` |
|---|---|---|---|
| Incumbent verified, HiGHS `OPTIMAL` | `UNKNOWN` (incumbent, objective, VERIFIED feasibility kept) | `SOLVER_REPORTED_WITHIN_GAP` | `SOLVER_REPORTED_WITHIN_GAP` |
| Incumbent verified, time/iteration limit or interrupt | `UNKNOWN` (same) | `FEASIBLE` | `NOT_PROVEN` |
| No incumbent at time limit / supervisor kill | `UNKNOWN` | `TIME_LIMIT` | `NOT_APPLICABLE` |
| Relaxation proven infeasible (exact Farkas) | `INFEASIBLE` | `INFEASIBLE` | `NOT_APPLICABLE` |
| HiGHS `INFEASIBLE`, relaxation feasible | `UNKNOWN` + INCONCLUSIVE claim | `INFEASIBLE` | `NOT_APPLICABLE` |
| HiGHS `UNBOUNDED` | `UNKNOWN` + INCONCLUSIVE claim | `UNBOUNDED` | `NOT_APPLICABLE` |
| Incumbent refuted or objective inconsistent | `UNKNOWN` | `UNKNOWN` / per termination | `NOT_APPLICABLE` |
| Worker failure / cancellation | `FAILED` | `ERROR` / `CANCELLED` / `INTERRUPTED` | — |

Metadata on every MILP result:
* `problem_class = MILP` and `optimality_independently_verified = "false"`.
* `incumbent_verification`: `VERIFIED_EXACT` | `VERIFIED_NUMERICAL` | `REFUTED` | `OBJECTIVE_INCONSISTENT` | `NONE`.
* `solver_reported_mip_dual_bound`, `solver_reported_mip_gap`, `solver_reported_mip_node_count`,
  `solver_reported_incumbent_available`: copied verbatim from HiGHS when reported. They are never certificates; the
  `DUAL_GAP` claim is `NOT_ATTEMPTED`, and `gapEvidence` stays empty.
* `mip_relative_gap` / `mip_absolute_gap`: the gaps HiGHS's "optimal" refers to.
* The raw `solverTermination` (for example `OPTIMAL`, `TIME_LIMIT`) and `solver_raw_status`.

**Rule for consumers:** check `milp_verify.independently_verified_optimal(result)`. It is true only for `SOLVED` with tier
`GAP_NUMERICAL`, a VERIFIED `DUAL_GAP` claim and gap evidence (the LP path), and false for every MILP result. Never infer
optimality from `solverTermination`, `milp_status` or the reported gap. LP semantics are unchanged: LP `SOLVED` still
requires the independently verified numerical gap.

## Independent verification (`milp_verify.py`)
Solver output is a candidate; nothing it reports is trusted. Four things are kept apart: the solver-reported outcome
(`solverTermination`, `solver_reported_*`), candidate feasibility (`incumbent_verification`), the independent verification
outcome (claims and `outcome`), and optimality evidence (`optimality_status`, never independent for an MILP).

* **Exact checks** (rational arithmetic on the canonical model): column bounds (binary: `[0, 1]`), every row, integrality
  of integer/binary columns, and recomputation of the objective from the incumbent. The solver-reported objective
  (minimization form) must match the recomputed one within `absolute_gap_tolerance + relative_gap_tolerance·max(1,|obj|)`,
  otherwise `incumbent_verification = OBJECTIVE_INCONSISTENT` and nothing is presented as optimal.
* **Tolerances** (`VerificationPolicy`, independent of the solver's MIP gap parameters):
  `primal_tolerance = 1e-6` (bound/row violation), `integrality_tolerance = 1e-6` (distance to the nearest integer),
  `absolute_gap_tolerance = relative_gap_tolerance = 1e-6` (objective consistency). The solver's `mip_relative_gap` (1e-4) and
  `mip_absolute_gap` (1e-6) are HiGHS stopping criteria only; they are recorded, never used as verification tolerances.
* **Raw candidate preserved, normalization recorded separately:** the raw incumbent is always checked and is always the
  `primalSolution` returned (and the source of the returned `objectiveValue`). Only when the raw point is already integral
  within `integrality_tolerance` is a normalized copy (integer columns snapped to the nearest integer, continuous columns
  untouched) also checked, and only if that copy is exactly feasible and integral does its stronger `EXACT_RATIONAL` claim
  stand. The normalization is recorded: `candidate_normalization` (`NONE` | `INTEGER_SNAP`), `verified_candidate`
  (`raw` | `integer_snapped`), `candidate_normalization_max_change`, `raw_candidate_integrality_violation` and, when
  snapped, `verified_candidate_objective`. It is never applied to a genuinely fractional point (a binary `0.5` is refuted, not
  rounded to 0). A continuous variable on a row at HiGHS's feasibility tolerance (~1e-7) can move the objective by ~1e-6; such
  a candidate is `VERIFIED_NUMERICAL`.
* **Sense-aware metadata consistency** (`check_mip_metadata`). The worker solves the minimization form, so the reported
  objective, bound and gap are in that form and include the objective offset (verified with HiGHS 1.16.0: offsets are in both
  numbers; a maximization has been negated). Both the independently recomputed incumbent objective and the bound are converted
  back with the model's sense before comparison:
  * `MINIMIZE`: the dual bound must not exceed the verified objective; `MAXIMIZE`: it must not be below it. Tolerance
    `absolute_gap_tolerance + relative_gap_tolerance·max(1, |objective|)` (1e-6 each). A wrong direction (including a bound
    that dropped the offset) is `WRONG_DIRECTION`.
  * The reported relative gap must equal HiGHS's definition `|primal − bound| / |primal|` on the solver's own primal and bound
    (measured against HiGHS, including |primal| < 1 and with offsets; never `max(1, |primal|)`), within
    `GAP_ABS_TOL = 1e-9 + GAP_REL_TOL = 1e-6 · expected`.
  * Zero or near-zero primal (`|primal| ≤ 1e-9`) is handled explicitly and never divided by: primal and bound both ≈ 0 give
    gap 0; a differing bound means HiGHS reports an **infinite** gap, so a finite reported gap is a mismatch.
  * Infinite solver values cannot be carried by the typed response, so the adapter keeps them as `mip_dual_bound_raw` /
    `mip_gap_raw` in the diagnostics (never silently dropped). A `-inf` bound is a valid uninformative lower bound; `+inf`
    or `nan` cannot bound a feasible incumbent and is `INVALID`. A bound or gap that is simply absent is `UNAVAILABLE`.
  * Result keys: `solver_metadata_consistency` (`CONSISTENT` | `INCONSISTENT` | `UNAVAILABLE`),
    `solver_metadata_bound_check`, `solver_metadata_gap_check`, `solver_metadata_detail`, `objective_convention`.
  * An `INCONSISTENT` result is never labelled `SOLVER_REPORTED_WITHIN_GAP`: when the incumbent is independently verified
    the status becomes `FEASIBLE` / `NOT_PROVEN` (the verified incumbent stands); when it is not verified, metadata is
    `UNAVAILABLE` and the status stays `UNKNOWN`. `UNAVAILABLE` metadata is recorded without inventing values and does not by
    itself downgrade a solver-reported optimal termination (which is solver-reported only in any case).
  * The solver's own `mip_relative_gap` / `mip_absolute_gap` settings are stopping criteria; they are never used as
    verification tolerances.
* **Termination vs candidate:** an `OPTIMAL` termination without a verifiable incumbent is `UNKNOWN` / `milp_status = UNKNOWN`
  (never feasible); a verified incumbent under a time limit is `FEASIBLE`; a candidate that fails any check is `REFUTED`.
* **Infeasibility certificate:** only when HiGHS reports infeasibility without an incumbent. First an exact interval
  conflict in the model is looked for; then one extra **LP-relaxation** solve (same rows and bounds, integrality removed,
  presolve off). Its Farkas ray must verify exactly. Relaxation infeasibility proves MILP infeasibility; nothing from the
  relaxation is ever used as a solution. Integer-only infeasibility has no certificate and stays `UNKNOWN`.
* LP verification is untouched: `SOLVED` for an LP still requires the exact primal check and the verified numerical dual gap.

## Evidence
* **Independent oracles** (exhaustive enumeration with exact fractions):
  * 6 binary knapsacks (10 items, 1 024 selections each) and 6 mixed models (2 integer + 1 continuous variable; closed-form
    continuous optimum per integer pair): the verified incumbents match the enumerated optima exactly (reported as
    `SOLVER_REPORTED_WITHIN_GAP`, outcome `UNKNOWN`).
  * A guard test shows the LP relaxation of a knapsack is fractional and strictly better, so MILP is not LP-plus-rounding.
* **Integer infeasibility:**
  * `2x = 1, x ∈ {0..5}`: HiGHS `INFEASIBLE` and relaxation feasible, so `UNKNOWN`, not certified.
  * `x − y ≥ 1, y − x ≥ 1` (integers): relaxation Farkas certificate, so `INFEASIBLE` (exact).
* **Real time limits** (40 binaries, 12 rows; about 1.0 s and 99 nodes to prove optimality on the reference machine):
  * 20 ms: `TIME_LIMIT` with an incumbent whose objective equals the optimum, reported as `FEASIBLE` / `UNKNOWN` with
    HiGHS gap 12 %, never optimal.
  * 1 ms: no incumbent, `TIME_LIMIT`.
* **Pool:** 3 workers solve 6 MILPs and 1 LP concurrently. Every MILP incumbent matches its oracle (outcome `UNKNOWN`,
  solver-reported optimality), the LP stays `SOLVED` / `GAP_NUMERICAL`, and no worker processes remain.
* **Fault cases:** fractional integer values from a solver claiming `OPTIMAL` are refuted; an inconsistent objective blocks
  `SOLVED`; timeout with and without an incumbent, solver error, and an LP-only adapter (rejected, never called).

## Test coverage (`test_sf_milp.py`, 124 tests)
* Oracles (exhaustive enumeration, exact fractions): 6 binary knapsacks, 10 pure-integer models, 6 mixed integer/continuous,
  6 binary+integer+continuous; an integer-infeasible model with feasible relaxation; a relaxation guard against LP-plus-rounding.
* Validation: unsupported domains, integer in LP, MILP without integers, non-integral and inverted bounds, binary bounds,
  inverted ranges, discrete values, deterministic compilation, canonical-builder domain checks.
* Identity and transport: LP hashes unchanged, MILP hashes differ, IR integrality tamper detected, payload round-trip,
  old LP JSON still parses, capability rejection.
* Candidate verification: binary outside `[0,1]`, fractional binary, row violation, bound violation, `OPTIMAL` without an
  incumbent, wrong-length vector, recomputed (not trusted) objective, snapping near-integral values.
* Termination and metadata: status classification table, real HiGHS time limits (with and without an incumbent), metadata
  consistency (consistent, bound above objective, gap mismatch, unavailable, real HiGHS output).
* Execution: direct HiGHS, subprocess adapter, concurrent MILP+LP through the pool; through a real pool also cancellation,
  interruption, worker crash, supervisor timeout, garbage/bad-JSON/wrong-sequence/wrong-binding/lying workers; LP pool unchanged.

## Reproduce
```powershell
cd D:\QORVEXA\core\backend
.\.venv\Scripts\python.exe -m pytest tests/test_sf_milp.py -q -p no:cacheprovider
.\.venv\Scripts\python.exe -m pytest tests/test_sf_*.py tests/test_solver_fabric_contracts.py -q -p no:cacheprovider
.\.venv\Scripts\python.exe benchmarks/solver_milp/bench_milp.py --out benchmarks/solver_milp/results/milp.json
```

## CP-SAT backend and solver routing

Code: `solver_fabric/cpsat_conversion.py` (exact integer conversion), `cpsat_adapter.py` (OR-Tools CP-SAT adapter),
`solver_router.py` (capability-based routing). Orchestrator change: routing/conversion/CP-SAT diagnostics are copied into the
result metadata as `diag_router_*`, `diag_conversion_*`, `diag_cpsat_*`. Tests: `backend/tests/test_sf_cpsat.py`
(152 tests). Measurements: `backend/benchmarks/solver_cpsat/`. Dependency: `ortools>=9.15,<10` (locked at 9.15.6755).

CP-SAT is a second engine behind the unchanged `SolverAdapter` contract. Everything after the solver call (binding checks,
exact incumbent verification, sense-aware metadata check, result semantics) is the MILP path above and is shared: **a CP-SAT
result is judged by exactly the same independent verifier as a HiGHS result.**

### Supported model classes
Pure integer and binary linear models with finite integer domains: binary optimisation, general integer linear optimisation,
mixed binary/integer (no continuous column), and integer assignment/scheduling formulations that are linear (big-M / difference
rows). Linear objective (minimize or maximize, with offset) and `<=`, `>=`, `==`, `range` rows. **Not supported by CP-SAT:**
continuous LP, any model with a continuous column, integer columns with an infinite bound, coefficients that are not short
exact decimals, anything that could overflow int64. Those are reported explicitly (below) or routed to HiGHS.
Native CP-SAT constraints (intervals, `no_overlap`, `all_different`, ...) are not modelled; only the linear core is.

### Exact integer conversion (`cpsat_conversion.py`)
CP-SAT needs int64 variables, coefficients and bounds. A model is converted only if that changes nothing mathematically;
otherwise `CpSatUnsupported(code, detail)` is returned. Codes: `NOT_AN_INTEGER_MODEL`, `CONTINUOUS_VARIABLE`,
`UNBOUNDED_INTEGER_DOMAIN`, `EMPTY_INTEGER_DOMAIN`, `DOMAIN_TOO_LARGE`, `COEFFICIENT_NOT_DECIMAL`, `INT64_OVERFLOW_RISK`,
`EMPTY_ROW_INFEASIBLE`.
* **Decimal rule.** A binary64 coefficient or bound is accepted only if its shortest round-trip decimal has at most 15
  significant digits and 9 decimals. Every such decimal survives binary64 unchanged, so the accepted value equals what the
  user wrote. `0.1`, `-2.5`, `1e-9` pass; `1/3`, `0.1 + 0.2` and `1e-10` are rejected, never rounded.
* **Per-row scaling.** Each row is multiplied by the lcm of its coefficient denominators and divided by the gcd of the
  scaled coefficients, so every coefficient is an exact integer. A row bound `b` becomes `ceil(b*s)` / `floor(b*s)`: all
  columns are integers, so the scaled activity is an integer and this is an exact equivalence (counted as
  `cpsat_tightened_row_bounds`), not a relaxation. The objective gets one positive integer scale; the **offset never enters
  the solver** and is added back exactly (`objective = solver_objective / scale + offset`, minimization form, same as HiGHS).
* **Integer domains.** `ceil(lower)` / `floor(upper)`; magnitudes are capped at 2**53 so integer solutions travel as binary64
  exactly.
* **Overflow.** Every scaled coefficient, row bound and worst-case row/objective activity must stay within 2**60 (margin
  below int64).
* The IR is converted, while verification uses the canonical exact model. An accepted conversion equals the canonical value,
  and any residual difference would be caught by the exact verification.

### Status semantics
| CP-SAT | Worker response | After verification |
|---|---|---|
| OPTIMAL | FINISHED / OPTIMAL | verified incumbent -> `SOLVER_REPORTED_WITHIN_GAP`, outcome `UNKNOWN` |
| FEASIBLE | TIMED_OUT / TIME_LIMIT + incumbent | verified incumbent -> `FEASIBLE`, outcome `UNKNOWN` |
| INFEASIBLE | FINISHED / INFEASIBLE | `UNKNOWN`; `INFEASIBLE` only with an exact LP-relaxation Farkas certificate |
| UNKNOWN | TIMED_OUT / TIME_LIMIT if the budget was used, else FINISHED / OTHER | no incumbent -> no verified solution |
| MODEL_INVALID | FAILED / SOLVER_ERROR (validation text kept) | `FAILED` (`WORKER_FAILURE`) |
Solver status and verification are separate keys (`milp_status`, `incumbent_verification`,
`optimality_independently_verified=false`). CP-SAT's proof of optimality is solver-reported, so no CP-SAT result is `SOLVED`.
The request's `mip_relative_gap` / `mip_absolute_gap` are applied as CP-SAT's gap limits (absolute one in scaled units), as for
HiGHS; CP-SAT's `OPTIMAL` therefore means optimal within those limits. Reported objective and dual bound are converted to
original units with the offset; the gap is not reported (the check is `UNAVAILABLE`, never invented). A bound on the wrong side
of the incumbent, a wrong objective claim or infeasible values are caught by the existing checks (tests use a scripted solver).

### Routing (`solver_router.py`)
`RoutingAdapter` selects an engine per request and records the reason (`diag_router_engine`, `diag_router_reason`,
`diag_router_detail`, `diag_router_structure`, `diag_router_considered`). `select_engine` is a pure function of the lowered
model, the policy, the declared capabilities and a table of benchmark evidence. Every decision, including rejections,
carries a reason code and a readable detail.

1. **Mathematical compatibility first.** Continuous LP -> HiGHS (`CONTINUOUS_LP`); any continuous column next to integer
   columns -> HiGHS (`MIXED_CONTINUOUS_INTEGER`); an integer model CP-SAT cannot represent exactly -> HiGHS
   (`CPSAT_UNSUPPORTED_FALLBACK` + conversion code); no capable engine -> rejected (`NO_CAPABLE_ENGINE`). One integer
   variable never selects CP-SAT.
2. **Feature family + measured evidence.** When both engines can solve the model, its family (`BINARY_ASSIGNMENT`,
   `BINARY_GENERAL`, `INTEGER_BIG_M`, `INTEGER_GENERAL`) is looked up in `routing_evidence.json`. A family prefers an engine
   only if it has at least 5 benchmark instances, that engine was at least 1.2x faster on >= 80% of them, and the median
   speedup is >= 1.5x (`BENCHMARK_EVIDENCE`). Otherwise the default is HiGHS (`NO_CONCLUSIVE_EVIDENCE`). Scheduling-like rows
   (difference rows) and big-M linking are reported as features in the explanation but never decide on their own.
3. **Explicit preference** (`RoutingPolicy(preference=HIGHS|CPSAT)`) ignores the evidence and is honoured or rejected
   (`EXPLICIT_ENGINE_UNSUPPORTED` / `EXPLICIT_ENGINE_UNAVAILABLE`), never silently replaced.
4. **Fallback is opt-in and recorded.** After an execution failure (`UNAVAILABLE`, `SOLVER_ERROR`, `CRASHED`,
   `MEMORY_LIMIT`, `OTHER`) the router retries once on HiGHS only if `fallback_on_failure=True`, the preference is AUTO and
   HiGHS can solve the model (`diag_router_fallback_from`, `diag_router_fallback_reason`). A time limit or UNKNOWN is not a
   failure and is never re-solved elsewhere. The LP-relaxation solve used for infeasibility certificates is an LP, so the
   router sends it to HiGHS.

The evidence file is regenerated by `bench_cpsat.py --write-evidence`; if it is missing or corrupt the router defaults to
HiGHS. Family verdicts rest on 4-7 generated instances each, so they are evidence for these generators and this machine,
not a general ranking.

### Benchmark (`benchmarks/solver_cpsat/bench_cpsat.py`)
Windows-11-10.0.26200-SP0, 12 logical CPUs, Python 3.12.10, highspy 1.16.0, ortools 9.15.6755;
one thread per engine, in-process, time limit 20 s, presolve on, gaps 0.0001 /
1e-06; medians of 3 runs over 25 instances. Both engines
returned the same verified objective wherever both finished (`VERIFIED_EXACT`, `SOLVER_REPORTED_WITHIN_GAP`). Per-instance
compile, solve, verification and end-to-end times are in `results/cpsat.json`.

| Family | Instances | CP-SAT faster | HiGHS faster | Median CP-SAT speedup (min-max) | Evidence verdict |
|---|---:|---:|---:|---|---|
| BINARY_ASSIGNMENT | 6 | 3 | 1 | 1.23x (0.51-2.47) | none (no consistent winner) |
| BINARY_GENERAL | 6 | 6 | 0 | 8.63x (1.81-22.12) | CP-SAT |
| INTEGER_BIG_M | 6 | 0 | 6 | 0.21x (0.02-0.51) | HiGHS |
| INTEGER_GENERAL | 7 | 5 | 2 | 2.70x (0.54-3.71) | none (no consistent winner) |

Measured findings: CP-SAT was much faster on multi-row binary knapsack models; HiGHS was faster on every big-M
single-machine scheduling instance (the gap widens with size: 66 ms vs 3.2 s at 9 jobs); assignment and general-integer models
were mixed (on the largest general-integer instance CP-SAT hit the time limit while HiGHS finished). Hence scheduling
structure is not routed to CP-SAT. Nothing here is a general performance claim.

### Reproduce
```powershell
cd D:\QORVEXA\cp-sat-worktree\backend
.\.venv\Scripts\python.exe -m pytest tests/test_sf_cpsat.py -q -p no:cacheprovider
.\.venv\Scripts\python.exe -m pytest tests/test_sf_milp.py tests/test_sf_cpsat.py -q -p no:cacheprovider
.\.venv\Scripts\python.exe benchmarks/solver_cpsat/bench_cpsat.py --out benchmarks/solver_cpsat/results/cpsat.json
```

### CP-SAT limitations
* Linear integer core only: no interval/no-overlap/all-different constraints, no continuous columns, no unbounded integer
  columns. Infeasibility and optimality are solver-reported (no exact certificate); integer-only infeasibility is `UNKNOWN`.
* CP-SAT runs in process: no process isolation, memory limit, supervisor kill or pool integration (the pool is HiGHS-specific).
  The solver's own time limit is the only bound; multi-thread runs are not reproducible (the adapter reports
  `cpsat_deterministic`).
* No gap is reported, so the gap half of the metadata check is `UNAVAILABLE` for CP-SAT.
* Verified on Windows only. Full backend suite: 2213 passed, 0 failed (10 min 15 s).

## Limitations (HiGHS MILP)
* No independent MILP optimality certificate (bound and gap are solver-reported), so MILP results are never `SOLVED`;
  consumers that need a `SOLVED` outcome cannot use MILP results until such evidence exists. No MILP unboundedness
  certificate.
  Integer-only infeasibility is reported as `UNKNOWN`.
* One extra LP solve is made only when HiGHS reports MILP infeasibility without an incumbent and no exact interval
  conflict exists.
* HiGHS is the only engine for models with continuous columns; CP-SAT (section above) covers pure integer models. No
  semi-continuous/semi-integer, SOS, indicator constraints, MIQP, or native scheduling/sequencing constraints.
* Production Planning (domain models) still compiles LP formulations; adopting MILP there is a domain-model decision
  outside this task.
* MILP solve times grow quickly with size; the pool bounds wall-clock time per job, and a time-limited run returns at most
  `FEASIBLE`.
* Verified on Windows only (as for the pool).
