# QORVEXA — Private/Public Repository Architecture
**Document ID:** `QORVEXA-ARCH-2026-11-24`  
**Classification:** STRICTLY PRIVATE / INTERNAL GOVERNANCE ONLY  
**Prepared by:** Senior Repository Architect & Security Engineer (Antigravity)  
**Target Architecture:** Multi-Tier Commercial Repository Model for QORVEXA  

---

## 1. Architectural Objective & Separation Premise

To establish a sustainable commercial foundation for QORVEXA, the codebase and documentation must be decoupled into distinct repositories based on access tier, intellectual property sensitivity, and disclosure boundaries:

```
┌────────────────────────────────────────────────────────────────────────┐
│                        QORVEXA ECOSYSTEM MODEL                         │
└────────────────────────────────────────────────────────────────────────┘
                                    │
        ┌───────────────────────────┼───────────────────────────┐
        ▼                           ▼                           ▼
┌──────────────────┐    ┌────────────────────────┐    ┌──────────────────┐
│ PUBLIC SHOWCASE  │    │  PRIVATE ENGINEERING   │    │ PUBLIC RESEARCH  │
│  & CLIENT SDK    │    │       MONOREPO         │    │  & BENCHMARKS    │
│                  │    │                        │    │                  │
│ QORVEXA (Public) │    │  qorvexa-core (Private)│    │qorvexa-benchmarks│
│ License: MIT     │    │  License: Commercial   │    │ License: Apache2 │
└──────────────────┘    └────────────────────────┘    └──────────────────┘
```

1. **Public Showcase & Client SDK (`Mohamed-Osama-ai7/QORVEXA`):**  
   The external brand front, high-level documentation, client connection stubs, demo links, and community contribution channels. Operates under MIT.
2. **Private Engineering Monorepo (`Mohamed-Osama-ai7/qorvexa-core`):**  
   The complete commercial engine containing the Solver Fabric, independent mathematical verification, OSCO algorithms, proprietary ontology, Decision Studio backend, and commercial strategy. Operates under a proprietary, closed-source commercial license.
3. **Research & Benchmarks (`Mohamed-Osama-ai7/qorvexa-benchmarks`):**  
   Open evaluation harnesses, synthetic industrial datasets (AI4I 2020), and benchmark adapters (MetroPT-3). Promotes academic credibility without exposing core solver engines.

---

## 2. Detailed Repository Layouts

### 2.1 Public Repository (`Mohamed-Osama-ai7/QORVEXA`)
- **Visibility:** Public.
- **License:** MIT License.
- **Audience:** External evaluators, prospective enterprise clients, open-source contributors, industrial engineering researchers.
- **Contents:**
  ```
  QORVEXA/ (Public Repo)
  ├── README.md                 # Redesigned 12-section public landing page (PR #25)
  ├── LICENSE                   # MIT License
  ├── CONTRIBUTING.md           # Public contribution guidelines & CLA process
  ├── SECURITY.md               # Security disclosure policy & read-only safety invariant
  ├── docs/
  │   ├── README.md             # Public documentation guide & onboarding
  │   ├── m1-m5/                # Historical academic research milestones (FactoryMind)
  │   └── reference/            # Public academic whitepapers & reference PDFs
  ├── client-sdk/               # Public lightweight Python / TypeScript advisory client
  └── examples/                 # Non-proprietary tutorial notebooks on public datasets
  ```

### 2.2 Private Engineering Monorepo (`Mohamed-Osama-ai7/qorvexa-core`)
- **Visibility:** Strictly Private (Restricted to authorized team members).
- **License:** Proprietary / Commercial — All Rights Reserved.
- **Audience:** Core 6-person engineering team (Mohamed Osama, Ahmed Essam, Mohamed Adel Ramadan, Beshoy Saad, Ziad Ahmed, Ali Motassem).
- **Contents:**
  ```
  qorvexa-core/ (Private Repo)
  ├── README.md                 # Internal engineering monorepo guide
  ├── LICENSE.proprietary       # Commercial proprietary license
  ├── .github/
  │   ├── CODEOWNERS            # Granular module ownership matrix (6 members)
  │   └── workflows/ci.yml      # Hermetic CI/CD, secret scanning, quality gates
  ├── backend/
  │   ├── src/qorvexa/
  │   │   ├── solver_fabric/    # PROPRIETARY: Worker pool, IPC, HiGHS, CP-SAT
  │   │   ├── verification/     # PROPRIETARY: Rational verifier, Farkas checks, interval arithmetic
  │   │   ├── industrial/       # PROPRIETARY: OSCO engine, production planning LP
  │   │   ├── knowledge/        # PROPRIETARY: GraphRAG, ontology graph map, terminology
  │   │   ├── twin/             # PROPRIETARY: Physics digital twin simulator
  │   │   ├── copilot/          # PROPRIETARY: Governed industrial agent engine
  │   │   └── api/              # Complete advisory API router & Keycloak OIDC
  │   └── tests/                # 1,924+ comprehensive unit & integration tests
  ├── frontend/                 # React 19 + Vite Decision Intelligence Studio
  └── docs/
      ├── blueprint/            # 591-line Master Project Blueprint & Roadmap
      ├── architecture/         # Solver Fabric, OSCO, and verification specs
      ├── formulations/         # Exact mathematical linear programming formulations
      └── governance/           # Team workstreams, sprint milestones, legal CLA drafts
  ```

---

## 3. Team Ownership & Access Control Matrix

In the private engineering repository, branch protection rules and `CODEOWNERS` enforce granular subsystem ownership across the 6-person engineering team:

| Team Member | Subsystem Ownership | Path in Private Repo | Access Tier |
| :--- | :--- | :--- | :--- |
| **Mohamed Osama** | Technical Lead & Core Intelligence Architect | `/backend/src/qorvexa/contracts/`, `/docs/blueprint/` | Repository Admin |
| **Mohamed Adel Ramadan** | Advanced Optimization Engineering | `/backend/src/qorvexa/solver_fabric/`, `/docs/architecture/solver/` | Maintainer |
| **Ahmed Essam** | Advanced RAG & Retrieval Engineering | `/backend/src/qorvexa/knowledge/`, `/docs/architecture/rag/` | Maintainer |
| **Beshoy Saad** | Causal Intelligence & Industrial Analytics | `/backend/src/qorvexa/anomaly/`, `/backend/src/qorvexa/decision/` | Maintainer |
| **Ziad Ahmed** | Multi-Agent Orchestration & Governance | `/backend/src/qorvexa/copilot/`, `/docs/governance/` | Maintainer |
| **Ali Motassem** | Digital Twin, Simulation & Industrial Integration | `/backend/src/qorvexa/twin/`, `/backend/src/qorvexa/connectors/` | Maintainer |

---

## 4. Documentation Segregation Rules

1. **Rule of Public Abstractness:** Public documentation may name and describe platform capabilities ("Advanced Industrial Optimization", "Independent Verification Gate") but must **never** disclose internal classes, mathematical proofs, or algorithmic pseudo-code.
2. **Rule of Internal Traceability:** Private engineering documentation must explicitly link every formulation and solver algorithm to its corresponding verification test suite and commit hash.
3. **No Cross-Linking Across Tiers:** Public README files must never contain relative or absolute links to internal private documents.

---

*End of Architecture Blueprint.*
