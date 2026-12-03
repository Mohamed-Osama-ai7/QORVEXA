# QORVEXA — Six-Member Team Contribution Scoring Methodology
## Strict Three-Tier Evidence Separation & Quantitative Attribution Model

**Document Status:** Authoritative Human Team Evaluation Specification  
**Classification:** STRICTLY PRIVATE / INTERNAL GOVERNANCE ONLY  
**Effective Date:** November 24, 2026 (Revised & Corrected)  
**Evaluation Scope:** Complete Project History Across Public and Private Repositories  

---

## 1. Principles of Objective Human Evaluation

To ensure absolute mathematical fairness, empirical integrity, and zero artificial inflation across the six human engineers of QORVEXA:

1. **Human-Exclusivity:** Contribution attribution is calculated exclusively across the six verified human team members. All development environments, language compilers, and automation utilities are treated strictly as productivity developer tools, not team contributors.
2. **Three-Tier Evidence Separation:**
   - **Tier 1: Verified Delivered Implementation:** Code, tests, and configuration directly authored, committed, merged, and validated in repository records.
   - **Tier 2: Documented Architectural & Research Contribution:** Authored technical specifications, system blueprints, domain requirements, and design documents.
   - **Tier 3: Assigned but Undelivered Scope:** Forward-looking subsystem ownership allocated in governance blueprints but awaiting personal implementation pull requests.
   *Rule: Implementation credit is NEVER granted for Tier 3 assigned scope.*
3. **No Commit Count Inflation:** Commit counts serve as provenance records, not linear measures of engineering output. Substantial mathematical formulation, architecture, and defect resolution are weighted by technical complexity and verification depth.
4. **No Guessed or Invented Percentages:** When empirical evidence is incomplete or personal pull requests are pending, scores must be explicitly marked as **Provisional / Insufficient Implementation Evidence** with documented limitations.

---

## 2. Evaluation Dimensions & Weighting Matrix

The evaluation model distributes 100% weight across six distinct engineering dimensions:

| Dimension | Weight | Description & Focus |
| :--- | :---:| :--- |
| **1. Core Engineering & Implementation** | **30%** | Algorithms, data structures, math solvers, APIs, contracts, database models, frontend interfaces. Requires verified commit/PR evidence. |
| **2. Feature and Module Delivery** | **20%** | Production-ready modules delivered against roadmap milestones (M0–M5, P0, Solver Fabric, Native MILP, CP-SAT). |
| **3. Testing, Reliability & Quality** | **15%** | Unit, integration, fuzz, adversarial test suites; coverage; defect prevention; passing automated CI checks. |
| **4. Architecture & Technical Decisions** | **15%** | System architecture, ADRs, mathematical formalisms, cross-engine integration standards, safety boundaries. |
| **5. Integration & Problem Solving** | **10%** | Resolving complex cross-subsystem defects, memory leaks, IPC crashes, cross-platform dependencies. |
| **6. Research & Documentation** | **10%** | System blueprints, math proofs, technical reports, user manuals, benchmark casebook design. |

---

## 3. Standardized Scoring Rubric (Scale 0.0 to 5.0)

- **0.0 — No Verified Contribution:** No repository commit, PR, or documented artifact found for this dimension.
- **1.0 — Limited / Preliminary Contribution:** Introductory scope definition, requirement notes, or minor documentation additions.
- **2.0 — Partial Contribution:** Foundational specification or baseline proof-of-concept delivered; production implementation pending.
- **3.0 — Substantial Contribution:** Fully realized functional subsystem delivered and verified with passing automated tests.
- **4.0 — Major Contribution:** Multiple core subsystems authored, architected, and verified end-to-end across milestones.
- **5.0 — Exceptional, Extensively Verified Contribution:** Central platform architecture, cross-engine integration, core solvers, and overarching repository governance delivered and proven.

*Critical Scoring Boundary:* For any member without direct personal implementation commits in the repository, Dimensions 1, 2, 3, and 5 are scored strictly at **0.0**. Credit is allocated strictly under Dimensions 4 (Architecture) and 6 (Research & Documentation) where documented evidence exists.

---

## 4. Mathematical Formulae

### Dimension Weighted Score
$$\text{Score}_i = \sum_{d=1}^{6} (\text{RubricScore}_{i,d} \times \text{Weight}_d)$$

### Relative Contribution Share
$$\text{Share}_i = \frac{\text{Score}_i}{\sum_{j=1}^{6} \text{Score}_j} \times 100\%$$

$$\sum_{i=1}^{6} \text{Share}_i = 100.0\%$$

### Assigned Workstream Completion
$$\text{Completion}_i = \frac{\text{Delivered and Verified Workstream Features}_i}{\text{Total Documented Workstream Scope}_i} \times 100\%$$
