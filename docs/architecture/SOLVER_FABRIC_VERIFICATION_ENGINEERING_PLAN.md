# QORVEXA — Advanced Solver Verification Engineering Plan
**Confidential Architectural Planning Artifact**  
*Owner: Mohamed Osama (Lead Solver Engineer & Architecture Owner)*  
*Prepared by: Antigravity*  
*Date: November 23, 2026*  
*Classification: Private Engineering Document (Not for Public Distribution)*  

---

## 1. Executive Context & Core Premise

This document defines the actionable engineering plan for **Advanced Solver Verification** in the QORVEXA Solver Fabric. Following the technical audit of `feat/mohamed/native-milp-support` (commit `9481614`), this plan operationalizes the five approved architectural decisions:

1. **Preserve Frozen `MathOutcome` Contract:** Do not alter the semantic meaning of `MathOutcome.SOLVED` or `MathOutcome.UNKNOWN`.
2. **Distinct Verification Dimensions:** Maintain feasibility, integrality, and optimality as strictly separated, independently validated claims.
3. **Harmonized Tolerances & Clear Semantic Separation:** Maintain separate, typed tolerances for primal bounds, integrality, and solver MIP gaps. The MIP relative gap target is strictly a solver convergence parameter; it must **never** be treated as an independent verification threshold.
4. **Honest Infeasibility:** Keep integer-only infeasibility classified as `MathOutcome.UNKNOWN` with an `INCONCLUSIVE` claim until formal tree-proof verification is introduced.
5. **Two-Stage Interval Arithmetic:** Prototype outward-rounded interval arithmetic for fast-path feasibility checking, backed by exact rational (`Fraction`) fallback (with any speedup projection treated strictly as an unverified hypothesis pending benchmarking).

---

## 2. Workstream Breakdown & Implementation Architecture

```
qorvexa.solver_fabric.verification/
├── policy.py           # VerificationPolicy & typed tolerance thresholds
├── primal.py           # Two-stage primal verifier (Interval Fast-Path + Fraction Fallback)
├── integrality.py      # Independent integrality evaluator & integer snapping validator
├── dual_gap.py         # LP dual bound evaluator & exact projection repairs
├── infeasibility.py    # Farkas ray certificate validator & interval conflict analyzer
├── relaxation.py       # Isolated LP-relaxation orchestrator with bounded time budgets
└── packaging.py        # Assembles VerificationEvidencePackage & SolverRuntimeResult
```

### Workstream 1: Critical Correctness & Tolerance Harmonization

- **Objective:** Eliminate configuration discrepancies between HiGHS solver options and verification acceptance thresholds.
- **Tasks:**
  1. **Add Solver Options Metadata to VerificationPolicy (Strictly Kept Separate from Verification Tolerances):**
     Primal feasibility ($10^{-6}$) and integrality ($10^{-6}$) are independently verified in rational arithmetic. The solver MIP relative gap ($10^{-4}$) is recorded strictly as solver convergence metadata and must **not** be conflated with or treated as an independent optimality verification threshold:
     ```python
     @dataclass(frozen=True)
     class VerificationPolicy:
         policy_id: str = "qorvexa_gap_v1"
         # Independent verification acceptance thresholds (rational arithmetic):
         primal_tolerance: float = 1e-6
         absolute_gap_tolerance: float = 1e-6
         relative_gap_tolerance: float = 1e-6
         integrality_tolerance: float = 1e-6
         # Solver convergence target (metadata only; NOT an independent verification threshold):
         solver_relative_gap: float = 1e-4  # Aligned with HiGHS default
         solver_absolute_gap: float = 1e-6
     ```
  2. **Bounded Timeout Budget in LP-Relaxation Solves:**
     In `orchestrator.py:_relaxation_certificate`, compute remaining time budget:
     $$\Delta t_{\text{remaining}} = \max(0.5, t_{\text{limit}} - \Delta t_{\text{elapsed}})$$
     Pass $\Delta t_{\text{remaining}}$ to the secondary relaxation solve to prevent worker pool timeout overruns.
  3. **Precision Guard for Large Integer Bounds:**
     Reject or flag integer variables whose declared bounds exceed $2^{53} - 1$ during canonicalization to prevent IEEE 754 binary64 representation ambiguity.

### Workstream 2: Advanced Certificate & Infeasibility Handling

- **Objective:** Enforce mathematical honesty in MILP outcome classification.
- **Rules:**
  1. **Relaxation Infeasibility:** If the continuous relaxation of an MILP is proven infeasible by an exact rational Farkas ray ($D_0(y) > 0$), certify the MILP as `MathOutcome.INFEASIBLE` with `VerificationClaim(claim_kind=INFEASIBILITY, status=VERIFIED, level=EXACT_RATIONAL)`.
  2. **Integer-Only Infeasibility:** When the continuous relaxation is feasible but HiGHS reports `kInfeasible`:
     - Retain `MathOutcome.UNKNOWN`.
     - Record `VerificationClaim(claim_kind=INFEASIBILITY, status=INCONCLUSIVE)`.
     - Explicitly note in metadata: `"integer-only infeasibility has no independent certificate"`.
  3. **Unboundedness:** Unbounded MILPs remain `MathOutcome.UNKNOWN` unless a certified integer recession direction is proven.

### Workstream 3: Numerical Robustness — Outward-Rounded Interval Arithmetic Prototype

- **Objective:** Eliminate CPU/memory bottlenecks of exact rational arithmetic on large industrial constraint matrices ($> 10,000$ variables/rows) without sacrificing mathematical rigor.
- **Mechanism (Two-Stage Verification):**
  - **Stage 1 (Directed Rounding Fast-Path):**
    For each row $i$:
    Compute interval bounds $[\underline{y}_i, \overline{y}_i]$ of $\sum_j A_{ij} x_j$ using IEEE 754 directed rounding (`FE_DOWNWARD` and `FE_UPWARD` via NumPy/C-extension or interval arithmetic).
    If $[r_{l,i} - \epsilon, r_{u,i} + \epsilon] \supseteq [\underline{y}_i, \overline{y}_i]$, row $i$ is guaranteed feasible.
  - **Stage 2 (Exact Fraction Fallback):**
    If the computed interval overlaps the boundary $[r_{l,i} - \epsilon, r_{u,i} + \epsilon]$ (i.e. ambiguous within floating-point uncertainty), promote *only that row* to exact rational `Fraction` evaluation.
  - **Benchmark Hypothesis (Unverified):** Projecting a potential $50\times - 100\times$ throughput speedup on large sparse matrices is an **unverified hypothesis** until empirically benchmarked against industrial problem sets. The primary architectural guarantee is mathematical safety via exact rational fallback whenever intervals are ambiguous.

### Workstream 4: Downstream Consumer Safety & Contract Helpers

- **Objective:** Ensure downstream consumers (Decision Studio, OSCO, Copilot) handle `MathOutcome.UNKNOWN` with verified incumbents correctly without falling into an "all-or-nothing" failure trap.
- **Contract Additions (`qorvexa.contracts.solver_runtime`):**
  ```python
  def is_feasible_incumbent_available(result: SolverRuntimeResult) -> bool:
      """Returns True if the result carries an independently verified feasible solution,
      even if optimality could not be certified (e.g. native MILP)."""
      if result.primal_solution is None:
          return False
      claim = result.find_claim(ClaimKind.PRIMAL_FEASIBILITY)
      return claim is not None and claim.status is ClaimStatus.VERIFIED

  def get_verified_solution(result: SolverRuntimeResult) -> Mapping[str, float] | None:
      """Returns the verified primal solution vector, or None if not verified."""
      return result.primal_solution if is_feasible_incumbent_available(result) else None
  ```

### Workstream 5: Adversarial & Stress Testing Suite

- **Test Suite: `tests/test_sf_adversarial_verification.py`**
  1. **Near-Tolerance Integrality Bleed:** Worker returns $x_j = 0.9999989$ when integrality tolerance is $10^{-6}$. Verify claim is `REFUTED`.
  2. **Boundary Row Violation:** Worker returns solution where row activity exceeds $r_u$ by $1.000001 \times 10^{-6}$. Verify rejection.
  3. **Fabricated Farkas Ray:** Worker returns an invalid dual vector where $D_0(y) \le 0$. Verify certificate rejection.
  4. **Ill-Conditioned Matrix Stress:** Problem with condition number $\kappa(A) > 10^{12}$. Verify lowering check and exact residual evaluation.
  5. **Worker Pool Timeout Injection:** Simulate worker hanging during relaxation solve. Verify supervisor watchdog kills subprocess cleanly.

---

## 3. Implementation Phasing & Milestones

| Phase | Focus Area | Deliverable | Target Timeline |
| :--- | :--- | :--- | :--- |
| **Phase 1** | **Tolerance & Contract Safety** | Add gap tolerances to `VerificationPolicy`, add `is_feasible_incumbent_available()` helper, guard relaxation timeouts. | Week 1 |
| **Phase 2** | **Modular Refactoring** | Decompose `verifier.py` and `milp_verify.py` into `qorvexa.solver_fabric.verification` package. | Week 2 |
| **Phase 3** | **Interval Arithmetic Prototype** | Implement directed-rounding fast-path for primal row checks with exact `Fraction` fallback. | Week 3 |
| **Phase 4** | **Adversarial Verification Suite** | Implement 25+ adversarial edge-case tests in `tests/test_sf_adversarial_verification.py`. | Week 4 |

---

*Confidential — For Internal Engineering Use Only.*
