# QORVEXA — Intellectual Property Classification Matrix
**Document ID:** `QORVEXA-MATRIX-2026-11-24`  
**Classification:** STRICTLY PRIVATE / INTERNAL GOVERNANCE ONLY  
**Prepared by:** Senior Repository Architect & IP Protection Lead (Antigravity)  
**Target Repository:** `https://github.com/Mohamed-Osama-ai7/QORVEXA`  

---

## 1. Classification Categories & Criteria

- **CATEGORY A — PUBLIC SAFE:** Content that communicates product identity, mission, approved high-level architecture, general getting-started steps, public contribution rules, and open academic benchmark results without revealing proprietary implementation details.
- **CATEGORY B — OWNER REVIEW REQUIRED:** Detailed engineering status documents, test suite matrices, internal development guidelines, data inventories, and non-sensitive subsystem overviews. Requires owner decision before retention or publication.
- **CATEGORY C — PRIVATE / PROPRIETARY:** Proprietary core intelligence, Solver Fabric internals, mathematical verification algorithms, exact linear programming formulations, internal contract schemas, commercial strategy, team allocations, and legal drafts. Must remain strictly private.

---

## 2. Comprehensive IP Classification Matrix

| File Path | Public Branch / Ref | Commit SHA | Category | Why It Belongs To This Category | HEAD vs History | Recommended Remediation |
| :--- | :--- | :--- | :---: | :--- | :--- | :--- |
| **`README.md` (Redesigned)** | `docs/public-qorvexa-presentation` | `feff45d` | **A** | Concise 12-section public landing page. High-level architecture, advisory safety, active demo link. Zero proprietary code or private formulas. | Current HEAD | **Approve & Merge via PR #25** as official public face. |
| **`docs/README.md`** | `docs/public-qorvexa-presentation` | `feff45d` | **A** | Public documentation entry point. Overview, demo, basic dev setup, contribution guidelines, research history note. | Current HEAD | **Retain in public repo** as documentation guide. |
| **`docs/m1-anomaly-detection.md`** to **`docs/m5-wp0-ot-edge-hardening.md`** | `main`, `collaboration/qorvexa-current` | `711fe60`, `4b1ac3d` | **A** | Academic research notes on open benchmark datasets (MetroPT-3, AI4I 2020). Demonstrates empirical rigor without disclosing modern proprietary solvers. | Both | **Retain as historical academic records** in public docs. |
| **`docs/roadmap-execution-tracker.md`** | `main` | `711fe60` | **A** | Historical FactoryMind task tracker. | Both | **Retain as historical reference.** |
| **`docs/reference/FactoryMind_CDT_Project_Documentation_with_UI_UX.pdf`** | `main` | `711fe60` | **A** | Historical graduation project documentation PDF. | Both | **Retain as historical reference.** |
| **`LICENSE` (MIT)** | `main` | `711fe60` | **A** | Standard open-source license text. | Both | **Retain on public repo;** adopt proprietary license on private repo. |
| **`CONTRIBUTING.md`** | `collaboration/qorvexa-current` | `73872cc` | **A** | Standard engineering contribution workflow, branch conventions, review process. | Current HEAD | **Adapt for public repository** once sanitized. |
| **`SECURITY.md`** | `collaboration/qorvexa-current` | `73872cc` | **A** | Security disclosure policy and advisory boundary definition. | Current HEAD | **Include in public repository.** |
| **`docs/qorvexa/ARCHITECTURE_STATUS.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **B** | Granular audit of implementation maturity, test totals (1,924 tests), and module verification. | Current HEAD | **Review:** Retain sanitized summary or migrate to private repo. |
| **`docs/qorvexa/BASELINE_STATUS.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **B** | Test execution baseline across backend and frontend. | Current HEAD | **Migrate to private repository.** |
| **`docs/qorvexa/DEVELOPMENT_WORKFLOW.md`** | `collaboration/qorvexa-current` | `73872cc` | **B** | Detailed 6-person git workflow, PR templates, and commit guidelines. | Current HEAD | **Review:** Retain sanitized contributor version; keep internal specifics private. |
| **`docs/qorvexa/DATA_INVENTORY.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **B** | File inventory, cache paths, and dataset SHA-256 hashes. | Current HEAD | **Migrate to private repository.** |
| **`docs/qorvexa/EVALUATION_STRATEGY.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **B** | Subsystem test protocols, leakage audits, and benchmarking methodology. | Current HEAD | **Migrate to private repository.** |
| **`docs/qorvexa/INDUSTRIAL_UNITS.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **B** | Unit taxonomy, dimension bounds, engineering property limits. | Current HEAD | **Migrate to private repository.** |
| **`docs/qorvexa/ONBOARDING_NOV_23.md`** | `docs/qorvexa-public-identity` (PR #21), `collaboration/qorvexa-current` | `edc8936`, `4b1ac3d` | **B** | Internal onboarding instructions containing team names, internal branch names, environment setup. | Both | **Remove from public PR #21; migrate to private repo.** |
| **`docs/qorvexa/WEEK_1_EXECUTION_PLAN.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **B** | Internal sprint milestones and execution tasks. | Current HEAD | **Migrate to private repository.** |
| **`docs/qorvexa/QORVEXA_MASTER_PROJECT_AND_TEAM_BLUEPRINT.md`** | `collaboration/qorvexa-current`, `docs/qorvexa/master-project-blueprint` | `4b1ac3d`, `b7cb99f` | **C** | **CRITICAL IP:** 591-line master architectural and commercial blueprint detailing four platform engines, GraphRAG retrieval specs, solver selection logic, and commercialization roadmap. | Both | **MIGRATE TO PRIVATE REPOSITORY IMMEDIATELY.** Remove from future public commits. |
| **`docs/qorvexa/SOLVER_FABRIC_WORKER_POOL.md`** | `collaboration/qorvexa-current`, `feat/mohamed/multi-worker-solver-pool` | `4b1ac3d`, `632d626` | **C** | **PROPRIETARY TECH:** Bounded multi-worker pool architecture, Win32 Job Object isolation, length-prefixed IPC protocol specification. | Both | **MIGRATE TO PRIVATE REPOSITORY.** |
| **`docs/qorvexa/SOLVER_FABRIC_NATIVE_MILP.md`** | `feat/mohamed/native-milp-support` (local) | `9481614` | **C** | **PROPRIETARY TECH:** HiGHS branch-and-bound integrality, candidate snapping, independent rational verification, relaxation certificates. | Local HEAD | **Keep strictly in private engineering worktrees.** |
| **`docs/qorvexa/LP_AUDIT_AND_BOUND_CONFLICT_DESIGN.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **C** | **MATHEMATICAL IP:** Simplex bound conflict detection, projection repair heuristics, support function calculations. | Both | **MIGRATE TO PRIVATE REPOSITORY.** |
| **`docs/qorvexa/PROBLEM_SOLVER_CONTRACT_ARCHITECTURE.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **C** | **CORE ARCHITECTURE:** Internal contract schema for `SolverRuntimeResult`, `VerificationEvidencePackage`, `ClaimKind`, `LoweredLPPayload`. | Both | **MIGRATE TO PRIVATE REPOSITORY.** |
| **`docs/qorvexa/FORMULATION.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **C** | **MATHEMATICAL IP:** Exact mathematical linear programming formulation for industrial production planning. | Both | **MIGRATE TO PRIVATE REPOSITORY.** |
| **`docs/qorvexa/PRODUCTION_PLANNING.md` & `PRODUCTION_PLANNING_E2E.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **C** | **MATHEMATICAL IP:** Production planning trade-off formulations, continuous quantity matrix bounds, dual objective balancing. | Both | **MIGRATE TO PRIVATE REPOSITORY.** |
| **`docs/qorvexa/OPTIMIZATION_SIMULATION_ORCHESTRATION.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **C** | **CORE ALGORITHM:** OSCO algorithmic loop coupling discrete-event digital twin simulation with mathematical optimization. | Both | **MIGRATE TO PRIVATE REPOSITORY.** |
| **`docs/qorvexa/INDUSTRIAL_ONTOLOGY.md` & `INDUSTRIAL_UNDERSTANDING.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **C** | **PROPRIETARY DATA MODEL:** Industrial ontology graph schemas, factory terminology engines, Arabizi translation mappings. | Both | **MIGRATE TO PRIVATE REPOSITORY.** |
| **`docs/qorvexa/DECISION_INTELLIGENCE.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **C** | **PROPRIETARY ARCHITECTURE:** Multi-paradigm problem router, decision studio synthesis, Pareto impact assessment. | Both | **MIGRATE TO PRIVATE REPOSITORY.** |
| **`docs/qorvexa/DIGITAL_TWIN.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **C** | **PROPRIETARY SIMULATOR:** Compressor physics digital twin simulation specifications, counterfactual evaluation models. | Both | **MIGRATE TO PRIVATE REPOSITORY.** |
| **`docs/qorvexa/CONTRIBUTOR_LICENSE_AGREEMENT_DRAFT.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **C** | **LEGAL / CONFIDENTIAL:** Draft legal contract for proprietary intellectual property assignment to QORVEXA commercial entity. | Both | **MIGRATE TO PRIVATE REPOSITORY.** |
| **`docs/qorvexa/LICENSING_TRANSITION.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **C** | **LEGAL / COMMERCIAL:** Commercial transition planning from MIT open-source to proprietary dual licensing. | Both | **MIGRATE TO PRIVATE REPOSITORY.** |
| **`docs/qorvexa/TEAM_WORKSTREAMS.md`** | `collaboration/qorvexa-current`, `feat/team/github-collaboration-governance` | `4b1ac3d`, `73872cc` | **C** | **ORGANIZATIONAL:** Confidential engineering sprint assignments, 6-person individual task responsibilities, governance boundaries. | Both | **MIGRATE TO PRIVATE REPOSITORY.** |
| **`docs/qorvexa/DECISIONS_REQUIRED.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **C** | **INTERNAL STRATEGY:** Unresolved architecture dilemmas and internal engineering trade-offs. | Both | **MIGRATE TO PRIVATE REPOSITORY.** |
| **`docs/qorvexa/ANTIGRAVITY_*.md`** | `collaboration/qorvexa-current` | `4b1ac3d` | **C** | **INTERNAL LOGS:** Subagent implementation briefs, task execution logs, and engineering reviews. | Both | **MIGRATE TO PRIVATE REPOSITORY.** |
| **`backend/src/qorvexa/solver_fabric/`** (Source Code) | `collaboration/qorvexa-current` | `4b1ac3d` | **C** | **CORE PROPRIETARY IMPLEMENTATION:** Verifier (`verifier.py`, `milp_verify.py`), Worker Pool (`pool.py`, `highs_worker.py`), Canonical LP (`canonical_lp.py`). | Both | **Target for private repository core.** Expose only high-level client interfaces in public SDK. |
| **`backend/src/qorvexa/industrial/orchestrator.py`** | `collaboration/qorvexa-current` | `4b1ac3d` | **C** | **CORE PROPRIETARY IMPLEMENTATION:** OSCO engine implementation. | Both | **Target for private repository core.** |

---

*End of Classification Matrix.*
