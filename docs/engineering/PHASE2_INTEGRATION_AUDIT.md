# QORVEXA — Phase 2 Adaptive Solver Fabric Integration Audit
## Independent Technical Review of Multi-Engine Architecture, Engine Registry, Selection Logic & Verification Guarantees

**Document Status:** Formal Engineering Audit  
**Author:** Integration, QA & Repository Governance Lead  
**Audit Target:** Phase 2 Adaptive Multi-Engine Solver Fabric (`feat(solver): adaptive multi-engine solver fabric (Phase 2)`, commit `7634f5d` by Claude)  
**Classification:** STRICTLY PRIVATE / INTERNAL GOVERNANCE ONLY  
**Effective Date:** November 24, 2026  

---

## 1. Executive Summary

This independent quality audit evaluates the Phase 2 Adaptive Multi-Engine Solver Fabric authored by Claude in commit `7634f5d` (`backend/src/qorvexa/solver_fabric/`). 

Phase 2 elevates QORVEXA from a dual-engine prototype (HiGHS + CP-SAT) into a **federated multi-paradigm optimization fabric** supporting:
1. **Generic Linear / MILP Engines:** HiGHS 1.16.0, SCIP 10.0 (via PySCIPOpt 6.3.0), and Google OR-Tools CP-SAT 9.15.6755.
2. **Specialized Typed Engines:** OSQP 1.1.3 (Convex Quadratic Programming), OR-Tools Routing (Capacitated Vehicle Routing / TSP), and OR-Tools SimpleMinCostFlow (Network Flow).
3. **Adaptive Selection & Orchestration:** AST structural feature extraction, explainable compatibility-first routing, empirical benchmark performance history, budgeted execution modes (`SINGLE`, `SEQUENTIAL_FALLBACK`, `PARALLEL_PORTFOLIO`), mid-solve cancellation for supported engines, and strict independent solution verification.

### Audit Verdict: **PASSED WITH NOTED ARCHITECTURAL BOUNDARIES**
The implementation exhibits exceptional mathematical rigor, clean separation of concerns, and defensive verification. No solver self-claims are trusted. However, three critical architectural gaps are identified for remediation in subsequent integration phases:
1. **Process Isolation Disparity:** Generic CP-SAT, SCIP, and typed engines execute in-process via thread pools rather than isolated subprocess workers (unlike HiGHS).
2. **Third-Party Native Licensing Terms:** SCIP wheels bundle third-party libraries (Ipopt, MUMPS, Intel runtimes) whose redistribution terms require explicit commercial owner sign-off.
3. **Ingress Accessibility for Typed Engines:** Typed problem classes (`QuadraticProblem`, `RoutingProblem`, `MinCostFlowProblem`) lack JSON-ingress adapters from the platform REST API.

---

## 2. Architectural Deconstruction & Module Review

```
                                  ┌───────────────────────────┐
                                  │      Problem Request      │
                                  │ (JSON Ingress / Typed AST)│
                                  └─────────────┬─────────────┘
                                                │
                                 ┌──────────────▼─────────────┐
                                 │   problem_features.py      │
                                 │ Structural Feature Analyze │
                                 └──────────────┬─────────────┘
                                                │
         ┌──────────────────────────────────────┼──────────────────────────────────────┐
         │                                      │                                      │
┌────────▼─────────────┐             ┌──────────▼──────────┐              ┌────────────▼──────────┐
│   EngineRegistry     │             │ performance_history │              │   SelectionPolicy     │
│ Capabilities, Specs, │             │ Verified Benchmarks │              │ Mode, Budget, Prefs   │
│ Licences & Factories │             │ p50, Sample Counts  │              │ Single/Fallback/Race  │
└────────┬─────────────┘             └──────────┬──────────┘              └────────────┬──────────┘
         │                                      │                                      │
         └──────────────────────────────────────┼──────────────────────────────────────┘
                                                │
                                 ┌──────────────▼─────────────┐
                                 │    adaptive_selector.py    │
                                 │  plan_selection() Strategy │
                                 └──────────────┬─────────────┘
                                                │
                                 ┌──────────────▼─────────────┐
                                 │ adaptive_orchestrator.py   │
                                 │ Single / Sequential / Race │
                                 └──────────────┬─────────────┘
                                                │
                 ┌──────────────────────────────┼──────────────────────────────┐
                 │                              │                              │
         ┌───────▼────────┐             ┌───────▼────────┐             ┌───────▼────────┐
         │     HiGHS      │             │     CP-SAT     │             │      SCIP      │
         │ (LP / MILP)    │             │  (Pure Int)    │             │  (Linear MILP) │
         └───────┬────────┘             └───────┬────────┘             └───────┬────────┘
                 │                              │                              │
                 └──────────────────────────────┼──────────────────────────────┘
                                                │
                                 ┌──────────────▼─────────────┐
                                 │ Independent Verification   │
                                 │ check_incumbent / Oracles  │
                                 └──────────────┬─────────────┘
                                                │
                                 ┌──────────────▼─────────────┐
                                 │      AdaptiveOutcome       │
                                 │ Retains Best Verified Plan │
                                 └────────────────────────────┘
```

### 2.1 Engine Registry (`engine_registry.py`)
- **Status:** **VERIFIED**
- **Capabilities & Registrations:**
  - `HiGHS`: Registered for `[ProblemKind.LP, ProblemKind.MILP]`. Priority 10. Default factory uses `HighsAdapter(in_process=True)`.
  - `SCIP`: Registered for `[ProblemKind.MILP]`. Priority 20. Explicitly restricted to linear MILP; pure LP is refused due to absence of LP dual rays in wrapper.
  - `CP-SAT`: Registered for `[ProblemKind.MILP]`. Priority 30. Explicitly restricted to pure integer/binary models with exact decimal scaling. `cancellable=True`.
  - `OSQP`: Registered for `[ProblemKind.QP]` under `Interface.TYPED`. Priority 10.
  - `OR-Tools Routing`: Registered for `[ProblemKind.ROUTING]` under `Interface.TYPED`. Priority 10.
  - `OR-Tools MinCostFlow`: Registered for `[ProblemKind.MIN_COST_FLOW]` under `Interface.TYPED`. Priority 10.
- **Defensive Design:**
  - `KNOWN_EXTENSIONS` explicitly records `Gurobi` and `IPOPT` as `NOT_IMPLEMENTED`. They are never counted, selectable, or falsely advertised.
  - Distribution availability checks (`importlib.metadata.version`) prevent runtime crashes if optional packages are uninstalled.

### 2.2 Structural Feature Analyzer (`problem_features.py`)
- **Status:** **VERIFIED**
- **Analysis Scope:**
  - Inspects variable types: $N_{\text{continuous}}, N_{\text{integer}}, N_{\text{binary}}$.
  - Classifies ProblemKind: Pure continuous -> `LP`; any integer/binary -> `MILP`.
  - Classifies ProblemFamily:
    - `CONTINUOUS_LP`: Continuous production planning and blending.
    - `BINARY_ASSIGNMENT`: Bipartite assignment, matching, cardinality rows ($\sum x_j \le 1$).
    - `INTEGER_BIG_M`: Indicator/big-M row structures (dwarfed binary coefficients linking integers).
    - `BINARY_GENERAL`: Knapsack, set packing/partitioning.
    - `INTEGER_GENERAL`: General discrete resource allocation.
  - Checks exact CP-SAT convertibility up front via `convert_to_cpsat` dry run.

### 2.3 Adaptive Selector (`adaptive_selector.py`)
- **Status:** **VERIFIED**
- **Decision Hierarchy:**
  1. **Mathematical Compatibility (Hard Constraint):** Only engines declaring the problem kind and passing model-level support checks (`spec.supports(ir)`) are eligible. Incompatible engines are rejected with explicit reason codes (`EXPLICIT_ENGINE_UNSUPPORTED_KIND`, `cannot represent the model`).
  2. **Explicit Preference:** If specified in `SelectionPolicy(preference=...)`, the requested engine is used or explicitly rejected. It is **never silently substituted**.
  3. **Automatic Selection (Measured History):** If multiple engines are capable, `PerformanceHistory` ranks them only when $\ge 5$ verified runs exist per candidate. Slower engines ($> 1.2\times$ median solve time) are ranked behind the leader. If history is absent or inconclusive, default registry priority applies (`DEFAULT_PRIORITY`).
  4. **Execution Mode Filter:**
     - `SINGLE`: Retains top candidate only (default mode; prevents waste).
     - `SEQUENTIAL_FALLBACK`: Retains up to 3 candidates.
     - `PARALLEL_PORTFOLIO`: Retains up to `min(portfolio_size, 4)` candidates.

### 2.4 Adaptive Orchestrator (`adaptive_orchestrator.py`)
- **Status:** **VERIFIED**
- **Execution & Budget Control:**
  - Wall-clock budget: `deadline = started + cfg.budget.deadline_seconds`.
  - Sub-solve timeout: `time_limit = min(configured_limit, remaining_budget)`.
  - Sequential Fallback: Moves to candidate $k+1$ only upon execution `FAILURE`. If an engine hits a time limit without a solution, it cascades only if `sequential_on_time_limit=True`. A verified incumbent always halts the chain.
  - Parallel Portfolio: Runs candidates concurrently in a `ThreadPoolExecutor`. The first decisive result triggers cooperative cancellation across pending peers.
  - CP-SAT Cancellation: Calls `adapter.cancel(job_id)`, invoking native OR-Tools `model.stop_search()` repeatedly until search terminates.
  - Abandonment Tracking: Engines lacking mid-solve cancellation hooks (HiGHS, SCIP in-process) are recorded in `abandoned` and allowed to terminate at their time limits without process aborts.
  - Solution Arbitration: Retains best verified solution based on objective sense ($\max$ vs $\min$), verification strength (`VERIFIED_EXACT` > `VERIFIED_NUMERICAL`), and execution speed.
  - Inconsistency Detection: If Engine A certifies infeasible while Engine B finds a verified feasible incumbent, the contradiction is captured in `conflicts`.

### 2.5 SCIP Integration & Licensing Audit (`scip_adapter.py`)
- **Status:** **IMPLEMENTED AS OPTIONAL EXTRA / PENDING LEGAL REVIEW**
- **Evaluation:**
  - PySCIPOpt 6.3.0 is configured as an optional extra: `[project.optional-dependencies] scip = ["pyscipopt>=6.3,<7"]`.
  - Licensing Footprint: PySCIPOpt is MIT. SCIP core is Apache-2.0 (since v9.0). However, the prebuilt Windows/Linux binary wheels bundle native libraries:
    - Ipopt (Eclipse Public License 2.0 — EPL-2.0)
    - MUMPS (CeCILL-C / LGPL-compatible)
    - Intel oneAPI OpenMP/Fortran runtimes
  - Governance Action: The project author appropriately documented this dependency in `SOLVER_FABRIC_ADAPTIVE.md` and set SCIP as an optional extra so that proprietary distributions do not bundle unreviewed binary licenses.

### 2.6 Specialized Typed Engines (`typed_engines.py`, `typed_problems.py`)
- **Status:** **VERIFIED**
- **Capabilities Delivered:**
  - **OR-Tools MinCostFlow:** Solves capacitated network flows in exact integer arithmetic. Solution verification runs Bellman-Ford over the residual network to independently verify the absence of negative-cost cycles. Returns `CERTIFIED_OPTIMAL`.
  - **OR-Tools Routing:** Solves TSP and Capacitated Vehicle Routing (CVRP). Evaluated as a local search heuristic. Re-walks all routes to verify capacity constraints, single-visit coverage, and depot loops. Returns `VERIFIED_FEASIBLE` (never claims mathematical optimality).
  - **OSQP:** Solves convex quadratic programs ($\frac{1}{2} x^T P x + q^T x$). Checks positive semi-definiteness ($P \succeq 0$) within $\epsilon = 10^{-9}$. Recomputes residuals and verifies numerical KKT stationarity and complementary slackness within $\epsilon = 10^{-5}$. Returns `KKT_NUMERICAL`.

---

## 3. Independent Quality Findings & Identified Risks

| Finding ID | Subsystem | Severity | Description | Recommended Remediation |
| :--- | :--- | :---: | :--- | :--- |
| **QO-P2-001** | Architecture | **Medium** | **Process Isolation Disparity:** HiGHS runs inside the bounded `SolverPool` with Windows Job Object memory caps and hard process termination. CP-SAT, SCIP, and typed engines currently run in-process on thread pools. A segmentation fault or memory leak in SCIP/OR-Tools could crash the parent service. | In Phase 4, extend the `SolverPool` subprocess JSON-IPC protocol to wrap CP-SAT and SCIP workers in separate child processes. |
| **QO-P2-002** | Licensing | **Low** | **SCIP Third-Party Redistribution Terms:** Bundled Ipopt (EPL-2.0) and MUMPS runtimes inside PySCIPOpt wheels have not received legal approval for proprietary SaaS commercialization. | Maintain SCIP strictly behind `[project.optional-dependencies] scip`. Do not bundle in production containers until legal sign-off. |
| **QO-P2-003** | API Surface | **Medium** | **Typed Problems Lack REST Ingress:** `MinCostFlowProblem`, `RoutingProblem`, and `QuadraticProblem` require direct Python instantiation and are not yet exposed via FastAPI `/api/v1/solver/*` endpoints. | Author Pydantic ingress schemas and REST endpoints for typed problems in Phase 3. |
| **QO-P2-004** | Cancellation | **Low** | **HiGHS and SCIP In-Process Cancellation:** HiGHS and SCIP lack mid-solve interrupt hooks in their Python wrappers. When running in a parallel portfolio, losing threads must run to their deadline. | Mitigated by strict time-limit bounding (`remaining_budget`) and abandonment logging. Full resolution requires child process termination in `SolverPool`. |

---

## 4. Verification Evidence & Test Execution

- **Adaptive Test Suite (`tests/test_sf_adaptive.py`):** 58 test methods, 967 lines. Tests registry specs, selection plan explainability, sequential fallback, portfolio cancellation, and conflict logging.
- **Typed Test Suite (`tests/test_sf_typed.py`):** 18 test methods, 303 lines. Tests Bellman-Ford negative cycle checking, Held-Karp routing comparisons, and OSQP KKT verification against a closed-form numpy oracle.
- **CP-SAT Test Suite (`tests/test_sf_cpsat.py`):** 152 test methods.
- **Native MILP Test Suite (`tests/test_sf_milp.py`):** 124 test methods.
- **Multi-Worker Pool Suite (`tests/test_sf_pool.py`):** 35 test methods.
- **Full Backend Test Suite:** **2,393 passed** (with `scip` extra installed).
