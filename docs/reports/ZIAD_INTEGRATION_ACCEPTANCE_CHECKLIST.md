# QORVEXA — Ziad Integration Acceptance Checklist & Action Gates
**Date:** November 25, 2026  
**Auditor:** Antigravity (Integration & Repository Governance Lead)  
**Target Repository:** `Mohamed-Osama-ai7/qorvexa-core` (Private Canonical)  
**Subject:** Staged Integration Gates for Ziad's Multi-Agent Orchestration & Governance  
**Report Version:** 1.0.0-FINAL  
**Classification:** Proprietary — Operational Integration Checklist  

---

## 1. Overview & Acceptance Criteria

This checklist defines the strict, non-negotiable engineering gates required before Ziad’s Multi-Agent Orchestration & Governance contribution can be merged into `origin/integration` of the private canonical repository `qorvexa-core`.

Every gate must be explicitly verified and signed off by the Integration Lead (Mohamed Osama).

---

## 2. Gate 0: Git Remotes & Security Containment

- [ ] **0.1 Remote Retargeting:** Ensure Ziad's local git remotes point exclusively to the private canonical repository:
  ```bash
  git remote set-url origin https://github.com/Mohamed-Osama-ai7/qorvexa-core.git
  ```
- [ ] **0.2 Branch Deletion from Public Showcase:** Once the branches are pushed to `qorvexa-core`, delete the 12 exposed feature branches from the public repository `Mohamed-Osama-ai7/QORVEXA`:
  - `feat/ziad/*`
  - `docs/ziad/*`
  - `fix/ziad/*`
- [ ] **0.3 No Public Secrets Verification:** Re-verify that no commit in the chain contains production credentials, private keys, or customer connection strings. (Audit verified synthetic test tokens only).

---

## 3. Gate 1: Core Runtime & Schema Contracts (Slice 1)

**Components:** `contracts.py`, `capabilities.py`, `runtime.py`, `test_agent_runtime.py`, `test_agent_parallel.py`

- [ ] **1.1 Zero-Actuation Permission Whitelist:** Confirm `_ADVISORY_PERMISSIONS` in `capabilities.py` strictly restricts registered capabilities to:
  - `Permission.ANOMALY_READ`
  - `Permission.ASSET_READ`
  - `Permission.INCIDENT_READ`
  - `Permission.AUDIT_READ`
  Any attempt to register write permissions must raise `ValueError`.
- [ ] **1.2 Payload Bounds & Canonical Hashing:** Confirm `contracts.py` enforces:
  - Max tasks per workflow $\le 64$
  - Max dependencies per task $\le 16$
  - Max payload size $\le 65,536$ bytes
  - Canonical JSON encoding (`sort_keys=True`, no whitespace, ASCII)
  - SHA-256 digest validation matching `ref.payload_sha256`.
- [ ] **1.3 Acyclic DAG Validation:** Confirm `Supervisor.validate()` rejects cycles, duplicate task IDs, and missing dependency tasks before execution.
- [ ] **1.4 Test Suite Sign-Off:** Execute `pytest tests/test_agent_runtime.py tests/test_agent_parallel.py` $\to$ Confirm 27/27 tests pass with exit code 0.

---

## 4. Gate 2: Durable Execution, Storage & Actor Isolation (Slice 2)

**Components:** `execution.py`, `run_store.py`, `actor_runs.py`, `test_agent_execution.py`, `test_actor_runs.py`

- [ ] **2.1 SQLite Schema & Concurrency Safety:** Confirm `run_store.py` uses `BEGIN IMMEDIATE` transactions, unique constraints on `(tenant_id, scope_json, request_key)`, and indexed event lookups.
- [ ] **2.2 Idempotent Replay Guarantee:** Verify that re-submitting an identical request digest returns the completed record without executing handlers again.
- [ ] **2.3 Cooperative Cancellation:** Verify that `task_checkpoint()` raises `TaskInvocationError(CANCELLED)` when a `CancellationToken` is tripped, and that partial results are discarded.
- [ ] **2.4 Actor Isolation:** Confirm `_ActorRunKey` mixes `actor_id` and `tenant_id` into the SHA-256 idempotency key, preventing cross-principal data leakage.
- [ ] **2.5 Test Suite Sign-Off:** Execute `pytest tests/test_agent_execution.py tests/test_actor_runs.py` $\to$ Confirm 22/22 tests pass with exit code 0.

---

## 5. Gate 3: Resource Budgets & Scoped Routing (Slice 3)

**Components:** `resource_budgets.py`, `routing.py`, `planning_intent.py`, `copilot/evidence_workflow.py`, `test_agent_resource_budgets.py`, `test_agent_routing.py`, `test_agent_planning_intent.py`

- [ ] **3.1 4-Dimensional Resource Ceilings:** Confirm reservations enforce bounds across:
  - `tokens` ($\ge 0$)
  - `retrieval_calls` ($\ge 0$)
  - `solver_units` ($\ge 0$)
  - `simulation_units` ($\ge 0$)
- [ ] **3.2 Atomic Budget Rejection:** If any single dimension exceeds its limit, zero units are charged, and the task transitions to `TaskFailure.BUDGET_EXHAUSTED`.
- [ ] **3.3 Strict Route Whitelist:** Confirm `WorkflowRouter` rejects ad-hoc user-submitted graphs; only server-registered workflow templates can be executed.
- [ ] **3.4 Ambiguous Intent Clarification:** Confirm `prepare_planning_intent()` returns `IntentClarification(AMBIGUOUS_PROPOSAL)` if the input JSON contains 0 or $>1$ route candidates.
- [ ] **3.5 Test Suite Sign-Off:** Execute `pytest tests/test_agent_resource_budgets.py tests/test_agent_routing.py tests/test_agent_planning_intent.py tests/test_copilot.py` $\to$ Confirm 51/51 tests pass with exit code 0.

---

## 6. Gate 4: Planning Adapter Refactor & Solver Fabric Unification (Slice 4 — MANDATORY REDESIGN)

**Components:** `planning_adapter.py`, `test_agent_planning_adapter.py`, `test_agent_admission_integration.py`

- [ ] **4.1 Decouple Legacy OSCO:** Remove direct imports of `qorvexa.industrial.co_orchestration` from `planning_adapter.py`.
- [ ] **4.2 Connect Adaptive Solver Fabric:** Bind planning capability to `qorvexa.industrial.solvers.AdaptiveSelector` and `qorvexa.industrial.lot_sizing.solve.solve_lot_sizing`.
- [ ] **4.3 Independent Verification Forwarding:** Ensure the `VerifiedPlanningEvidence` payload carries the exact mathematical certificates generated by `verify_lot_sizing()` and `verify_solution()`.
- [ ] **4.4 Subprocess Execution:** Route solver execution through `SolverPool` with strict memory limits (2GB) rather than calling native solvers directly inside ASGI worker threads.
- [ ] **4.5 Test Suite Sign-Off:** Re-run planning tests with the unified Phase 2/3 solver backend $\to$ Confirm all tests pass.

---

## 7. Gate 5: Pull Request & Merge Sequencing

```mermaid
sequenceDiagram
    participant Z as feat/ziad/governed-intent-routing
    participant CORE as qorvexa-core:integration
    participant MAIN as qorvexa-core:main

    Note over Z: Gate 0: Retarget git remotes to qorvexa-core
    Note over Z: Gate 1-3: Rebase onto integration (140fc83)
    Z->>CORE: Open PR: feat(agents): governed advisory workflow engine
    Note over CORE: Run CI (Pytest 123 tests, Ruff, Mypy)
    Note over CORE: Gate 4: Refactor planning adapter to Phase 2/3 Solvers
    CORE->>CORE: Merge PR into integration
    CORE->>MAIN: Fast-forward main
```

1. **Step 1:** Push rebased branch `feat/ziad/governed-advisory-engine` (Slices 1–3) to `Mohamed-Osama-ai7/qorvexa-core`.
2. **Step 2:** Open PR #1 targeting `integration`. Run full CI checks (123 tests + Ruff + Mypy).
3. **Step 3:** Merge PR #1 into `origin/integration`.
4. **Step 4:** Open follow-up PR #2 refactoring `planning_adapter.py` to target the Phase 2/3 Adaptive Solver Fabric.
5. **Step 5:** Tag release `v0.4.5-governance`.
