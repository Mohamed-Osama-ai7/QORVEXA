# QORVEXA — Integration Blockers, Risks & Governance Action Items
## Comprehensive Dependency Tracking, External Authorization Gates, Technical Risks & Owner Actions

**Document Status:** Official Integration Risk Register  
**Author:** Integration, QA & Repository Governance Lead  
**Classification:** STRICTLY PRIVATE / INTERNAL GOVERNANCE ONLY  
**Effective Date:** November 24, 2026  

---

## 1. Executive Summary

This register catalogs all active integration blockers, governance gates, technical risks, and external dependencies across QORVEXA. Every item is assigned an explicit status: **VERIFIED**, **IMPLEMENTED**, **IN PROGRESS**, **BLOCKED**, or **RECOMMENDED**.

---

## 2. Master Blocker & Risk Register

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                 QORVEXA Master Risk & Blocker Matrix                        │
├────┬─────────────────────────────┬─────────────┬───────────┬────────────────┤
│ ID │ Item Description            │ Category    │ Severity  │ Current Status │
├────┼─────────────────────────────┼─────────────┼───────────┼────────────────┤
│ B1 │ SCIP Third-Party Licensing  │ Governance  │ Medium    │ BLOCKED        │
│ B2 │ Vercel Staging OAuth Link   │ Deployment  │ High      │ BLOCKED        │
│ B3 │ Human Team Member Invites   │ Team/Gov    │ Medium    │ PENDING        │
│ B4 │ Process Isolation Disparity │ Reliability │ Medium    │ RECOMMENDED    │
│ B5 │ Typed Engines REST Ingress  │ API Surface │ Low       │ IN PROGRESS    │
│ B6 │ Phase 3 Lot-Sizing Merge    │ Engineering │ Medium    │ IN PROGRESS    │
└────┴─────────────────────────────┴─────────────┴───────────┴────────────────┘
```

---

## 3. Detailed Item Breakdown & Owner Actions

### Blocker B1: SCIP Third-Party Native Redistribution Terms
- **Status:** **BLOCKED (Requires Owner / Legal Authorization)**
- **Technical Context:**
  - PySCIPOpt 6.3.0 wraps SCIP 10.0 (Apache-2.0).
  - Prebuilt binary wheels bundle third-party native libraries:
    - Ipopt (Eclipse Public License 2.0 — EPL-2.0)
    - MUMPS (CeCILL-C / LGPL-compatible)
    - Intel oneAPI OpenMP/Fortran runtimes
  - Redistribution terms for these native libraries in a commercial proprietary deployment have not been approved.
- **Current Mitigation:**
  - SCIP is placed behind `[project.optional-dependencies] scip = ["pyscipopt>=6.3,<7"]`.
  - Without the extra, the engine registry reports SCIP as `available = False`. Automatic selection skips it, and explicit requests are rejected cleanly with `EXPLICIT_ENGINE_UNUSABLE`.
- **Required Owner Action:** Repository owner Mohamed Osama must review and formally approve or decline commercial bundling of SCIP native dependencies.

---

### Blocker B2: Vercel Staging Deployment Connection
- **Status:** **BLOCKED (Requires External Owner Dashboard Action)**
- **Technical Context:**
  - The live demo URL `https://qorvexa-delta.vercel.app` (Deployment `dpl_EdrxWmEFnL88DY3fEqK6Dw4ex5ki`, project `prj_FcPqvF4EDiQ3D5XlvTuLwacPOqx6`) is currently serving the Public Lab Preview showcase.
  - Automatic continuous deployment from `Mohamed-Osama-ai7/qorvexa-core` `integration` branch requires GitHub App OAuth permissions in the Vercel dashboard.
- **Strict Governance Rule:**
  - Automated tools cannot authenticate external SaaS OAuth flows.
  - Level 4 (Full Mission Complete) is withheld until this owner step is completed.
- **Required Owner Action:**
  1. Log into [Vercel Dashboard](https://vercel.com).
  2. Navigate to project `qorvexa` -> `Settings` -> `Git`.
  3. Authorize the GitHub App connection to `Mohamed-Osama-ai7/qorvexa-core`.
  4. Set production branch to `main` and preview/staging trigger to `integration`.

---

### Blocker B3: Human Team Member GitHub Onboarding
- **Status:** **PENDING (Owner Invitation Action)**
- **Technical Context:**
  - In accordance with the audited Three-Tier Contribution Scoring Methodology, human members Mohamed Adel, Beshoy, Ziad, and Ali Motassem contributed to Tier 2 architectural and research specifications.
  - Their Tier 3 forward workstream allocations in `TEAM_WORKSTREAMS.md` await verified personal pull requests to transition into Tier 1 implementation credit.
- **Required Owner Action:** Repository owner Mohamed Osama must send GitHub repository invitations for `qorvexa-core` to the four human team members.

---

### Blocker B4: Process Isolation Disparity across Solver Engines
- **Status:** **RECOMMENDED (Scheduled for Phase 4)**
- **Technical Context:**
  - HiGHS operates inside the bounded `SolverPool` with subprocess isolation, JSON-IPC pipes, and Windows Job Object memory caps.
  - CP-SAT, SCIP, and typed engines (OSQP, MinCostFlow, Routing) currently execute in-process via a `ThreadPoolExecutor`.
  - While CP-SAT supports mid-solve cancellation via `stop_search()`, a native segmentation fault or unbounded memory allocation in SCIP/OR-Tools could compromise the backend process.
- **Recommended Remediation:**
  - In Phase 4, extend the `SolverPool` architecture to support multi-engine worker executables, enabling subprocess isolation and OS memory caps across all engines.

---

### Blocker B5: Typed Engines REST Ingress Surface
- **Status:** **IN PROGRESS / RECOMMENDED**
- **Technical Context:**
  - `MinCostFlowProblem`, `RoutingProblem`, and `QuadraticProblem` are fully functional and independently verified in Python code (`typed_engines.py`).
  - However, they lack corresponding FastAPI `/api/v1/solver/*` ingress endpoints and Pydantic request models.
- **Recommended Remediation:**
  - Author REST API endpoints exposing typed solvers to the frontend workbench.

---

### Blocker B6: Phase 3 Capacitated Lot-Sizing Integration
- **Status:** **IN PROGRESS (Claude Active Implementation)**
- **Technical Context:**
  - Claude is actively developing Phase 3 (`backend/src/qorvexa/industrial/lot_sizing/`) on branch `feat/mohamed/phase3-lot-sizing` in worktree `D:\QORVEXA\cp-sat-worktree`.
  - Modules include `model.py`, `formulation.py`, `methods.py`, `solve.py`, `verify.py`, `stochastic.py`, and `bench_lot_sizing.py`.
- **Coordination Protocol:**
  - Integration Lead monitors progress without interfering or modifying Claude's active files.
  - Once Claude completes implementation, commits, and opens the branch for review, the Integration Lead will perform an independent verification audit and execute a safe fast-forward/merge into `qorvexa-core:integration`.
