# Independent result verification (P0)

The trust gate no longer believes a solver's claims. `qorvexa.verification.recheck.recheck_result(model, result, policy)`
re-checks the raw mathematical objects with exact rational arithmetic against a canonical model that the **caller**
derived from the problem. The package may import only `problem_ir` and `contracts` (architecture rule
`verification-independent`).

## Verdicts

| Outcome in result | Accepted code | Feasibility | Optimality |
|---|---|---|---|
| `SOLVED`, continuous model | `OK` | exact or within tolerance | `NUMERICAL_GAP` (never an exact proof) |
| `UNKNOWN` with a point, only if `accept_unproven_feasible` | `FEASIBLE_OPTIMALITY_UNPROVEN` | exact or within tolerance | `UNPROVEN` |
| `INFEASIBLE` with exact Farkas certificate | `OK` | not applicable | not applicable (certificate) |
| `UNBOUNDED` with exact anchor and ray | `OK` | exact anchor | not applicable (certificate) |

Everything else is refused, including every mixed-integer `SOLVED` or `UNBOUNDED`, `FAILED`, and `UNKNOWN` under the
default policy. `accept_unproven_feasible` is **off by default** and no production caller turns it on:
`admit()`, `decide()` and `build_production_report` never treat a feasible-only point as a recommendation. A caller
that turns it on must branch on `code` or `optimality`, not on `accepted` alone.

### Verdict status (`Recheck.status`, rules `recheck/6`)

| Status | Meaning | Admissible |
|---|---|---|
| `EXACT` | Point or certificate holds in exact arithmetic | yes |
| `WITHIN_TOLERANCE` | Not exact; an exactly feasible point was constructed and confirmed within `tol*max(1,|x_j|)` per continuous variable (`witness_distance`) | yes, never shown as exact |
| `INFEASIBLE` | The model has no feasible point (exact certificate) | as a certificate |
| `NUMERICALLY_UNCERTAIN` | Nothing established: no nearby feasible point found, or optimality rests only on rounding slack. Not a claim of infeasibility | **never** |
| `VERIFICATION_FAILED` | Refused for a stated reason | never |

Feasibility and optimality are separate fields. `optimum_lower` / `optimum_upper` enclose the exact
optimum when both are present. The witness search is solver-free and incomplete
(`verification/witness.py`): it can answer "uncertain" for a point that does have a feasible neighbour.

### Approving a stored brief

A stored brief is a record; being approvable is decided at approval time
(`governance/approval_evidence.py`, `GovernedSessions.decide_on`). The baseline and the approved scenario
must carry current verifier rule IDs and admissible statuses, and the brief must be reproduced exactly from
the **current** ledger and the saved raw solver results by today's verifier and policies, without a solver.
Anything else refuses; stored briefs are never altered. Briefs saved without inputs are not approvable.

### Business acceptability (`production_planning/acceptance.py`)

Separate from the numerical tolerance. The deviation present in a plan is judged only against an explicit
policy file (`QORVEXA_BUSINESS_TOLERANCE_POLICY_FILE`) with per-product or
per-resource limits in the exact declared unit. There is no default limit and no unit conversion. Unknown
acceptability must be acknowledged by the approver, or blocks recommendation when the policy sets
`require_known_limits`. An exceeded limit blocks. The objective value is not judged.

### Tenant isolation of the industrial API

Each tenant has its own SQLite file per store (`industrial/tenancy.py`; design from the Security Phase 1
branch). The tenant comes only from the verified token. `GovernedSessions` selects the partition from the
principal on every path; in-memory caches are keyed by tenant. A token without a tenant, or without a
recognised role, is refused. There is no cross-tenant or system role: ADMIN acts only inside its own
tenant and cannot approve. A business tolerance policy names one tenant and applies to no other.
Data in the unscoped base files is not visible to the API; this lineage has no migration for it.

The numerical policy and its limitations are specified in the module docstring of `verification/recheck.py`, which
is the authoritative text.

## Compatibility

**Breaking changes (unavoidable: each one closes a way to be trusted without proof)**

1. `build_production_report` requires the keyword argument `model: CanonicalRangedLP`. It has no default, so an old
   caller fails with `TypeError` and cannot skip verification. Use `production_planning.admission.canonical_model`.
2. A `SOLVED` result needs a `dual_solution` from which a sufficient bound can be recomputed. Claims and
   `gapEvidence` alone are no longer enough.
3. `INFEASIBLE` and `UNBOUNDED` certificates are recomputed; a `VERIFIED` claim alone is rejected.
4. `admit()` accepts only an exact `SolverRuntimeResult` (new code `MALFORMED_RESULT`): no subclass, look-alike or
   validation-bypassing instance.
5. Tolerances are scale-aware. A result the producer accepts can be refused by the gate, for example a
   tiny-coefficient row exceeded by a large fraction of its capacity but by less than `1e-6` in absolute terms.

6. `build_production_report` also requires the model to be exactly the mathematics the manifest
   describes (sense, variables, bounds, objective, every row), so another problem's model and
   proof cannot be attached to a plan.
7. A report whose only fault is a misreported objective now has status
   `NO_VERIFIED_RECOMMENDATION` (still with `objectiveMatchesRuntime=false` and the recomputed
   value, but no quantities).
8. `atCapacity` and `atMaximum` compare relative to the limit, so a tiny limit is not "reached"
   by zero.

**Compatible changes**

* `qorvexa.solver_fabric.verifier` re-exports every previously public name from `qorvexa.verification.verifier`.
* `VerificationPolicy` gained one trailing field with a default. `Admitted` gained `verification`, default `None`.
* `recheck_result`, `Recheck` and the report builder's other arguments keep their shapes.

**Unmerged branches.** Branches that import `qorvexa.solver_fabric.verifier` keep working through the re-export. Any
branch that adds its own `build_production_report` call, or its own producer of `SOLVED` results without duals,
must be adapted when integrated; re-run this audit at integration time. Callers outside this repository cannot be
audited from here.

## After the independent audit (remediation of 2026-11-27)

| Finding | Change |
|---|---|
| P1-1 constant widened the gap allowance | Only variable terms earn a rounding allowance in the gap |
| P1-2 an unrelated cost masked suboptimality | Objective unit is the smallest cost of a column that can vary; fixed columns count as constant |
| P1-3 a large coefficient hid a small term | A row violation must also be repairable within tolerance inside the column bounds |
| P2-1 misread report status | Change 7 above |
| P2-2 negative gap invisible | `Recheck.signed_gap` |
| Verdict provenance (self-reported) | `Recheck.scaling_policy_id` and `policy_settings` |
| Manifest/model binding (self-reported) | Change 6 above |

Identifiers: `qorvexa.verification.recheck/6`, `qorvexa-recheck-scaling/5`. The remaining
numerical limitations are listed in the `recheck.py` docstring.

**Snapshot fingerprint method** (P2-3): in Git Bash at the repository root, take
`sort -u` of the paths from `git diff HEAD --name-only --no-renames` and
`git ls-files --others --exclude-standard`; run `sha256sum` on each (its output lines include the
`*` binary marker); `sha256sum` that whole listing; keep the first 16 hex digits.
