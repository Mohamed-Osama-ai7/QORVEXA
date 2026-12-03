# QORVEXA — Intellectual Property Migration Manifest
**Document ID:** `QORVEXA-MANIFEST-2026-11-24`  
**Classification:** STRICTLY PRIVATE / INTERNAL GOVERNANCE ONLY  
**Prepared by:** Senior Repository Architect & IP Protection Lead (Antigravity)  
**Target Execution:** Migration from Public Repo to Private Engineering Monorepo (`qorvexa-core`)  

---

## 1. Critical Git History Realities & Legal Premise

Before executing any file movements, the repository owner must recognize three non-negotiable Git and intellectual property realities:

1. **Deletion Does Not Erase History:** Simply deleting a file in a new commit or moving it to another repository removes it from the current `HEAD`, but the file **remains permanently readable in Git commit history** across all public branches (`collaboration/qorvexa-current`, `feat/*`, etc.).
2. **Existing Public Forks & Clones:** GitHub telemetry reports **2 active public forks** (`forks_count: 2`). Any commit pushed to the public repository has already been replicated to those forks. Rewriting upstream history does not delete objects from downstream forks.
3. **Destructive Remediation Boundary:** Under no circumstances should destructive history rewriting (`git filter-repo`, BFG Repo-Cleaner, or force-pushes to `main`) be executed without explicit legal and repository-owner authorization.

---

## 2. File-by-File Migration Manifest

| Current Location in Public Repository | Current Exposure Status | Target Destination in Private Repo (`qorvexa-core`) | Migration Action | Dependencies & Cross-References to Update | Required Owner Decision |
| :--- | :--- | :--- | :---: | :--- | :--- |
| **`docs/qorvexa/QORVEXA_MASTER_PROJECT_AND_TEAM_BLUEPRINT.md`** | Public (`collaboration/qorvexa-current`, PR #24) | `docs/blueprint/MASTER_BLUEPRINT.md` | **Migrate & Remove from Public HEAD** | Remove references in public README and public docs. | Authorize migration to private repository; remove from future public releases. |
| **`docs/qorvexa/SOLVER_FABRIC_WORKER_POOL.md`** | Public (`collaboration/qorvexa-current`, PR #23) | `docs/architecture/solver/WORKER_POOL.md` | **Migrate & Remove from Public HEAD** | Internal links in `backend/src/qorvexa/solver_fabric/pool.py`. | Authorize migration. |
| **`docs/qorvexa/SOLVER_FABRIC_NATIVE_MILP.md`** | Local (`feat/mohamed/native-milp-support`) | `docs/architecture/solver/NATIVE_MILP.md` | **Transfer Direct to Private Monorepo** | None (never pushed to public origin). | **Keep private.** Do not push to public GitHub. |
| **`docs/qorvexa/PROBLEM_SOLVER_CONTRACT_ARCHITECTURE.md`** | Public (`collaboration/qorvexa-current`) | `docs/architecture/contracts/SOLVER_CONTRACTS.md` | **Migrate & Remove from Public HEAD** | References in `canonical_lp.py` and `worker_contract.py`. | Authorize migration. |
| **`docs/qorvexa/LP_AUDIT_AND_BOUND_CONFLICT_DESIGN.md`** | Public (`collaboration/qorvexa-current`) | `docs/architecture/solver/BOUND_CONFLICT_DESIGN.md` | **Migrate & Remove from Public HEAD** | References in `verifier.py`. | Authorize migration. |
| **`docs/qorvexa/FORMULATION.md`** | Public (`collaboration/qorvexa-current`) | `docs/formulations/PRODUCTION_PLANNING_LP.md` | **Migrate & Remove from Public HEAD** | Replace with high-level use-case summary in public docs. | Authorize migration. |
| **`docs/qorvexa/PRODUCTION_PLANNING.md` & `_E2E.md`** | Public (`collaboration/qorvexa-current`) | `docs/formulations/PLANNING_WORKBENCH.md` | **Migrate & Remove from Public HEAD** | Update frontend Decision Studio documentation links. | Authorize migration. |
| **`docs/qorvexa/OPTIMIZATION_SIMULATION_ORCHESTRATION.md`** | Public (`collaboration/qorvexa-current`) | `docs/architecture/osco/ORCHESTRATION_LOOP.md` | **Migrate & Remove from Public HEAD** | Update references in `backend/src/qorvexa/industrial/`. | Authorize migration. |
| **`docs/qorvexa/INDUSTRIAL_ONTOLOGY.md` & `_UNDERSTANDING.md`** | Public (`collaboration/qorvexa-current`) | `docs/architecture/ontology/DOMAIN_ONTOLOGY.md` | **Migrate & Remove from Public HEAD** | Update references in `backend/src/qorvexa/industrial/`. | Authorize migration. |
| **`docs/qorvexa/CONTRIBUTOR_LICENSE_AGREEMENT_DRAFT.md`** | Public (`collaboration/qorvexa-current`) | `docs/governance/legal/CLA_DRAFT.md` | **Migrate & Remove from Public HEAD** | Convert to standard public CLA stub in public repo. | Legal review by owner. |
| **`docs/qorvexa/LICENSING_TRANSITION.md`** | Public (`collaboration/qorvexa-current`) | `docs/governance/legal/LICENSING_TRANSITION.md` | **Migrate & Remove from Public HEAD** | Internal legal strategy only. | Legal review by owner. |
| **`docs/qorvexa/TEAM_WORKSTREAMS.md`** | Public (`collaboration/qorvexa-current`, PR #22) | `docs/governance/team/TEAM_WORKSTREAMS.md` | **Migrate & Remove from Public HEAD** | Keep team roster in public README; remove internal sprint tasks. | Authorize migration. |
| **`docs/qorvexa/DECISIONS_REQUIRED.md`** | Public (`collaboration/qorvexa-current`) | `docs/governance/architecture/DECISION_LOG.md` | **Migrate & Remove from Public HEAD** | Internal backlog only. | Authorize migration. |
| **`docs/qorvexa/ONBOARDING_NOV_23.md`** | Public (PR #21, `collaboration/qorvexa-current`) | `docs/governance/team/ONBOARDING_INTERNAL.md` | **Migrate & Remove from Public HEAD** | Clean from PR #21 branch; use `docs/README.md` for public onboarding. | Authorize superseding PR #21. |
| **`docs/qorvexa/ARCHITECTURE_STATUS.md`** | Public (`collaboration/qorvexa-current`) | `docs/architecture/MATURITY_STATUS.md` | **Migrate & Create Public Summary** | Keep high-level status in public README; keep test matrices private. | Review public status summary. |
| **`backend/src/qorvexa/solver_fabric/`** (Source Code) | Public (`collaboration/qorvexa-current`) | `backend/src/qorvexa/solver_fabric/` in `qorvexa-core` | **Migrate Core; Retain Client Stubs in Public** | Create public advisory API client SDK in public repository. | Decide on open vs closed-source boundary for core algorithms. |

---

## 3. Phased Execution Roadmap

1. **Step 1: Land Public Facade (Immediate):**
   Merge PR #25 (`docs/public-qorvexa-presentation`) into `origin/main`. This immediately ensures that anyone browsing the public GitHub repository sees the clean, non-disclosing 12-section landing page and public `docs/README.md`.
2. **Step 2: Provision Private Repository:**
   Repository owner creates private GitHub repository `Mohamed-Osama-ai7/qorvexa-core` with restricted team permissions.
3. **Step 3: Transfer Engineering Worktrees:**
   Push `collaboration/qorvexa-current` and Claude's `feat/mohamed/native-milp-support` to `Mohamed-Osama-ai7/qorvexa-core`.
4. **Step 4: Prune Public Branches:**
   Once private development is established, delete orphaned public feature branches (`docs/qorvexa/master-project-blueprint`, `feat/mohamed/multi-worker-solver-pool`, etc.) from the public repository so they no longer appear in public branch drop-downs.

---

*End of Migration Manifest.*
