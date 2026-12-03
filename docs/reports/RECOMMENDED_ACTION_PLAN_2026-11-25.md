# QORVEXA Recommended Action Plan & Engineering Roadmap
**Date:** November 25, 2026  
**Author:** Antigravity (Integration, QA, Repository Governance & Product Readiness Lead)  
**Target Repository:** `Mohamed-Osama-ai7/qorvexa-core` (Private Canonical)  
**Version:** 1.0.0-EXEC  
**Classification:** Proprietary — Operational Engineering Roadmap  

---

## 1. Overview & Strategic Priorities

This action plan translates the findings of the **Engineering Readiness Audit**, **Team Contributions Audit**, and **Cross-Module Integration Review** into an actionable, prioritized engineering roadmap.

The objectives are structured into four distinct execution phases:
- **P0: Immediate Blockers & GitHub Pull Requests (Next 24–48 Hours)**
- **P1: Cross-Module Functional Integrations & Team PRs (Week 1)**
- **P2: Process Isolation, Hardening & Legal Governance (Week 2)**
- **P3: Multi-Stage Stochastic Decomposition & Factory Pilot (Month 1)**

---

## 2. P0: Immediate Blockers & GitHub Integration (24–48 Hours)

### Objective:
Safely land Phase 2 and Phase 3 in the private canonical repository `qorvexa-core` without merge conflicts, stacked-diff confusion, or CI failures.

| Task ID | Action Item | Primary Owner | Definition of Done (DoD) |
| :--- | :--- | :--- | :--- |
| **P0-1** | **Host Disk Cleanup & Pytest Temp Directory Configuration** | DevOps Lead | Free $\ge 5\text{GB}$ on Windows `C:\` or configure `pyproject.toml` with `addopts = "--basetemp=D:/pytest_temp"`. Ensure 100% of the 2,439 backend tests pass locally without `sqlite3.OperationalError: database or disk is full`. |
| **P0-2** | **Push & PR Phase 2 (Adaptive Solver Fabric)** | Mohamed Osama | Push `feat/mohamed/adaptive-solver-fabric` (`eec0acf`) to `origin`. Open PR #1 targeting `integration`. Title: `feat(solver): adaptive multi-engine solver fabric (Phase 2)`. Verify all GitHub Actions CI checks pass. |
| **P0-3** | **Review, Certify & Merge Phase 2 into `integration`** | Mohamed Osama | Reviewer conducts formal code review. Squash or merge PR #1 into `origin/integration`. Confirm clean HEAD on canonical repository. |
| **P0-4** | **Rebase, Push & PR Phase 3 (Capacitated Lot-Sizing)** | Mohamed Osama | Rebase `feat/mohamed/phase3-lot-sizing` onto updated `origin/integration`. Push to `origin`. Open PR #2 targeting `integration`. Title: `feat(planning): capacitated lot sizing with two-stage stochastic demand (Phase 3)`. Verify 46 lot-sizing tests and CI pass. |
| **P0-5** | **Merge Phase 3 & Fast-Forward `main`** | Mohamed Osama | Merge PR #2 into `origin/integration`. Fast-forward `origin/main` to `origin/integration`. Production release tagged as `v0.4.0-core`. |

---

## 3. P1: Core Cross-Module Integrations & Team Activation (Week 1)

### Objective:
Activate the remaining five domain leads to transition from architectural specifications to active, executable pull requests integrated with the Solver Fabric.

| Task ID | Action Item | Primary Owner | Definition of Done (DoD) |
| :--- | :--- | :--- | :--- |
| **P1-1** | **RAG Structure-Aware PDF Extraction PR** | Ahmed Essam | Deliver PR in `backend/src/qorvexa/industrial/knowledge/` introducing table-aware PDF parsing for machine manuals. Output validated JSON matching `ExtractedConstraintSchema`. Include $\ge 15$ unit tests. |
| **P1-2** | **RCA Anomaly Trigger $\to$ Lot-Sizing Dynamic Derating** | Beshoy | Deliver PR in `backend/src/qorvexa/industrial/rca/` mapping detected telemetry anomalies to machine capacity derating and maintenance blackouts in `lot_sizing/model.py`. Include $\ge 10$ unit tests. |
| **P1-3** | **Rolling-Horizon & Setup Carryover Extensions** | Mohamed Adel | Review Phase 3 formulation; deliver PR extending `formulation.py` with multi-period setup carryover ($y_{p,m,t-1} \cdot y_{pmt}$) and rolling-horizon lookahead windows. Include dynamic tests. |
| **P1-4** | **Multi-Agent Supervisor & Decision Approval State Machine** | Ziad | Deliver PR in `backend/src/qorvexa/industrial/agents/` implementing LangGraph / state machine supervisor. Enforce zero-actuation invariant, token budgets, and human confirmation before dispatching solvers. Include $\ge 15$ unit tests. |
| **P1-5** | **Discrete-Event Simulation (DES) Validation Harness** | Ali Motassem | Deliver PR in `backend/src/qorvexa/industrial/simulation/` implementing SimPy stochastic factory runner. Consumes `LotSizingSolution` and outputs stockout probability under random machine breakdowns. Include $\ge 12$ unit tests. |

---

## 4. P2: Subprocess Isolation, Hardening & Legal Governance (Week 2)

### Objective:
Harden the multi-solver infrastructure for enterprise stability, multi-tenant safety, and strict IP licensing compliance.

| Task ID | Action Item | Primary Owner | Definition of Done (DoD) |
| :--- | :--- | :--- | :--- |
| **P2-1** | **Out-of-Process Worker Pool for Typed Engines** | Mohamed Osama | Refactor `CP-SAT`, `SCIP`, `OSQP`, and `MinCostFlow` adapters to execute inside isolated worker processes via `SolverPool`. Enforce OS-level memory limits (e.g., 2GB per worker) and SIGKILL timeouts. |
| **P2-2** | **Cooperative Cancellation & Timeout Standardization** | Mohamed Osama | Implement unified cancellation tokens across all engines. Standardize fallback sequence behavior when an engine reaches its 90% timeout threshold. |
| **P2-3** | **SCIP Commercial Licensing Audit & Redistribution Notice** | Architecture Lead | Verify third-party libraries bundled in PySCIPOpt wheels (Ipopt, MUMPS). Ensure SCIP remains an optional extra (`pip install qorvexa[scip]`) and update legal notices in `LICENSE` and documentation. |
| **P2-4** | **Independent Verification API Reporting** | QA / Integration | Expose independent verification certificates directly in REST API responses (`/api/v1/planning/lot-sizing/solutions/{id}`), displaying raw residual norms and dual gap metrics. |
| **P2-5** | **Frontend Stochastic Scenario Tree Visualization** | UI Team | Add interactive UI component in the dashboard displaying scenario probability weights, EVPI monetary value, and stochastic recourse cost breakdowns. |

---

## 5. P3: Advanced Capabilities & Factory Validation (Month 1)

### Objective:
Scale mathematical optimization to enterprise factory dimensions and prepare for read-only shadow pilot deployments.

| Task ID | Action Item | Primary Owner | Definition of Done (DoD) |
| :--- | :--- | :--- | :--- |
| **P3-1** | **Multi-Stage Benders Decomposition (L-Shaped Method)** | Mohamed Adel & Mohamed Osama | Implement L-Shaped algorithm for two-stage and multi-stage stochastic lot sizing. Decompose master problem (setups) from subproblems (recourse), enabling solving 100+ scenario instances. |
| **P3-2** | **Non-Convex & Non-Linear Trajectory Optimization** | Research Stream | Investigate IPOPT / CasADi integration for non-linear energy tariff curves and continuous heat recovery optimization in chemical batch processing. |
| **P3-3** | **Read-Only Industrial Shadow Pilot Setup** | Ali Motassem & DevOps | Deploy QORVEXA in a secure, air-gapped on-premise container cluster connected to an industrial read-only data historian (e.g., OSIsoft PI or MQTT broker). |
| **P3-4** | **Human-Governed Operational Validation Run** | Whole Team | Conduct 14-day shadow operational run: ingest real factory telemetry, generate daily advisory production plans, evaluate operator acceptance, and benchmark against incumbent legacy ERP schedules. |

---

## 6. Responsibility & Accountability Matrix (RACI)

| Milestone / Deliverable | Mohamed Osama | Ahmed Essam | Mohamed Adel | Beshoy | Ziad | Ali Motassem |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Phase 2 & 3 GitHub PRs** | **Accountable** | Informed | Consulted | Informed | Informed | Informed |
| **Knowledge RAG Extraction** | Consulted | **Accountable** | Informed | Informed | Consulted | Informed |
| **Mathematical Formulations** | Consulted | Informed | **Accountable** | Informed | Informed | Consulted |
| **Causal RCA Anomaly Link** | Consulted | Informed | Informed | **Accountable** | Consulted | Informed |
| **Multi-Agent Governance** | Consulted | Consulted | Informed | Informed | **Accountable** | Informed |
| **DES Simulation Validation** | Consulted | Informed | Consulted | Informed | Informed | **Accountable** |
| **Process Isolation Hardening** | **Accountable** | Informed | Informed | Informed | Informed | Informed |

---

## 7. Immediate Next Steps for Mohamed Osama (Today)

1. **Clean Host Drive C:** Delete outdated pytest fixtures in `C:\Users\isco\AppData\Local\Temp\pytest-of-isco` or add `--basetemp=D:\pytest_temp` to local test scripts.
2. **Push Phase 2:**
   ```bash
   cd D:\QORVEXA\cp-sat-worktree
   git push -u origin feat/mohamed/adaptive-solver-fabric
   ```
3. **Open PR #1 on GitHub:** Title `feat(solver): adaptive multi-engine solver fabric (Phase 2)` targeting `integration`.
4. **Merge PR #1 & Rebase Phase 3:**
   ```bash
   git checkout feat/mohamed/phase3-lot-sizing
   git rebase origin/integration
   git push -u origin feat/mohamed/phase3-lot-sizing
   ```
5. **Open PR #2 on GitHub:** Title `feat(planning): capacitated lot sizing with two-stage stochastic demand (Phase 3)` targeting `integration`.
6. **Assign Team PR Targets:** Convene team sync and assign Tasks P1-1 through P1-5 to the respective domain leads.
