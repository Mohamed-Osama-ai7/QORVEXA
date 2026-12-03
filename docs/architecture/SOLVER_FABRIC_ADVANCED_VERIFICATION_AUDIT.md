# QORVEXA — Advanced Solver Verification Readiness Audit

**Author:** Antigravity  
**Target Recipient:** Mohamed Osama (Lead Solver Engineer & Architecture Owner)  
**Date:** November 23, 2026  
**Audit Target:** QORVEXA Solver Fabric — LP, Multi-Worker Pool & Native MILP Verification  
**Repository:** `https://github.com/Mohamed-Osama-ai7/QORVEXA`  
**Inspected Branch:** `feat/mohamed/native-milp-support`  
**Inspected Commit:** `948161486da3bb780d6f4614a1a36481775ebdb1` (`9481614`)  
**Commit Message:** `fix(solver): never report solver-reported MILP optimality as SOLVED`  
**Audit Environment:** Isolated Read-Only Worktree (`D:\QORVEXA\audit-worktree`)  

---

## 1. Executive Summary & Verification Premise

QORVEXA's **Solver Fabric** operates on a non-negotiable architectural invariant:

> **No solver output is trusted without independent verification.**  
> A solver engine (e.g., HiGHS) is treated as an untrusted computation engine that produces candidate solutions and certificates. The correctness, feasibility, integrality, and optimality claims of a result are established exclusively by deterministic, independent post-solve verifiers in exact rational (`Fraction`) arithmetic.

The recent implementation of Native MILP support (`feat/mohamed/native-milp-support` at commit `9481614`) solidified this principle: **HiGHS's branch-and-bound termination status (`OPTIMAL`) is never reported as `MathOutcome.SOLVED`**, because branch-and-bound search certificates cannot be independently verified without re-running or certifying the entire search tree. Instead, verified feasible incumbents are classified as `SOLVER_REPORTED_WITHIN_GAP` under `MathOutcome.UNKNOWN`.

This audit assesses the current state of LP, MILP, and worker pool verification, evaluates 12 mathematical verification capabilities, resolves 10 critical mathematical questions with concrete code citations, audits 125 existing unit and integration tests, and provides an actionable implementation roadmap for Mohamed Osama's upcoming engineering task: **Advanced Solver Verification**.

---

## 2. Complete Architecture & Data Flow

### 2.1 End-to-End Pipeline & Trust Boundaries

```
[Untrusted Client / Formulation API]
                  │
                  ▼
┌─────────────────────────────────────────────────────────────┐
│ 1. INTAKE & INGRESS VALIDATION (raw_ingress.py / lp_intake) │
│    - Validates variable domains in ("C", "I", "B")          │
│    - Rejects unsupported discrete sets / semi-continuous    │
│    - Enforces binary bounds in [0, 1]                       │
│    - Enforces integer bounds integrality                    │
└──────────────────────────────┬──────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│ 2. CANONICALIZATION (canonical_lp.py: CanonicalRangedLP)    │
│    - Normalizes into exact rational minimization form:      │
│      min c^T x + offset  s.t.  rl <= A x <= ru, cl <= x <= cu│
│    - Preserves exact Fraction coefficients                  │
│    - Retains var_types per column: ("C", "I", "B")          │
└──────────────────────────────┬──────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│ 3. COMPILATION & IR LOWERING (canonical_lp.py: LoweredLP)   │
│    - Emits binary64 CSR IR with var_types                   │
│    - Computes bit-for-bit SHA-256 (ir_sha256)               │
│    - Generates LoweringReport (values_total, max_err)       │
└──────────────────────────────┬──────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│ 4. LOWERING VERIFICATION (orchestrator.py: verify_lowering) │
│    - TRUSTED INDEPENDENT CHECK: Re-lowers exact Fraction    │
│    - Bit-for-bit check of cost, bounds, CSR, var_types      │
│    - If tampered: Fails immediately (LOWERING_VERIFICATION_ │
│      FAILED)                                                │
└──────────────────────────────┬──────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│ 5. DISPATCH: WORKER POOL / ADAPTER                          │
│    - pool.py: Bounded subprocess worker pool (Win32 Job)    │
│    - highs_worker.py / highs_adapter.py (highspy)           │
│    - Solves LP (Simplex/IPM) or native MILP (Branch & Bound)│
└──────────────────────────────┬──────────────────────────────┘
                               │
                [UNTRUSTED WORKER IPC RESPONSE]
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│ 6. RESPONSE NORMALIZATION & BINDING CHECKS                  │
│    - Verifies response.request_id and ir_sha256 match       │
│    - Checks vector dimensions and finite numbers            │
│    - Traps worker crashes, timeouts, and memory limits      │
└──────────────────────────────┬──────────────────────────────┘
                               │
            ┌──────────────────┴──────────────────┐
            ▼                                     ▼
┌──────────────────────────────┐    ┌──────────────────────────────┐
│ 7A. LP VERIFICATION          │    │ 7B. MILP VERIFICATION        │
│     (verifier.py)            │    │     (milp_verify.py)         │
│ - Exact Infeasibility (Farkas│    │ - Exact Candidate Snapping   │
│   D0(y) > 0 & interval conf.)│    │ - Exact Primal & Integrality │
│ - Exact Unboundedness (anchor│    │   (|x_j - round(x_j)| <= eps)│
│   + recession ray)           │    │ - Relaxation Infeasibility   │
│ - Exact Primal Feasibility   │    │   (extra solve LP Farkas ray)│
│ - Numerical Duality Gap      │    │ - Recomputed Objective Check │
│   (recomputed primal/dual)   │    │ - Optimality ALWAYS UNKNOWN  │
└──────────────┬───────────────┘    └──────────────┬───────────────┘
               │                                   │
               └──────────────────┬────────────────┘
                                  ▼
┌─────────────────────────────────────────────────────────────┐
│ 8. EVIDENCE PACKAGING & RUNTIME RESULT                      │
│    (SolverRuntimeResult / VerificationClaim)                │
│    - Claims: LOWERING, PRIMAL_FEASIBILITY, DUAL_GAP,        │
│      INFEASIBILITY, UNBOUNDEDNESS                           │
│    - Claims tagged: VERIFIED, REFUTED, INCONCLUSIVE,        │
│      NOT_ATTEMPTED                                          │
│    - Outcomes: SOLVED (LP only), INFEASIBLE, UNBOUNDED,     │
│      UNKNOWN (MILP feasible), FAILED                        │
└─────────────────────────────────────────────────────────────┘
```

### 2.2 Critical Distinction: Solver-Reported Data vs. Independently Certified Evidence

The architecture establishes a strict barrier between what the solver engine reports and what QORVEXA certifies:

| Channel | LP Problem | MILP Problem | Verification Rule |
| :--- | :--- | :--- | :--- |
| **Primal Vector $x$** | Candidate point | Candidate point | Evaluated in exact `Fraction` against all row and column bounds. |
| **Dual Multipliers $y$** | Candidate multipliers | Ignored / Null | Evaluated in exact `Fraction` to establish dual lower bound $D(y)$. Never trusted. |
| **Infeasibility Ray** | Farkas ray | Relaxation Farkas ray | Evaluated in exact `Fraction` against $D_0(y) > 0$. Must certify without tolerance. |
| **Unbounded Ray** | Recession ray | Ignored / Null | Certified via exact feasible anchor $x_0$ and improving ray $d$ ($c^Td < 0, Ad \ge 0$). |
| **Integrality Constraints** | N/A | Variable types $(C, I, B)$ | Evaluated on integer columns: $|x_j - \text{round}(x_j)| \le \epsilon$. |
| **Objective Value** | Solver reported | Solver reported | Discarded and recomputed independently from $x$ in exact arithmetic. |
| **Dual Bound / Gap** | Recomputed dual bound | HiGHS `mip_dual_bound` | **MILP dual bound is NEVER certified.** HiGHS reported gap is stored solely in metadata. `DUAL_GAP` claim is `NOT_ATTEMPTED`. |
| **Termination `OPTIMAL`** | Checked via duality gap | Solver claim | **LP:** If gap verified $\le \text{tol} \implies \text{SOLVED}$.<br>**MILP:** Classified as `SOLVER_REPORTED_WITHIN_GAP` under `MathOutcome.UNKNOWN`. |

---

## 3. Verification Capability Matrix

The following matrix audits the 12 core mathematical verification capabilities against commit `9481614`:

| # | Verification Capability | Classification | Primary Files | Key Functions | Current Mechanism & Guarantees | Gaps & Missing Guarantees |
| :- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | **Primal Feasibility (LP)** | `IMPLEMENTED` | `verifier.py` | `check_primal`, `exact_vector` | Computes exact rational row activities $A x$ and checks against $[r_l, r_u]$ and $[c_l, c_u]$. Classifies as `EXACT_RATIONAL` if zero violation, or `NUMERICAL` if $\le 10^{-6}$. | Floating-point scale distortion for badly scaled constraint matrices ($> 10^8$ condition number). |
| **2** | **Dual Feasibility (LP)** | `IMPLEMENTED` | `verifier.py` | `dual_bound_min_form`, `_h`, `repair_dual` | Evaluates support function $h(r_l, r_u, y_i)$ and column bounds. If $D(y) = -\infty$, runs exact projection repairs (`repair_dual`). | Dual repair only projects onto box constraints for free/bounded columns; does not re-solve an exact auxiliary LP. |
| **3** | **Optimality (LP)** | `IMPLEMENTED` | `verifier.py`, `orchestrator.py` | `evaluate_gap`, `_verify` | Evaluates absolute and relative duality gaps between recomputed primal objective and verified dual bound: $\text{gap} = P(x) - D(y)$. Verified if $\le 10^{-6}$. | Certified to `GAP_NUMERICAL` tier only. True exact rational optimality (`EXACT_RATIONAL`) is not yet produced (requires basis KKT solver). |
| **4** | **Infeasibility (LP)** | `IMPLEMENTED` | `verifier.py` | `verify_farkas`, `find_interval_conflict` | Checks exact Farkas condition $D_0(y) > 0$. Also checks trivial single-row interval conflicts independently without calling solver. | Coupled multi-row infeasibilities where solver fails to return a valid Farkas ray fall back to `INCONCLUSIVE`. |
| **5** | **Unboundedness (LP)** | `IMPLEMENTED` | `verifier.py` | `verify_unbounded`, `anchor_candidates` | Requires an exact feasible anchor $x_0$ and recession ray $d \neq 0$ such that $c^T d < 0, A d \ge 0, d_{\text{bounded}} = 0$. Certified exact. | Candidate anchor selection relies on heuristics (origin, bounds, solver primal). If solver does not return an anchor, certificate can fail. |
| **6** | **Primal Feasibility (MILP)** | `IMPLEMENTED` | `milp_verify.py` | `check_incumbent`, `check_primal` | Evaluates raw incumbent and integer-snapped incumbent against exact bounds and rows. Recomputes objective independently in original sense. | If solver incumbent is outside $10^{-6}$ primal tolerance, it is marked `REFUTED` even if a feasible point exists nearby. |
| **7** | **Integrality (MILP)** | `IMPLEMENTED` | `milp_verify.py` | `check_incumbent`, `_integer_columns` | Measures max integrality violation $\max_{j \in \text{Int}} \|x_j - \text{round}(x_j)\|$ in exact arithmetic. Feasible only if $\le 10^{-6}$. Snaps to nearest integer for exact check. | Snapping continuous variables is not performed; continuous variables remain unchanged during snapping. |
| **8** | **Optimality (MILP)** | `NOT IMPLEMENTED` *(By Design)* | `milp_verify.py` | `classify_milp_status`, `independently_verified_optimal` | Intentionally not certified. `MathOutcome` is set to `UNKNOWN`. Status is `SOLVER_REPORTED_WITHIN_GAP`. `independently_verified_optimal()` returns `False`. | No independent branch-and-bound tree reconstruction or cut verification certificate exists. Solvers can lie about optimality. |
| **9** | **Infeasibility (MILP)** | `PARTIALLY IMPLEMENTED` | `orchestrator.py`, `milp_verify.py` | `_relaxation_certificate`, `verify_farkas` | Dispatches an extra LP-relaxation solve. If the relaxation is proven infeasible via exact Farkas ray, the MILP is certified infeasible. | Integer-only infeasibilities (where LP relaxation is feasible, but no integer points exist) **cannot be certified**; returns `UNKNOWN`. |
| **10** | **Unboundedness (MILP)** | `NOT IMPLEMENTED` | `milp_verify.py` | `verify_milp` | If solver reports `UNBOUNDED`, the outcome is mapped to `UNKNOWN` with an `INCONCLUSIVE` claim. No integer recession ray check is attempted. | No integer ray verification (verifying that an integer recession direction exists and contains integer points). |
| **11** | **Numerical Safety & Guarding** | `PARTIALLY IMPLEMENTED` | `verifier.py`, `exact.py`, `canonical_lp.py` | `exact_vector`, `safe_float`, `verify_lowering` | Uses Python `Fraction` to eliminate rounding drift in constraint evaluation. Validates finite binary64 conversions. Lowering check ensures matrix integrity. | Tolerance misalignment: HiGHS default relative MIP gap is $10^{-4}$, while verifier gap policy expects $10^{-6}$. Potential gap mismatch. |
| **12** | **Worker Integrity & Isolation** | `IMPLEMENTED` | `pool.py`, `highs_worker.py`, `worker_contract.py` | `LoweredLPPayload`, `WorkerRequest`, `JobObject` | Subprocess isolation, Win32 Job Objects (RAM/CPU limits), non-blocking IPC, request/ir SHA-256 binding, array length checks, extra field forbidding. | POSIX fallback for Job Objects uses basic process monitoring; lacks fine-grained Linux cgroup v2 limits in the current Python fallback. |

---

## 4. Critical Mathematical & Architectural Questions

### Q1: Can a solver return a fabricated feasible solution that passes verification?
**Verdict:** **No for feasibility, but potentially yes for sub-optimality in MILP.**
- **Feasibility:** In `verifier.py:check_primal` and `milp_verify.py:check_incumbent`, the solution vector $x$ is converted to exact rationals (`exact_vector`) and multiplied by the exact rational constraint matrix $A$. Every single row activity $r_l \le \sum A_{ij} x_j \le r_u$ and variable bound $c_l \le x_j \le c_u$ is computed in exact arithmetic. If any row or bound violation exceeds `VerificationPolicy.primal_tolerance` ($10^{-6}$), the claim is `REFUTED` and the solution is rejected.
- **Optimality Trap:** A solver could return a valid, feasible integer solution that is *far from optimal* and falsely claim `SolverTermination.OPTIMAL`. In LP, this is immediately caught because the duality gap $P(x) - D(y)$ will exceed tolerance and fail. In MILP, because we do not have an independent dual certificate, the system marks the result as `MathOutcome.UNKNOWN` with `milp_status=SOLVER_REPORTED_WITHIN_GAP`. The solution is certified feasible, but **never certified optimal**.

### Q2: What happens if the solver drops a constraint or variable domain restriction?
**Verdict:** **Caught deterministically before solve and verified independently post-solve.**
- **Pre-Solve:** In `canonical_lp.py:LoweredLP`, the exact canonical model produces a CSR matrix and variable type vector `var_types` whose SHA-256 hash (`ir_sha256`) is bound to the request.
- **Independent Lowering Check:** In `orchestrator.py:verify_lowering`, the orchestrator independently re-lowers the exact `CanonicalRangedLP` and performs a bit-for-bit comparison of `cost`, `col_lower`, `col_upper`, `row_lower`, `row_upper`, `row_start`, `col_index`, `values`, and `var_types`. If a constraint was omitted or variable domain dropped, lowering verification raises `LOWERING_VERIFICATION_FAILED` and halts execution.
- **Post-Solve:** Even if a rogue worker ignored a constraint internally, the post-solve check in `check_primal` re-evaluates the returned $x$ against the *original canonical model constraints*, immediately catching the violation.

### Q3: Is integrality checked independently or trusted from the solver?
**Verdict:** **Checked 100% independently in exact rational arithmetic.**
- `milp_verify.py:check_incumbent` iterates over all integer columns (`_integer_columns(m)` where `var_type != "C"`).
- For each column $j$, it computes the exact rational distance:
  $$\text{intv} = \max_{j \in \text{Int}} |x_j - \text{round}(x_j)|$$
- If $\text{intv} > \text{policy.integrality\_tolerance}$ ($10^{-6}$), the primal claim is marked `REFUTED`, even if HiGHS reported `HighsModelStatus.kOptimal` (`test_fractional_integer_value_is_refuted_even_if_solver_says_optimal`).

### Q4: How are numerical tolerances handled across compilation, solving, and verification?
**Verdict:** **Tolerances are isolated to decision thresholds, but an important policy gap exists.**
- **Compilation:** Zero tolerance. Exact `Fraction` arithmetic is used during canonicalization and model manipulation.
- **HiGHS Solver Options:**
  - `primal_feasibility_tolerance`: $10^{-7}$
  - `dual_feasibility_tolerance`: $10^{-7}$
  - `mip_relative_gap`: $10^{-4}$ (HiGHS default)
  - `mip_absolute_gap`: $10^{-6}$ (HiGHS default)
- **Verification Policy (`verifier.py`):**
  - `primal_tolerance`: $10^{-6}$
  - `absolute_gap_tolerance`: $10^{-6}$
  - `relative_gap_tolerance`: $10^{-6}$
  - `integrality_tolerance`: $10^{-6}$
- **Identified Discrepancy:** For MILP problems, HiGHS stops search when the relative gap is $\le 10^{-4}$. However, `VerificationPolicy.relative_gap_tolerance` is set to $10^{-6}$. While MILP does not currently certify gap, if anyone downstream compares HiGHS's reported gap with the verification policy, a mismatch will occur. The solver and verifier tolerances must be formally aligned.

### Q5: Does near-integer rounding (snapping) introduce hidden constraint violations?
**Verdict:** **No. Snapping is guarded by complete re-verification.**
- In `milp_verify.py:check_incumbent`, two candidates are constructed: `raw` ($x$) and `integer_snapped` ($\tilde{x}$ where $\tilde{x}_j = \text{round}(x_j)$ for $j \in \text{Int}$).
- Crucially, `check_primal(m, snapped)` is executed on the snapped candidate. It checks:
  1. Column bounds: $c_l \le \tilde{x} \le c_u$
  2. Row bounds: $r_l \le A \tilde{x} \le r_u$
- If snapping an integer variable pushes row activity outside $[r_l, r_u]$, the snapped candidate fails `primal.feasible`. The verifier falls back to the raw candidate (`checks[0]`). If neither is exact, the raw candidate's feasibility decides the verdict. Snapping can *never* introduce an undetected row violation.

### Q6: How is the dual bound verified for MILP problems?
**Verdict:** **It is NOT verified. It is explicitly recorded as untrusted solver metadata.**
- In `milp_verify.py:verify_milp`:
  ```python
  notes["solver_reported_mip_dual_bound"] = repr(response.mip_dual_bound)
  notes["solver_reported_mip_gap"] = repr(response.mip_gap)
  claims.append(VerificationClaim(
      claim_kind=_K.DUAL_GAP,
      status=_S.NOT_ATTEMPTED,
      level=_L.NUMERICAL,
      details="MILP optimality has no independent certificate; solver-reported bound is not evidence"
  ))
  ```
- No independent dual bound calculation is performed for MILPs. The reported dual bound is treated as non-evidential metadata.

### Q7: Are Farkas certificates independently validated?
**Verdict:** **Yes, strictly validated via exact rational evaluation.**
- In `verifier.py:verify_farkas`, the dual ray $y$ is evaluated against the recession support function:
  $$D_0(y) = \sum_{i: y_i > 0} y_i r_{l,i} + \sum_{i: y_i < 0} y_i r_{u,i} + \sum_{j} h_0(c_{l,j}, c_{u,j}, (c - A^T y)_j)$$
- Infeasibility is proven if and only if $D_0(y) > 0$ and all signs match row directions.
- For MILPs (`orchestrator.py:_relaxation_certificate`), an extra solve of the LP relaxation is executed with presolve disabled. If the solver provides a Farkas ray, it is validated using `verify_farkas` on the original constraint matrix. If validated, the MILP is certified infeasible with `MathOutcome.INFEASIBLE`.

### Q8: How does the system handle unbounded problems?
**Verdict:** **LP is certified via exact anchor and recession ray; MILP returns UNKNOWN.**
- **LP:** `verifier.py:verify_unbounded` requires:
  1. A strictly improving direction: $c^T d < 0$ in exact arithmetic.
  2. Non-negative row activities: $A_i d \ge 0$ for upper bounded rows, $A_i d \le 0$ for lower bounded rows.
  3. Bounded variable coordinates must have zero ray component: $d_j = 0$ if $c_{l,j} > -\infty$ and $c_{u,j} < \infty$.
  4. An exact feasible anchor point $x_0$.
- **MILP:** If HiGHS reports `kUnbounded`, `milp_verify.py` does not attempt ray certification. It returns `MathOutcome.UNKNOWN` with `claims=[VerificationClaim(UNBOUNDEDNESS, INCONCLUSIVE)]`.

### Q9: Can a result be `UNKNOWN` while still providing a verified feasible solution?
**Verdict:** **Yes, this is the standard contract behavior for all native MILP solves.**
- When HiGHS finds an optimal or feasible integer solution:
  - `result.outcome` is `MathOutcome.UNKNOWN`.
  - `result.primal_solution` contains the variable mapping.
  - `result.claims` contains `PRIMAL_FEASIBILITY` with status `_S.VERIFIED` (`level=EXACT_RATIONAL` or `NUMERICAL`).
  - `result.metadata["milp_status"]` is set to `SOLVER_REPORTED_WITHIN_GAP` or `FEASIBLE`.
  - Downstream callers must distinguish between mathematical proof (`outcome == SOLVED`) and engineering feasibility (`result.find_claim(PRIMAL_FEASIBILITY, VERIFIED) is not None`).

### Q10: How are malformed or non-finite worker responses handled?
**Verdict:** **Protected by strict Pydantic validation, hash bindings, and supervisor watchdogs.**
- **Schema & Type Guarding:** `worker_contract.py:WorkerResponse` uses `extra="forbid"`. Variable vectors are typed `tuple[FiniteNumber, ...]`, which rejects `NaN`, `+Inf`, and `-Inf`.
- **Length & Hash Checking:** In `orchestrator.py:_verify`, vector lengths are checked against `model.num_variables` and `model.num_rows`. Mismatches are logged to metadata and stripped (`x_raw = None`).
- **Binding Check:** `_binding_mismatch` ensures `response.request_id == request.request_id` and `response.ir_sha256 == request.ir_sha256`. Mismatches cause immediate failure.
- **Process Supervisor:** `pool.py:WorkerProcess` monitors process termination, memory ceilings, and timeouts via Win32 Job Objects. Crashes or memory limit breaches return structured `WorkerStatus.FAILED` with `SolverTermination.CRASHED` or `MEMORY_LIMIT`.

---

## 5. Test Coverage Audit

The Solver Fabric test suite contains **125 dedicated automated tests** spanning verifier, adapter, MILP, and pool execution:

```
test_sf_verifier.py       :  43 tests
test_sf_milp.py           :  33 tests
test_sf_highs_adapter.py  :  21 tests
test_sf_pool.py           :  28 tests
---------------------------------------
Total Test Coverage       : 125 tests
```

### 5.1 Existing Test Catalog Highlights
- **Exact Fraction Arithmetic:** Tests exact optimal solutions, exact Farkas certificates, interval conflicts, anchor/ray validation, and scaling invariance (`test_sf_verifier.py`).
- **MILP Incumbent Verification:** Tests binary knapsack enumeration, mixed-integer models, snapping of near-integral solutions, rejection of fractional incumbents, and timeout handling (`test_sf_milp.py`).
- **Tamper Detection:** Tests detection of tampered CSR matrix values, modified row bounds, altered variable types, and mismatched model hashes (`test_tampered_csr_detected`, `test_dropping_integrality_from_the_ir_is_caught_by_the_lowering_check`).
- **Worker & Pool Resilience:** Tests bounded pool concurrency, process crash recovery, IPC socket/pipe teardown, request-response binding, and memory/job-object limits (`test_sf_pool.py`).

### 5.2 Test Coverage Gaps & Missing Adversarial Scenarios

| Priority | Test Gap Category | Specific Missing Test Scenario | Risk Level |
| :--- | :--- | :--- | :--- |
| **High** | **Adversarial Worker Output** | Worker returns an incumbent that satisfies bounds and rows within $10^{-6}$ but whose integer variable is $x_j = 0.9999989$ (just beyond $10^{-6}$ integrality tolerance). Ensure it is cleanly marked `REFUTED`. | Critical |
| **High** | **Ill-Conditioned Matrices** | Model with matrix condition number $\kappa(A) > 10^{12}$ where binary64 lowering produces residual drift. Verify `LoweringReport.max_abs_err` triggers or bounds checks catch drift. | Critical |
| **High** | **Tolerance Boundary Alignment** | Solve MILP where HiGHS stops at relative gap $0.00009$ ($9 \times 10^{-5} \le 10^{-4}$). Verify metadata records gap accurately and downstream contracts do not crash. | Medium |
| **Medium** | **Near-Zero Column Bounds** | Columns with bounds $[-10^{-15}, 10^{-15}]$; verify that exact rational conversions do not suffer catastrophic cancellation in dual support function $h(l, u, s)$. | Medium |
| **Medium** | **Large Integer Coefficients** | Integer variables with values $> 2^{53} - 1$ where binary64 precision loses integer exactness ($x_j \neq \text{float}(x_j)$). | Medium |
| **Medium** | **Timeout Race in Relaxation** | Timeout occurs during the secondary LP-relaxation solve in `_relaxation_certificate`. Ensure clean degradation to `UNKNOWN` without hanging the worker. | Medium |
| **Low** | **POSIX Worker Pool Fallback** | Subprocess supervisor behavior on Linux/macOS environments lacking Win32 Job Objects (testing Unix process groups and signals). | Low |

---

## 6. Recommended Modular Verification Architecture

To support Mohamed Osama's upcoming **Advanced Solver Verification** task without disrupting frozen contracts (`SolverRuntimeResult`, `VerificationEvidencePackage`, `MathOutcome`), we recommend refactoring `verifier.py` and `milp_verify.py` into a cohesive, modular package: `qorvexa.solver_fabric.verification`.

### 6.1 Target Package Structure

```
backend/src/qorvexa/solver_fabric/verification/
├── __init__.py                # Public exports: VerifierEngine, VerificationPolicy
├── base.py                    # VerificationContext, BaseVerifier, VerificationVerdict
├── primal.py                  # PrimalVerifier: LP & MILP row/column feasibility in Fraction
├── dual_gap.py                # DualGapVerifier: LP support function, dual repair, gap evaluation
├── integrality.py             # IntegralityVerifier: Integer/binary column distance & snapping
├── infeasibility.py           # InfeasibilityVerifier: Farkas ray validation & interval conflicts
├── unboundedness.py           # UnboundednessVerifier: Anchor selection & improving ray validation
├── relaxation.py              # RelaxationVerifier: Automated LP-relaxation certificate orchestration
├── policy.py                  # VerificationPolicy dataclass & tolerance profiles
└── packaging.py               # EvidencePackager: Assembles SolverRuntimeResult & Claims
```

### 6.2 Architectural Invariants to Maintain
1. **Zero Solver Trust:** No solver flag, bound, or ray is accepted into `VerificationClaim` without rational re-evaluation.
2. **Immutable Runtime Contracts:** `SolverRuntimeResult`, `VerificationClaim`, `ClaimKind`, and `MathOutcome` remain identical.
3. **Exact Arithmetic Isolation:** All verification arithmetic runs in Python `Fraction`. Binary64 is permitted only at the wire interface (`float`) and for residual metrics.
4. **Independent Lowering:** Re-lowering of exact canonical models must remain an independent pre-verification gate.

---

## 7. Prioritized Implementation Roadmap

### Phase A: Critical Correctness & Tolerance Alignment (Immediate / Priority 1)
- [ ] **Task A.1: Solver & Policy Tolerance Harmonization**  
  Add `mip_relative_gap` and `mip_absolute_gap` to `VerificationPolicy`. Ensure solver options and verifier checks use unified policy configurations.
- [ ] **Task A.2: Relaxation Solve Timeout Guarding**  
  In `orchestrator.py:_relaxation_certificate`, subtract elapsed time from original timeout budget before dispatching relaxation solve to prevent total timeout overrun.
- [ ] **Task A.3: Large Integer Coefficient Precision Guard**  
  In `canonical_lp.py`, add validation rejecting integer variables whose bounds exceed $2^{53} - 1$ unless specialized arbitrary-precision solvers are enabled.

### Phase B: Advanced Verification Capabilities (Next / Priority 2)
- [ ] **Task B.1: Exact Basis KKT Verifier for LP (EXACT_RATIONAL Optimality)**  
  Implement exact rational LU/basis factorizer to compute exact vertex $x^*$ and dual $y^*$ from solver basis header, promoting LP optimality from `GAP_NUMERICAL` to `EXACT_RATIONAL`.
- [ ] **Task B.2: Integer Recession Cone Verifier (MILP Unboundedness)**  
  Implement exact rational verification for integer recession rays (verifying ray integrality or unimodularity) to allow MILP unboundedness certification.
- [ ] **Task B.3: Modular Verifier Package Decomposition**  
  Decompose `verifier.py` and `milp_verify.py` into `qorvexa.solver_fabric.verification` package as specified in Section 6.

### Phase C: Hardening, Benchmarking & Production Readiness (Priority 3)
- [ ] **Task C.1: Adversarial Solver Fuzzing Suite**  
  Create synthetic adversarial adapters that inject subtle numerical drift ($10^{-5}$ row violations, $10^{-5}$ integrality violations, fake Farkas rays) to stress-test verifiers.
- [ ] **Task C.2: Fraction Performance Optimization**  
  For large models ($> 10,000$ variables), profile `Fraction` arithmetic overhead. Implement fast-path binary64 interval arithmetic filter: verify in binary64 with rigorous error bounds; fall back to exact `Fraction` only when near tolerance boundary.
- [ ] **Task C.3: Multi-Platform POSIX Supervisor**  
  Enhance Unix worker supervisor in `pool.py` using Linux `cgroups-v2` or `setrlimit` memory ceilings to mirror Win32 Job Object guarantees.

---

## 8. Potential Integration Risks & Mitigation Strategies

| # | Risk Description | Architectural Consequence | Mitigation Strategy |
| :- | :--- | :--- | :--- |
| **R1** | **Downstream Decision Studio / OSCO Rejection** | Downstream components check `if result.outcome == MathOutcome.SOLVED:` and fail or reject MILP results because MILP returns `UNKNOWN`. | Provide helper function `is_feasible_incumbent(result)` in contracts; update downstream orchestration to consume verified feasible incumbents. |
| **R2** | **Exact Fraction Memory Overhead** | On large MIP problems ($10^4$ variables $\times 10^4$ constraints), exact `Fraction` matrix multiplication can consume substantial RAM and CPU time. | Implement two-stage interval arithmetic: if interval $[\underline{A x}, \overline{A x}]$ is strictly within $[r_l, r_u]$, pass immediately; use `Fraction` only on ambiguous constraints. |
| **R3** | **Relaxation Deadlocks in Bounded Pool** | If all worker processes in `SolverPool` are busy, dispatching a second relaxation request from inside `_relaxation_certificate` could deadlock if worker pool queue is saturated. | Ensure relaxation solves are dispatched to the same worker process or reserve dedicated overflow capacity. |

---

## 9. Architectural Questions Requiring Mohamed Osama's Decision

1. **Contract Semantics for Verified MILP Incumbents:**  
   Should we introduce a new explicit `MathOutcome` enum (e.g., `MathOutcome.FEASIBLE_INCUMBENT`) to avoid downstream confusion with `MathOutcome.UNKNOWN`? Or should downstream systems continue checking `result.find_claim(PRIMAL_FEASIBILITY, VERIFIED)`?
2. **Tolerance Alignment Policy:**  
   Should the default HiGHS `mip_relative_gap` ($10^{-4}$) be tightened to $10^{-6}$ to match the verification policy, or should `VerificationPolicy` be parameter-aware and accept solver-specific gap tolerances?
3. **Integer-Only Infeasibility Certification:**  
   When an MILP's LP-relaxation is feasible, proving integer infeasibility requires validating branch-and-bound tree certificates (e.g., VIPR/DRAT proofs). Is proof logging on the roadmap, or will integer-only infeasibility permanently remain `UNKNOWN`?
4. **Performance Fast-Path vs. Universal Exact Fractions:**  
   Do we approve introducing floating-point interval arithmetic (IEEE 754 directed rounding) as a fast pre-filter for primal feasibility verification to speed up large industrial instances?

---

*End of Audit Report.*
