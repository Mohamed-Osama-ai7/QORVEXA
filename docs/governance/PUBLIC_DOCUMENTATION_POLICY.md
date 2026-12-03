# QORVEXA — Public Documentation Policy & Licensing Governance
**Document ID:** `QORVEXA-POLICY-2026-11-24`  
**Classification:** STRICTLY PRIVATE / INTERNAL GOVERNANCE ONLY  
**Prepared by:** Senior Repository Architect & IP Protection Lead (Antigravity)  
**Target Organization:** QORVEXA Engineering & Executive Team  

---

## 1. Purpose & Disclosure Scope

As QORVEXA transitions from an early research prototype into a commercial Industrial Decision Intelligence Platform, engineering teams must adhere to a strict disclosure policy. This policy balances two essential objectives:
1. **Public Brand & Technical Credibility:** Maintain an engaging, authoritative public engineering presence that attracts enterprise partners and talent.
2. **Commercial Intellectual Property Protection:** Prevent premature disclosure of proprietary solver algorithms, mathematical formulations, internal contracts, and commercial strategy.

---

## 2. Three-Tier Disclosure Classification

Every document, pull request, blog post, presentation, and public code commit must be categorized under one of three disclosure tiers:

```
┌────────────────────────────────────────────────────────────────────────┐
│                        THREE-TIER DISCLOSURE                           │
└────────────────────────────────────────────────────────────────────────┘
  │
  ├─► TIER 1: PUBLIC SAFE
  │     High-level capability overviews, approved architecture diagrams,
  │     client connection SDKs, open dataset benchmark summaries.
  │
  ├─► TIER 2: INTERNAL ENGINEERING (Private Monorepo)
  │     Proprietary algorithms, solver routing logic, exact LP/MILP
  │     formulations, internal contract schemas, verification proofs.
  │
  └─► TIER 3: STRICTLY RESTRICTED (Confidential / Vault)
        Customer plant telemetry, private enterprise credentials, commercial
        pricing, CLA assignments, and unreleased competitive roadmaps.
```

### Detailed Tier Matrix by Subsystem

| Engineering Subsystem | Tier 1: Public Safe (Allowed in Public Repo) | Tier 2: Internal Engineering (Private Monorepo) | Tier 3: Strictly Restricted (Vault / Executive) |
| :--- | :--- | :--- | :--- |
| **Solver Fabric** | Supported problem classes (LP, MILP), solver names (HiGHS, CP-SAT), high-level advisory speedups. | Worker pool IPC protocol, Win32 Job Object isolation, solver admission logic, dual repair heuristics. | Proprietary custom branch-and-cut algorithms, unreleased solver benchmark suites. |
| **Mathematical Verification** | Principles of zero-solver trust, existence of independent verification gates. | Exact rational (`Fraction`) Farkas formulas, interval conflict checkers, candidate integer snapping logic. | Formal proof certificates, mathematical vulnerability audits, numerical boundary edge cases. |
| **Industrial Knowledge & RAG** | High-level role of industrial ontology and shift-log interpretation. | GraphRAG retrieval schemas, Arabizi translation mappings, terminology graph indexing code. | Customer-specific factory manuals, proprietary equipment taxonomies. |
| **Problem Formulation** | General business use cases (production planning, compressor maintenance). | Exact mathematical objective functions, linear matrix constraints, capacity balancing algorithms. | Client-specific factory cost functions, proprietary unit economics. |
| **Digital Twin (OSCO)** | General simulation capability, non-invasive advisory evaluation. | Algorithmic feedback loop coupling discrete-event simulation with optimization. | Proprietary machine degradation curves, plant telemetry calibrations. |
| **Governance & Security** | Read-only safety invariant, standard security reporting policy. | Internal RBAC policies, OIDC Keycloak session management, internal test matrices. | Private cryptographic keys, internal infrastructure credentials. |

---

## 3. Guardrails Against Premature Product Claims

Public documentation must never present research hypotheses or planned engineering work as live, validated capabilities. To maintain technical honesty and regulatory safety:

1. **The Field Deployment Invariant:** Never claim that QORVEXA has been deployed in a live industrial plant until an operational pilot has formally completed and signed off.
2. **The Connectivity Invariant:** Never claim active industrial connectivity (OPC-UA, MQTT, live SCADA) while connectors remain in simulated or descriptor status.
3. **The Hypothesized Performance Invariant:** Any projected speedup (such as the hypothesized $50\times - 100\times$ interval arithmetic throughput improvement) must be explicitly designated an **unverified hypothesis** until validated by empirical benchmarks.
4. **The Advisory Boundary Invariant:** Always explicitly reinforce that QORVEXA is 100% advisory and read-only, never actuating machinery or modifying PLC setpoints.

---

## 4. MIT License & Intellectual Property Legal Analysis

The historical repository was established under the **MIT License** (`LICENSE` in `origin/main`). The transition to a commercial product requires a precise understanding of open-source licensing law:

### 4.1 What the Existing MIT License Means for Published Code
- **Irrevocability of Granted Rights:** Under standard open-source jurisprudence, the MIT license grants a perpetual, worldwide, non-exclusive, royalty-free license to anyone who received a copy of the code while it was published under that license.
- **Moving Files Does Not Revoke Past Rights:** Moving files to a private repository or deleting them from future public commits **does NOT retroactively revoke the MIT license** on historical commits already pulled or cloned by third parties (including the 2 public forks).
- **Third-Party Rights on Past Commits:** Anyone holding a copy of historical commits (such as `collaboration/qorvexa-current`) may legally use, modify, and distribute the code contained in those specific historical commits under the terms of the MIT license.

### 4.2 How QORVEXA Can Legally Protect Future Intellectual Property
1. **New Commits Are Not Bound by MIT:** Copyright holders are not legally obligated to license future commits under the same license as past commits.
2. **Private Core Model:** By migrating future development to a private engineering monorepo (`qorvexa-core`), all new proprietary algorithms, optimizations, and formulations created after the fork point will be governed exclusively by a **Proprietary Commercial License (All Rights Reserved)**.
3. **Dual-Licensing Strategy:**
   - **Public Repository (`Mohamed-Osama-ai7/QORVEXA`):** Retains MIT or Apache 2.0 for client SDKs, benchmark harnesses, and public documentation.
   - **Private Core (`Mohamed-Osama-ai7/qorvexa-core`):** Fully proprietary, closed-source commercial software owned by the QORVEXA entity.

### 4.3 Key Questions Requiring Formal Intellectual Property Legal Counsel
The repository owner and executive team should consult qualified intellectual property counsel on:
1. **IP Assignment & Contributor Agreements:** Validating that all 6 contributors execute formal IP Assignment Agreements or CLAs transferring copyrights from graduation project co-authors to the corporate entity.
2. **Clean Break vs. Continuous Fork:** Whether to establish `qorvexa-core` as a clean, fresh repository without historical Git commits to avoid ambiguity regarding MIT-licensed historical lines.
3. **Patentability Assessment:** Evaluating whether novel aspects of the Solver Fabric (zero-solver-trust independent verification architecture or OSCO simulation-optimization co-orchestration) qualify for patent protection before further public disclosure.

---

*End of Documentation Policy & Licensing Governance.*
