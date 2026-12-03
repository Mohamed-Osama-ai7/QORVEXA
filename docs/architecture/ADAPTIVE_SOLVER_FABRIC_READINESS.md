# QORVEXA — Adaptive Solver Selection & Orchestration Blueprint
## Architectural Specification, Multi-Paradigm Solver Capabilities, Unified Verification & Integration Roadmap

**Document Status:** Approved Forward Engineering Blueprint  
**Classification:** STRICTLY PRIVATE / INTERNAL GOVERNANCE ONLY  
**Effective Date:** November 24, 2026  
**Target Repository:** `Mohamed-Osama-ai7/qorvexa-core`  
**Target Subsystem:** `backend/src/qorvexa/solver_fabric/`  
**Prerequisite Milestones:** Solver Fabric LP (M4-WP1), Bounded Multi-Worker Pool (`632d626`), Native MILP Support (`c211ed2`, `3ed844b`), CP-SAT Integration (`ce8ba76`, `ad0479d`)

---

## 1. Executive Summary & Vision

The QORVEXA Solver Fabric has successfully achieved its initial milestones:
1. **HiGHS Simplex/Interior LP:** Canonical LP solving with strict dual bound and complementary slackness verification.
2. **Bounded Multi-Worker Solver Pool:** Subprocess isolation with JSON-IPC protocol, timeout cancellation, and Windows Job Object memory caps.
3. **Native MILP Support:** HiGHS branch-and-cut integration with sense-aware dual bound verification, exact relative MIP gap calculation, and raw candidate preservation.
4. **Google OR-Tools CP-SAT Integration:** Capability-based routing, exact overflow-checked integer scaling, and discrete scheduling modeling.

The next major phase of QORVEXA is **Adaptive Solver Selection & Orchestration**.

In complex manufacturing and logistics environments, no single optimization paradigm dominates across all problem classes. Continuous supply chain resource allocation requires high-throughput Linear Programming; discrete machine scheduling and shift allocation demand Constraint Programming over finite domains; energy dispatch and speed curves require Quadratic Programming; fleet delivery demands specialized vehicle routing heuristics; and plant material routing requires specialized network flow algorithms.

The mission of Adaptive Solver Selection is to establish a **multi-paradigm solver federation** that:
- Ingests problems formulated in a canonical, high-level intermediate representation (**Problem IR**).
- Automatically analyzes mathematical structure, constraint types, variable domains, and scale.
- Adaptively routes the problem to the optimal solver backend (or executes concurrent solver races).
- Subject every candidate solution to **independent, solver-agnostic mathematical verification** before returning results to industrial decision-makers.

---

## 2. Multi-Solver Landscape & Mathematical Capabilities

QORVEXA targets a federated suite of six specialized mathematical solvers:

```
                    ┌──────────────────────────────────────────────┐
                    │          QORVEXA Problem IR                  │
                    │   (Variables, Domains, Objectives, Graphs)   │
                    └──────────────────────┬───────────────────────┘
                                           │
                        ┌──────────────────▼──────────────────┐
                        │   Adaptive Classifier & Router       │
                        │ (Linearity, Integrality, Topology)   │
                        └───────┬──────────────┬───────────────┘
                                │              │
            ┌───────────────────┼──────────────┼───────────────────┐
            │                   │              │                   │
    ┌───────▼───────┐   ┌───────▼───────┐ ┌────▼────────┐  ┌───────▼───────┐
    │     HiGHS     │   │ OR-Tools      │ │    SCIP     │  │     OSQP      │
    │  (LP / MILP)  │   │ CP-SAT        │ │   (MINLP)   │  │   (Convex QP) │
    └───────┬───────┘   └───────┬───────┘ └────┬────────┘  └───────┬───────┘
            │                   │              │                   │
            │   ┌───────────────▼──────────────▼──────────────┐    │
            │   │      OR-Tools Routing & Network Flows       │    │
            │   │          (VRP, TSP, Min-Cost Flow)          │    │
            │   └──────────────────────┬──────────────────────┘    │
            │                          │                           │
            └───────────────────►──────┴──────◄────────────────────┘
                                       │
                    ┌──────────────────▼──────────────────┐
                    │   Independent Verification Engine   │
                    │   (Residuals, Bounds, Gaps, Safety) │
                    └──────────────────┬──────────────────┘
                                       │
                    ┌──────────────────▼──────────────────┐
                    │ Verified Advisory Decision Package  │
                    │  (Strictly Advisory / Zero Writes)  │
                    └─────────────────────────────────────┘
```

### 2.1 HiGHS (Linear & Mixed-Integer Linear Programming)
- **Mathematical Formulations:**
  $$\min c^T x \quad \text{s.t.} \quad L \le A x \le U, \quad l \le x \le u, \quad x_j \in \mathbb{Z} \text{ for } j \in I$$
- **Strengths:** State-of-the-art dual simplex, primal simplex, and interior point algorithms for large-scale continuous LPs; highly optimized branch-and-cut for standard MILP.
- **Industrial Workloads:** Enterprise production planning, master supply planning, materials requirement planning (MRP), raw material blending.
- **Status in QORVEXA:** Fully implemented, verified, and operational (`highs_adapter.py`, `milp_verify.py`).

### 2.2 Google OR-Tools CP-SAT (Constraint Programming over Finite Domains)
- **Mathematical Formulations:**
  Satisfiability and optimization over bounded integer variables using SAT-based lazy clause generation, disjunctive intervals, and cumulative resources:
  $$\text{IntervalVar}(s, d, e), \quad \text{NoOverlap}(\{I_1, \dots, I_k\}), \quad \sum \text{Demand}_k(t) \le \text{Capacity}$$
- **Strengths:** Exact integer arithmetic (zero floating-point drift); superior performance on tight combinatorial constraints, sequence-dependent setup times, and disjunctive machine sequencing.
- **Industrial Workloads:** Assembly line job-shop scheduling, maintenance shift rostering, furnace changeover sequencing, bottling line changeover minimization.
- **Status in QORVEXA:** Backend adapter, integer scaling, and capability routing merged (`cpsat_adapter.py`, `cpsat_conversion.py`, commit `ad0479d`).

### 2.3 SCIP (Solving Constraint Integer Programs — Non-Linear / MINLP)
- **Mathematical Formulations:**
  $$\min f(x) \quad \text{s.t.} \quad g_i(x) \le 0, \quad x_j \in \mathbb{Z} \text{ for } j \in I$$
  where $f(x)$ or $g_i(x)$ are non-linear or non-convex algebraic expressions.
- **Strengths:** Global optimization for non-linear mixed-integer problems using spatial branch-and-bound, constraint propagation, and convex relaxations.
- **Industrial Workloads:** Chemical reaction yield optimization, non-linear pressure drop in steam/pneumatic distribution networks, non-linear power-loss curves in industrial furnaces.
- **Status in QORVEXA:** Target for Phase 2 integration via PySCIPOpt.

### 2.4 OSQP (Operator Splitting Quadratic Program)
- **Mathematical Formulations:**
  $$\min \frac{1}{2} x^T P x + q^T x \quad \text{s.t.} \quad l \le A x \le u$$
  where $P$ is positive semi-definite ($P \succeq 0$).
- **Strengths:** Alternating Direction Method of Multipliers (ADMM); extreme execution speed (sub-millisecond solving); robust to ill-conditioned constraints; warm-starting capabilities.
- **Industrial Workloads:** Quadratic tracking error minimization, real-time energy peak shaving, dynamic ramp-rate smoothing for heavy compressors, continuous inventory smoothing.
- **Status in QORVEXA:** Target for Phase 2 integration via `osqp` Python bindings.

### 2.5 Google OR-Tools Routing Library (VRP / TSP)
- **Mathematical Formulations:**
  Capacitated Vehicle Routing Problem with Time Windows (CVRPTW), Pickup and Delivery, and Open Routing:
  $$\min \sum c_{ij} x_{ij} \quad \text{s.t.} \quad \text{TimeWindows}, \quad \text{Capacity}, \quad \text{DriverBreaks}$$
- **Strengths:** Highly engineered local search heuristics (Guided Local Search, Simulated Annealing, Tabu Search) tailored specifically for distance matrices, transit times, and vehicle fleets.
- **Industrial Workloads:** Factory intralogistics (AGV dispatching between warehouse and assembly stations), finished goods dispatch, inter-facility transfer routing.
- **Status in QORVEXA:** Target for Phase 3 integration via `ortools.constraint_solver`.

### 2.6 Google OR-Tools Network / Min-Cost Flow
- **Mathematical Formulations:**
  $$\min \sum_{(u,v) \in E} c_{uv} f_{uv} \quad \text{s.t.} \quad \sum_v f_{uv} - \sum_v f_{vu} = b_u, \quad 0 \le f_{uv} \le C_{uv}$$
- **Strengths:** Strongly polynomial network simplex and push-relabel algorithms running in $O(V^2 E \log V)$ time; orders of magnitude faster than general LP solvers on network topologies.
- **Industrial Workloads:** Multi-echelon inventory replenishment, piped fluid distribution networks, warehouse pallet slot allocation, bipartite worker-station matching.
- **Status in QORVEXA:** Target for Phase 3 integration via `ortools.graph`.

---

## 3. Six Architectural Requirements & Gap Analysis

To unify these multi-paradigm solvers into a production-grade industrial fabric, six core architectural capabilities must be established:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                       Six Core Architectural Gaps                           │
├────────────────────────────────┬────────────────────────────────────────────┤
│ 1. Unified Solver Contract     │ Standardized Protocol, Result Schema &     │
│                                │ Capability Matrix                          │
├────────────────────────────────┼────────────────────────────────────────────┤
│ 2. Automated Capability Router │ Structural Inspection (Linearity, Domains, │
│                                │ Graph Properties)                          │
├────────────────────────────────┼────────────────────────────────────────────┤
│ 3. Canonical Problem IR        │ High-Level AST Decoupling Problem from     │
│                                │ Solver Engines                             │
├────────────────────────────────┼────────────────────────────────────────────┤
│ 4. Unified Verification Engine │ Independent Mathematical Checkers (Primal, │
│                                │ Dual, Integrality)                         │
├────────────────────────────────┼────────────────────────────────────────────┤
│ 5. Multi-Criteria Budgets      │ Per-Solver Timeouts, Memory Caps &         │
│                                │ Fallback Cascades                          │
├────────────────────────────────┼────────────────────────────────────────────┤
│ 6. Comparative Benchmarking    │ Standardized Datasets (Cairo Food,         │
│                                │ Alexandria Cable, MIPLIB)                  │
└────────────────────────────────┴────────────────────────────────────────────┘
```

### Gap 1: Unified Solver Contract Protocol
- **Current State:** `SolverAdapter` protocol exists in `backend/src/qorvexa/solver_fabric/contracts.py`, currently implemented by `HighsAdapter` and `CpSatAdapter`.
- **Requirement:** Generalize the contract to support non-linear constraints, interval variables, and network structures:
  ```python
  class UnifiedSolverAdapter(Protocol):
      @property
      def solver_id(self) -> str: ...
      @property
      def capabilities(self) -> SolverCapabilities: ...
      def solve(self, problem: ProblemIR, config: SolverRunConfig) -> SolverRunResult: ...
  ```
- **Capability Matrix:** Formally record what each solver supports (continuous variables, integer variables, quadratic terms, interval constraints, quadratic constraints, multi-objective, dual values, infeasibility certificates).

### Gap 2: Automatic Capability Discovery & Problem IR Classifier
- **Current State:** `solver_router.py` performs basic branching between HiGHS and CP-SAT based on variable integrality and scaling tolerance.
- **Requirement:** Comprehensive structural AST analyzer:
  - Count and classify variables ($N_{\text{continuous}}, N_{\text{integer}}, N_{\text{binary}}$).
  - Inspect objective function (Linear, Quadratic $x^T P x$, Disjunctive makespan, Piecewise-linear).
  - Inspect constraint matrix (Sparsity, Network topology, Non-linear expressions, Interval overlaps).
  - Output recommended solver execution strategy: `PRIMARY`, `FALLBACK`, or `PORTFOLIO_CONCURRENT`.

### Gap 3: Canonical Intermediate Representation (Problem IR)
- **Current State:** `CanonicalLp` represents sparse matrices ($A, b_l, b_u, c, x_l, x_u$) with optional integer index set.
- **Requirement:** Extensible Problem IR schema:
  - `ProblemIR` containing:
    - `variables`: List of typed variable declarations (`Continuous`, `Integer`, `Binary`, `Interval`).
    - `objectives`: List of weighted objective expressions (support multi-objective Lexicographic / Pareto).
    - `linear_constraints`: Sparse CSR matrix format for high throughput.
    - `quadratic_constraints`: Sparse representation of $x^T Q_k x + a_k^T x \le b_k$.
    - `disjunctive_constraints`: Interval constraints for machine scheduling (`NoOverlap`, `Cumulative`).
    - `network_graph`: Node supplies and directed edge capacities/costs.

### Gap 4: Unified Independent Verification Engine
- **Current State:** `verify_lp_solution()` verifies continuous LPs; `milp_verify.py` verifies sense-aware dual bounds and relative MIP gaps for HiGHS MILP.
- **Requirement:** Comprehensive verification pipeline independent of any solver self-reports:
  1. **Primal Feasibility Verification:** Compute exact residuals:
     $$r_i = \sum_{j} A_{ij} x_j^* - b_i \quad \implies \quad \max_i |r_i| \le \epsilon_{\text{feas}}$$
  2. **Integrality Verification:** Check each integer variable:
     $$\forall j \in I, \quad |x_j^* - \text{round}(x_j^*)| \le \epsilon_{\text{int}} \quad (10^{-6})$$
  3. **Sense-Aware Bound Sanity:**
     - For $\min$, $\text{DualBound} \le \text{PrimalObjective} + \epsilon_{\text{bound}}$.
     - For $\max$, $\text{DualBound} \ge \text{PrimalObjective} - \epsilon_{\text{bound}}$.
  4. **Schedule Non-Overlap Check:** For CP-SAT scheduling solutions, verify that no two tasks on the same resource have overlapping intervals $[s_k, s_k + d_k)$.
  5. **Network Flow Conservation Check:** For flow solutions, verify $\sum_{\text{in}} f = \sum_{\text{out}} f$ at every non-terminal node.

### Gap 5: Multi-Criteria Resource & Time Budgets
- **Current State:** Subprocess execution with wall-clock timeout and Windows Job Object memory limits in `pool.py`.
- **Requirement:** Solver portfolio orchestration:
  - **Fallback Cascading:** Attempt fast exact solver with short budget (e.g., HiGHS with 5s timeout); on timeout or numerical difficulty, cascade to CP-SAT with 20s budget; on timeout, cascade to decomposition heuristic.
  - **Concurrent Portfolio Racing:** On multi-core worker nodes, launch HiGHS and CP-SAT concurrently in separate worker processes; terminate the trailing solver as soon as the first solver returns a verified optimal or within-gap solution.
  - **Cooperative Cancellation:** Propagate task cancellation tokens to child solver threads.

### Gap 6: Benchmark & Verification Infrastructure
- **Current State:** Synthetic benchmarks in `backend/benchmarks/solver_milp/`.
- **Requirement:** Industry-grounded empirical benchmark suite:
  - **Cairo Food Benchmark:** Continuous LP and mixed-integer dairy packaging line allocation.
  - **Alexandria Cable Benchmark:** Discrete changeover minimization with sequence-dependent die replacement.
  - **Netlib LP & MIPLIB 2017 Selection:** Standardized open benchmarks for regression tracking.
  - Continuous benchmark reporting in CI tracking solve time, memory peak, and verification pass rate.

---

## 4. Integration with QORVEXA Four Core Engines

The Adaptive Solver Fabric directly serves the platform's overarching architecture:

1. **Workflow Orchestration Engine (OSCO):**
   - Optimization-Simulation Coordination (OSCO) submits candidate schedules generated by the Solver Fabric to the Discrete-Event Simulation (DES) twin for stochastic validation (e.g., machine breakdown injection, micro-stoppages).
   - If simulation reveals bottleneck starvation, OSCO generates updated constraint boundaries and reinvokes the Solver Fabric.
2. **Digital Twin Simulation Engine:**
   - Supplies calibrated machine cycle times, failure distributions, and changeover matrices directly into the Problem IR.
3. **Industrial Knowledge Map & Ontology:**
   - Translates human operational context (e.g., "Compressor 2 is overheating") into mathematical problem perturbations (e.g., reduce capacity bound $C_{\text{comp2}} \le 0.70 \times C_{\text{nom}}$).
4. **Advisory Human Decision-Support Interface:**
   - Enforces the absolute **zero physical actuation safety invariant**. All solver outputs are presented as human-readable decision packages with transparent trade-offs, Pareto frontiers, and sensitivity analyses.

---

## 5. Phased Implementation Roadmap

| Phase | Milestone | Scope & Deliverables | Target Timeline |
| :---: | :--- | :--- | :---: |
| **Phase 1** | **Foundations (Complete)** | Bounded Worker Pool, HiGHS Simplex LP, Native MILP Support, CP-SAT OR-Tools Backend, Relative MIP Gap Verification | **Delivered (Nov 2026)** |
| **Phase 2** | **Unified Problem IR & OSQP** | Extensible `ProblemIR` AST schema, Convex Quadratic Programming via OSQP adapter, automated problem structure classifier | **Sprint 1 (Dec 2026)** |
| **Phase 3** | **Network & Routing Federation** | OR-Tools Min-Cost Flow and CVRPTW routing adapters, interval scheduling verification, fallback cascades | **Sprint 2 (Jan 2027)** |
| **Phase 4** | **SCIP MINLP & Portfolio Race** | SCIP non-linear adapter, concurrent solver race execution in multi-worker pool, benchmark suite publication | **Sprint 3 (Feb 2027)** |

---

## 6. Verification and Acceptance Standards

Before any new solver adapter or orchestration strategy is merged into `qorvexa-core`:
1. **100% Independent Verification:** Every solution must pass external mathematical feasibility checks before delivery.
2. **Zero Infeasibility Hallucinations:** When a problem is reported infeasible, an Irreducible Infeasible Subsystem (IIS) or Farkas dual ray must be computed where supported.
3. **Subprocess Isolation:** Solvers must execute inside the bounded worker pool; a solver crash (segmentation fault or out-of-memory) must never crash the FastAPI backend service.
4. **Deterministic Reproducibility:** Every solve run must record random seed, solver version, parameter settings, and execution telemetry in the audit log.
