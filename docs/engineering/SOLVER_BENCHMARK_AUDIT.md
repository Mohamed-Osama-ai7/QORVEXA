# QORVEXA — Solver Benchmark Suite & Performance Evidence Audit
## Independent Verification of Multi-Engine Benchmarks, Oracles, Family Distributions & Claim Boundaries

**Document Status:** Formal Engineering Audit  
**Author:** Integration, QA & Repository Governance Lead  
**Audit Target:** Benchmark Suite (`backend/benchmarks/solver_fabric/bench_suite.py`) and Telemetry Records (`results/suite_final.json`, `results/history_final.json`)  
**Classification:** STRICTLY PRIVATE / INTERNAL GOVERNANCE ONLY  
**Effective Date:** November 24, 2026  

---

## 1. Executive Summary

This audit independently reviews the multi-engine benchmark infrastructure and telemetry data generated for Phase 2 of the QORVEXA Solver Fabric.

### Core Audit Verdict: **EMPIRICALLY VERIFIED & FACTUALLY GROUNDED**
All performance claims published in `docs/qorvexa/SOLVER_FABRIC_ADAPTIVE.md` correspond directly to verifiable records in `backend/benchmarks/solver_fabric/results/suite_final.json` and `results/history_final.json`. The benchmark code executes real solvers with independent verification oracles, fair single-threaded resource budgets, and explicit non-extrapolation disclaimers.

---

## 2. Benchmark Environment & Configuration Rigor

### 2.1 Hardware and Platform Baseline
- **Host Operating System:** Windows 11 Enterprise (Build 10.0.26200-SP0)
- **CPUs:** 12 logical CPU cores (AMD/Intel x86_64)
- **Python Runtime:** CPython 3.12.10
- **Engine Distributions Tested:**
  - HiGHS: `highspy 1.16.0`
  - Google OR-Tools (CP-SAT, Routing, MinCostFlow): `ortools 9.15.6755`
  - SCIP: `pyscipopt 6.3.0` (bundling SCIP 10.0 core)
  - OSQP: `osqp 1.1.3`

### 2.2 Execution Protocol & Fair Comparison Standards
- **Thread Count:** Fixed at `threads: 1` per engine to prevent multi-core threading skew.
- **Time Limits:** Uniform `time_limit_seconds: 10.0` across all runs.
- **Repetitions:** Medians of 3 consecutive runs per instance to filter operating system scheduling jitter.
- **Statistical Thresholds:** Strict governance rules: $p_{50}$ requires $\ge 5$ verified samples; $p_{95}$ requires $\ge 20$ verified samples. Where sample size is $< 20$, $p_{95}$ is reported as `n/a` rather than interpolated.
- **Memory Measurement Reality:** Memory is explicitly documented as `process peak working set after the run (process-wide, monotone)`, avoiding inaccurate per-solve memory assertions.

---

## 3. Instance Distribution & Problem Family Coverage

Every declared problem family contains at least 5 distinct instances ($\ge 5$ rule fully satisfied across all 9 families):

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                    Benchmark Problem Family Breakdown (59 Total)            │
├────────────────────────┬───────────┬──────────────┬─────────────────────────┤
│ Problem Family         │ Category  │ Instances    │ Engines Evaluated       │
├────────────────────────┼───────────┼──────────────┼─────────────────────────┤
│ PRODUCTION_PLANNING    │ Generic   │ 6 instances  │ HiGHS (LP only)         │
│ PRODUCT_MIX            │ Generic   │ 6 instances  │ HiGHS, SCIP, CP-SAT     │
│ ASSIGNMENT             │ Generic   │ 8 instances  │ HiGHS, SCIP, CP-SAT     │
│ JOB_SHOP               │ Generic   │ 5 instances  │ HiGHS, SCIP, CP-SAT     │
│ WORKFORCE              │ Generic   │ 6 instances  │ HiGHS, SCIP, CP-SAT     │
│ INTEGER_OPTIMIZATION   │ Generic   │ 9 instances  │ HiGHS, SCIP, CP-SAT     │
│ NETWORK_FLOW           │ Typed     │ 6 instances  │ OR-Tools MinCostFlow    │
│ ROUTING                │ Typed     │ 7 instances  │ OR-Tools Routing        │
│ CONVEX_QP              │ Typed     │ 6 instances  │ OSQP                    │
├────────────────────────┴───────────┼──────────────┴─────────────────────────┤
│ Total Generic Instances            │ 40 instances                            │
│ Total Typed Instances              │ 19 instances                            │
│ Total Benchmark Suite              │ 59 instances                            │
└────────────────────────────────────┴─────────────────────────────────────────┘
```

---

## 4. Independent Verification Oracles

The benchmark does not rely on self-reported solver statuses:

### 4.1 Generic Models (HiGHS, SCIP, CP-SAT)
- Verified via `milp_verify.check_incumbent`:
  - Recalculates all constraint rows: $\max_i |A_{i:} x^* - b_i| \le 10^{-6}$.
  - Checks integrality: $\max_{j \in I} |x_j^* - \text{round}(x_j^*)| \le 10^{-6}$.
  - Recomputes objective directly from coefficients: $c^T x^* + \text{offset}$.
- **Objective Consistency:** Across all 34 generic MILP instances where multiple engines converged, HiGHS, SCIP, and CP-SAT returned **identical verified objective values**.

### 4.2 Typed Routing (OR-Tools Routing)
- **Oracle:** Single-vehicle instances (up to 12 customers) were cross-checked against a separate Held-Karp dynamic programming oracle.
- **Results:**
  - `routing-6c-1v`: Verified 212 vs Held-Karp 212 (0.0% gap)
  - `routing-8c-1v`: Verified 232 vs Held-Karp 232 (0.0% gap)
  - `routing-10c-1v`: Verified 210 vs Held-Karp 210 (0.0% gap)
  - `routing-11c-1v`: Verified 252 vs Held-Karp 252 (0.0% gap)
  - `routing-12c-1v`: Verified 266 vs Held-Karp 266 (0.0% gap)
- Multi-vehicle instances (20 and 30 customers) are verified feasible; optimality is never claimed.

### 4.3 Typed Min-Cost Flow (OR-Tools MinCostFlow)
- **Oracle:** Bellman-Ford algorithm executed in exact integer arithmetic over the residual network.
- **Verification Rule:** A flow $f$ is optimal if and only if its residual graph contains zero negative-cost directed cycles.
- **Results:** All 6 instances verified `CERTIFIED_OPTIMAL`.

### 4.4 Typed Convex QP (OSQP)
- **Oracle:** Closed-form Karush-Kuhn-Tucker (KKT) linear system for strictly convex equality-constrained QP solved via numpy.
- **Results:** Relative objective error vs exact KKT solution was $< 4.4 \times 10^{-15}$ across all 6 instances.

---

## 5. Performance Claim Audit & Boundary Enforcement

### 5.1 Unsupported Claims Identified & Prevented
1. **"Fixed Latency SLA (< 1 minute)"**:
   - *Finding:* While all 59 generated benchmark instances solved in $< 5\text{ seconds}$, synthetic instances with small customer/job counts cannot guarantee real factory runtimes under tight scheduling constraints.
   - *Audit Action:* Enforced that documentation states: *"Supported claim is 'best verified result within stated budget', not a fixed latency SLA."*
2. **"Universal Winner in Big-M Scheduling"**:
   - *Finding:* `bench_cpsat.py` showed HiGHS was faster on single-machine big-M scheduling, while `bench_suite.py` showed CP-SAT was faster on two-machine job-shop makespan models.
   - *Audit Action:* The router was updated to prevent hardcoded scheduling routing. Mathematical compatibility is prioritized, and default fallback order is preserved unless clear evidence exists.

---

## 6. Audit Conclusion
The benchmark telemetry is genuine, reproducible, and mathematically validated. The data files `suite_final.json` and `history_final.json` provide a reliable baseline for Phase 3 engineering.
