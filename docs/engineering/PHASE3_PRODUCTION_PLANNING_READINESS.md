# QORVEXA — Phase 3 Production Planning Readiness & Commercial Architecture Review
## Mathematical Formulation Scope, Realistic Industrial Requirements, 7-Stage Architectural Separation & Commercial Decision-Support Readiness

**Document Status:** Formal Engineering Audit & Architecture Specification  
**Author:** Integration, QA & Repository Governance Lead  
**Reference Document:** `docs/qorvexa/PRODUCTION_PLANNING.md`  
**Classification:** STRICTLY PRIVATE / INTERNAL GOVERNANCE ONLY  
**Effective Date:** November 24, 2026  

---

## 1. Executive Summary

This readiness audit reviews the existing production planning documentation (`docs/qorvexa/PRODUCTION_PLANNING.md`) and evaluates QORVEXA's architectural capability to formulate, solve, verify, and deliver commercial-grade industrial production-planning solutions.

### Key Audit Findings:
1. **Existing Baseline Scope:** `docs/qorvexa/PRODUCTION_PLANNING.md` currently describes a single-period continuous Linear Programming (LP) formulation slice (`backend/src/qorvexa/industrial/production_planning/`). It explicitly notes: *"Integer/binary, setup, lot size, sequencing, scheduling, nonlinear and unit-conversion keys are refused with UNSUPPORTED_FEATURE."*
2. **Industrial Reality Gap:** Real manufacturing plants (e.g., consumer goods, dairy, metalworking, cables) cannot be managed using pure continuous single-period LPs. They require **Capacitated Multi-Period Lot Sizing (CLSP)** with setup costs, discrete batching, machine changeovers, inventory balance, time-of-use energy tariffs, maintenance windows, and stochastic demand.
3. **Emerging Phase 3 Implementation:** Claude's active Phase 3 engineering (`backend/src/qorvexa/industrial/lot_sizing/`) directly addresses this gap by implementing multi-period, multi-machine capacitated lot-sizing with setup times/costs, time-of-use energy tariffs, maintenance blackout windows, and two-stage stochastic programming (VSS/EVPI).
4. **Architectural Separation:** The platform rigorously enforces a **7-stage architectural separation** that decouples domain understanding from solver execution, guaranteeing that optimization remains strictly advisory, verifiable, and governed.

---

## 2. Realistic Industrial Production Planning Requirements Matrix

To support commercial manufacturing deployments, QORVEXA must span ten foundational mathematical and operational capabilities:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│               Industrial Production Planning Capabilities                   │
├────┬─────────────────────────────┬──────────────────┬──────────────────────┤
│ #  │ Industrial Requirement      │ Baseline (M4)    │ Phase 3 Lot-Sizing   │
├────┼─────────────────────────────┼──────────────────┼──────────────────────┤
│ 1  │ Multi-Product Allocation    │ Implemented (LP) │ Implemented (MILP)   │
│ 2  │ Multi-Machine Routing       │ Single aggregate │ Multi-machine lines  │
│ 3  │ Setup Times & Changeovers   │ REFUSED          │ Binary setup $y_{pmt}$│
│ 4  │ Multi-Period Inventory      │ REFUSED          │ Balance $I_{t-1}+x-d$ │
│ 5  │ Sequence-Dependent Setups   │ REFUSED          │ Target (CP-SAT/VRP)  │
│ 6  │ Bill of Materials (BOM)     │ Single level     │ Multi-echelon flow   │
│ 7  │ Time-of-Use (TOU) Energy    │ Constant cost    │ Tariff pricing tiers │
│ 8  │ Maintenance Windows         │ Static capacity  │ Blackout calendar    │
│ 9  │ Labor & Shift Constraints   │ REFUSED          │ Operator-hour caps   │
│ 10 │ Demand Uncertainty          │ Deterministic    │ Two-stage stochastic │
└────┴─────────────────────────────┴──────────────────┴──────────────────────┘
```

### 2.1 Mathematical Formulation of Capacitated Lot Sizing (CLSP)
For product $p \in P$, machine $m \in M$, and planning period $t \in \{1, \dots, T\}$:

$$\min \sum_{t=1}^T \sum_{p \in P} \left[ \sum_{m \in M} \left( c_{pmt} x_{pmt} + s_{pmt} y_{pmt} \right) + h_{pt} I_{pt} + \pi_{pt} S_{pt} \right] + \sum_{t=1}^T e_t \cdot \text{Energy}_t$$

**Subject to:**
1. **Inventory Flow Conservation:**
   $$I_{p, t-1} + \sum_{m \in M} x_{pmt} - I_{pt} + S_{pt} - S_{p, t-1} = d_{pt} \quad \forall p, t$$
2. **Machine Capacity with Setup Times:**
   $$\sum_{p \in P} \left( a_{pm} x_{pmt} + \sigma_{pm} y_{pmt} \right) \le \text{Cap}_{mt} \cdot \alpha_{mt} \quad \forall m, t$$
   where $\alpha_{mt} \in [0, 1]$ represents dynamic availability after maintenance blackouts.
3. **Setup Forcing Invariant:**
   $$x_{pmt} \le M_{pmt} \cdot y_{pmt}, \quad y_{pmt} \in \{0, 1\}$$
4. **Labor and Skill Bounds:**
   $$\sum_{p \in P} \sum_{m \in M} l_{pm} x_{pmt} \le \text{LaborHours}_t \quad \forall t$$

---

## 3. Seven-Stage Architectural Separation Review

To prevent architectural collapse where solvers dictate domain models, QORVEXA enforces an uncompromising seven-stage pipeline:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                 QORVEXA Seven-Stage Architecture Pipeline                   │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                       │
           ┌───────────────────────────▼───────────────────────────┐
           │ 1. Industrial Problem Understanding                   │
           │ (Assets, Digital Passports, MES/ERP inputs, Units)    │
           └───────────────────────────┬───────────────────────────┘
                                       │
           ┌───────────────────────────▼───────────────────────────┐
           │ 2. Mathematical Problem Formulation                   │
           │ (Pydantic Domain Specs, Exact Decimals, Lin/Quad/MIP) │
           └───────────────────────────┬───────────────────────────┘
                                       │
           ┌───────────────────────────▼───────────────────────────┐
           │ 3. Optimization Method Selection                      │
           │ (Deterministic MIP vs. Stochastic DE vs. Heuristic)   │
           └───────────────────────────┬───────────────────────────┘
                                       │
           ┌───────────────────────────▼───────────────────────────┐
           │ 4. Solver Engine Selection                            │
           │ (EngineRegistry, Feature Analyzer, Benchmark History) │
           └───────────────────────────┬───────────────────────────┘
                                       │
           ┌───────────────────────────▼───────────────────────────┐
           │ 5. Execution Orchestration                            │
           │ (AdaptiveOrchestrator, Single/Fallback/Portfolio, IPC)│
           └───────────────────────────┬───────────────────────────┘
                                       │
           ┌───────────────────────────▼───────────────────────────┐
           │ 6. Independent Verification                           │
           │ (check_incumbent, Flow/KKT Oracles, Sense Check)      │
           └───────────────────────────┬───────────────────────────┘
                                       │
           ┌───────────────────────────▼───────────────────────────┐
           │ 7. Decision Intelligence & Advisory Delivery          │
           │ (Explainable Reports, Pareto Front, ZERO Actuation)   │
           └───────────────────────────────────────────────────────┘
```

1. **Stage 1: Industrial Problem Understanding:** Ingests factory truth (machines, lines, maintenance schedules, unit definitions) from MES/ERP systems. Rejects unvalidated or ambiguous units.
2. **Stage 2: Mathematical Problem Formulation:** Compiles domain data into exact mathematical specifications. Uses exact `Decimal` types to eliminate floating-point rounding errors during ingress.
3. **Stage 3: Optimization Method Selection:** Evaluates problem characteristics to pick the mathematical paradigm (e.g., Deterministic Equivalent Formulation for two-stage stochastic demand vs. Deterministic CLSP).
4. **Stage 4: Solver Engine Selection:** Decoupled from method selection. The `AdaptiveSelector` matches problem features against `EngineRegistry` and historical benchmark data (`PerformanceHistory`) to route to HiGHS, SCIP, or CP-SAT.
5. **Stage 5: Execution Orchestration:** Executes the selected engine under strict wall-clock and memory budgets. Enforces timeout recovery, fallback cascades, and parallel portfolio cancellation.
6. **Stage 6: Independent Verification:** External checkers evaluate constraint residuals, integrality tolerances, and objective sums without trusting the solver's self-reported "optimal" flag.
7. **Stage 7: Decision Intelligence:** Packages verified results into human-governed advisory reports. Computes utilization, bottleneck shadow prices, and trade-off curves. Operates under an absolute **read-only / zero-actuation invariant**.

---

## 4. Commercial Product Readiness & First Use Cases

### 4.1 First Realistic Industrial Use Cases
1. **Cairo Food Production (Dairy & Beverage Packaging):**
   - *Problem:* 8 continuous filling lines packaging 30 SKU variants. High changeover washdown times (CIP cleaning takes 2 hours between allergen/flavor switches).
   - *QORVEXA Value:* CLSP multi-machine lot sizing minimizes CIP downtime, shaving up to 18% of changeover losses while meeting daily store fulfillment dates.
2. **Alexandria Cable Manufacturing (Wire Drawing & Extrusion):**
   - *Problem:* Heavy extrusion lines subject to time-of-use industrial electricity tariffs (peak power rates from 18:00 to 22:00) and strict die-changeover sequences.
   - *QORVEXA Value:* Energy-aware production lot-sizing shifts high-draw extrusion runs into off-peak hours and batches identical gauge orders, reducing monthly electrical tariff penalties.

### 4.2 Commercial Boundary Attestation
- **Advisory Operational Boundary:** QORVEXA generates actionable schedules and decision packages for operations managers. It contains **zero PLC write drivers, zero SCADA control loops, and zero autonomous machine overrides**. Physical implementation requires explicit human review and sign-off.
- **Traceable Decision Provenance:** Every production plan records full cryptographic hashes (`model_sha256`, `ir_sha256`, input provenance) and audit logs, ensuring complete regulatory compliance.
