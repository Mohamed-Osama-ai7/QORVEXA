"""Independent verification of native MILP results.

The solver's answer is a candidate; nothing it claims is trusted. Checks (exact rational arithmetic
on the canonical model): column bounds, every row, integrality of integer and binary columns, and
consistency of the solver-reported objective with the objective recomputed from the incumbent.

Outcome rules (the frozen ``SolverRuntimeResult`` contract is unchanged; nothing is redefined):

* SOLVED       NEVER for an MILP. In this contract the only independently verified optimality
               is tier GAP_NUMERICAL (a VERIFIED DUAL_GAP claim with gap evidence), which no
               MILP result can provide. A HiGHS OPTIMAL termination is solver-reported optimality
               within the configured MIP gap, not an independent proof.
* UNKNOWN      every run that is not certified infeasible: a verified incumbent (OPTIMAL
               termination or not) is returned here WITH its VERIFIED PRIMAL_FEASIBILITY claim,
               the incumbent and its objective; also no incumbent, refuted incumbent,
               inconsistent objective, and solver-reported infeasibility/unboundedness without a
               certificate.
* INFEASIBLE   only with an exact Farkas certificate of the LP relaxation (own interval
               conflict or a verified relaxation ray). Infeasibility of the relaxation proves
               infeasibility of the MILP; integer-only infeasibility has no certificate and stays
               UNKNOWN.
* UNBOUNDED    never claimed for an MILP (no exact integer recession certificate is implemented).

Metadata (strings) that downstream consumers must read instead of ``outcome`` alone:

* ``milp_status``: SOLVER_REPORTED_WITHIN_GAP, FEASIBLE, INFEASIBLE, UNBOUNDED, TIME_LIMIT,
  CANCELLED, INTERRUPTED, ERROR or UNKNOWN.
* ``optimality_status``: SOLVER_REPORTED_WITHIN_GAP | NOT_PROVEN | NOT_APPLICABLE, and
  ``optimality_independently_verified`` = "false" for every MILP result.
* ``incumbent_verification``: VERIFIED_EXACT | VERIFIED_NUMERICAL | REFUTED |
  OBJECTIVE_INCONSISTENT | NONE.
* ``solver_reported_mip_dual_bound``, ``solver_reported_mip_gap``,
  ``solver_reported_mip_node_count``: copied verbatim from HiGHS; never certificates (the
  DUAL_GAP claim is NOT_ATTEMPTED).

``independently_verified_optimal(result)`` is the single test for verified optimality: it is true
only for SOLVED results with optimality tier GAP_NUMERICAL (the LP path) and false for every MILP.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction

from qorvexa.contracts.solver_runtime import (
    CANONICALIZED_INPUT_VALUES,
    FarkasEvidence,
    LoweringEvidence,
    MathOutcome,
    OptimalityTier,
    SolverRuntimeResult,
    SolverTermination,
    VerificationClaim,
    VerificationClaimKind,
    VerificationLevel,
    VerificationStatus,
)
from qorvexa.problem_ir.canonical_lp import CanonicalRangedLP
from qorvexa.solver_fabric.worker_contract import WorkerResponse, WorkerStatus
from qorvexa.verification.verifier import (
    FarkasVerdict,
    PrimalCheck,
    VerificationPolicy,
    check_primal,
    exact_vector,
    map_vector,
    safe_float,
    to_original_sense,
)

_K = VerificationClaimKind
_S = VerificationStatus
_L = VerificationLevel


class MilpStatus(StrEnum):
    SOLVER_REPORTED_WITHIN_GAP = "SOLVER_REPORTED_WITHIN_GAP"  # HiGHS OPTIMAL + verified incumbent
    FEASIBLE = "FEASIBLE"
    INFEASIBLE = "INFEASIBLE"
    UNBOUNDED = "UNBOUNDED"
    TIME_LIMIT = "TIME_LIMIT"
    CANCELLED = "CANCELLED"
    INTERRUPTED = "INTERRUPTED"
    ERROR = "ERROR"
    UNKNOWN = "UNKNOWN"


def classify_milp_status(
    termination: SolverTermination,
    worker_status: WorkerStatus,
    raw_status: str,
    incumbent_verified: bool,
) -> MilpStatus:
    """Combine the solver's termination with the independent incumbent check. Pessimistic: an
    optimal termination without a verified incumbent is UNKNOWN; with one it is
    SOLVER_REPORTED_WITHIN_GAP (never independently verified optimality); a verified incumbent
    without an optimal termination is FEASIBLE."""
    if worker_status is WorkerStatus.FAILED:
        if raw_status == "CANCELLED":
            return MilpStatus.CANCELLED
        if termination is SolverTermination.INTERRUPTED:
            return MilpStatus.INTERRUPTED
        return MilpStatus.ERROR
    if termination is SolverTermination.OPTIMAL:
        return MilpStatus.SOLVER_REPORTED_WITHIN_GAP if incumbent_verified else MilpStatus.UNKNOWN
    if incumbent_verified:
        return MilpStatus.FEASIBLE
    return {
        SolverTermination.INFEASIBLE: MilpStatus.INFEASIBLE,
        SolverTermination.UNBOUNDED: MilpStatus.UNBOUNDED,
        SolverTermination.TIME_LIMIT: MilpStatus.TIME_LIMIT,
        SolverTermination.SUPERVISOR_KILLED: MilpStatus.TIME_LIMIT,
        SolverTermination.INTERRUPTED: MilpStatus.INTERRUPTED,
        SolverTermination.NUMERICAL_ERROR: MilpStatus.ERROR,
        SolverTermination.CRASHED: MilpStatus.ERROR,
        SolverTermination.MEMORY_LIMIT: MilpStatus.ERROR,
    }.get(termination, MilpStatus.UNKNOWN)


class OptimalityStatus(StrEnum):
    SOLVER_REPORTED_WITHIN_GAP = "SOLVER_REPORTED_WITHIN_GAP"
    NOT_PROVEN = "NOT_PROVEN"  # a verified incumbent without an optimal termination
    NOT_APPLICABLE = "NOT_APPLICABLE"  # no verified incumbent


def independently_verified_optimal(result: SolverRuntimeResult) -> bool:
    """True only when the result carries the contract's independent optimality evidence
    (SOLVED with tier GAP_NUMERICAL, i.e. a VERIFIED numerical DUAL_GAP and gap evidence).
    Always False for MILP results, whatever the solver reported."""
    return (
        result.outcome is MathOutcome.SOLVED
        and result.optimality_tier is OptimalityTier.GAP_NUMERICAL
        and result.gap_evidence is not None
        and result.find_claim(_K.DUAL_GAP, status=_S.VERIFIED) is not None
    )


# Documented tolerances of the metadata check (independent of the solver's own MIP gap settings):
#   direction  : abs = policy.absolute_gap_tolerance, rel = policy.relative_gap_tolerance, scaled by
#                max(1, |objective|), compared in the ORIGINAL objective sense;
#   gap        : |reported - expected| <= GAP_ABS_TOL + GAP_REL_TOL * expected;
#   zero primal: |primal| <= ZERO_PRIMAL is treated explicitly (never divided by).
GAP_ABS_TOL = 1e-9
GAP_REL_TOL = 1e-6
ZERO_PRIMAL = 1e-9


@dataclass(frozen=True)
class MetadataCheck:
    state: str  # CONSISTENT | INCONSISTENT | UNAVAILABLE
    bound: str  # BOUND_OK | WRONG_DIRECTION | INFINITE | INVALID | UNAVAILABLE
    gap: str  # MATCH | MISMATCH | INFINITE_CONFIRMED | INFINITE_UNCONFIRMED | UNAVAILABLE
    detail: str


def check_mip_metadata(
    sense: str,
    verified_objective_min_form: float | None,
    reported_objective_min_form: float | None,
    bound_min_form: float | None,
    gap: float | None,
    raw: Mapping[str, str],
    policy: VerificationPolicy,
) -> MetadataCheck:
    """Is the solver's bound/gap metadata consistent with the INDEPENDENTLY recomputed incumbent?

    Convention (worker contract): the worker solves the MINIMIZATION form, so the reported
    objective, bound and gap are in that form and include the objective offset. A maximization
    problem has been negated; both numbers are converted back with the model's sense before the
    direction test:

    * MINIMIZE: dual bound must not exceed the verified objective;
    * MAXIMIZE: dual bound must not be below the verified objective (tolerance ``tol``).

    The relative gap is HiGHS's definition, ``|primal - dual| / |primal|`` on the solver's own
    primal and bound (verified against HiGHS 1.16.0, offsets included, never ``max(1, |primal|)``).
    A zero primal is explicit: gap 0 when the bound equals it, otherwise HiGHS reports infinity,
    which the typed contract cannot carry; the adapter keeps it as ``mip_gap_raw`` in the
    diagnostics and a finite reported gap for such a primal is a mismatch. Missing metadata is
    UNAVAILABLE, never guessed. Solver metadata never becomes evidence; this only decides whether
    it may be shown as 'solver-reported within gap'."""
    if verified_objective_min_form is None:
        return MetadataCheck("UNAVAILABLE", "UNAVAILABLE", "UNAVAILABLE", "no verified incumbent")
    maximize = sense == "maximize"
    obj_o = -verified_objective_min_form if maximize else verified_objective_min_form
    tol = policy.absolute_gap_tolerance + policy.relative_gap_tolerance * max(1.0, abs(obj_o))
    bad: list[str] = []

    # ---- bound
    raw_bound = raw.get("mip_dual_bound_raw")
    if bound_min_form is None:
        if raw_bound == "-inf":  # a -inf lower bound (min form) is a valid, uninformative bound
            bound_state = "INFINITE"
        elif raw_bound is not None:  # +inf or nan cannot bound a feasible incumbent
            bound_state = "INVALID"
            bad.append(f"reported dual bound is {raw_bound}, impossible with a feasible incumbent")
        else:
            bound_state = "UNAVAILABLE"
    else:
        bound_o = -bound_min_form if maximize else bound_min_form
        wrong = bound_o > obj_o + tol if not maximize else bound_o < obj_o - tol
        if wrong:
            bound_state = "WRONG_DIRECTION"
            rel = "exceeds" if not maximize else "is below"
            bad.append(
                f"{'MAXIMIZE' if maximize else 'MINIMIZE'}: dual bound {bound_o!r} {rel} the "
                f"verified objective {obj_o!r} (tolerance {tol!r})"
            )
        else:
            bound_state = "BOUND_OK"

    # ---- gap
    raw_gap = raw.get("mip_gap_raw")
    if bound_state in ("UNAVAILABLE", "INVALID"):
        gap_state = "UNAVAILABLE"
    elif bound_state == "INFINITE":
        if gap is not None:
            gap_state = "MISMATCH"
            bad.append(f"finite gap {gap!r} reported with an infinite dual bound")
        else:
            gap_state = "INFINITE_CONFIRMED" if raw_gap == "inf" else "INFINITE_UNCONFIRMED"
    elif reported_objective_min_form is None:
        gap_state = "UNAVAILABLE"  # the solver's own primal is needed to reproduce its gap
    else:
        assert bound_min_form is not None  # noqa: S101 - bound_state is BOUND_OK/WRONG_DIRECTION
        primal = reported_objective_min_form
        diff = abs(primal - bound_min_form)
        if abs(primal) <= ZERO_PRIMAL:
            if diff <= ZERO_PRIMAL:  # primal and bound both ~0: HiGHS gap is 0
                if gap is None:
                    gap_state = "UNAVAILABLE"
                elif gap <= 1e-6:
                    gap_state = "MATCH"
                else:
                    gap_state = "MISMATCH"
                    bad.append(f"gap {gap!r} reported although primal and bound are both ~0")
            elif gap is not None:  # expected infinite
                gap_state = "MISMATCH"
                bad.append(
                    f"finite gap {gap!r} reported for a zero primal bound (expected infinite)"
                )
            else:
                gap_state = "INFINITE_CONFIRMED" if raw_gap == "inf" else "INFINITE_UNCONFIRMED"
        else:
            expected = diff / abs(primal)
            if gap is None:
                if raw_gap == "inf":
                    gap_state = "MISMATCH"
                    bad.append(
                        "infinite gap reported although primal and bound are finite and nonzero"
                    )
                else:
                    gap_state = "UNAVAILABLE"
            elif abs(gap - expected) <= GAP_ABS_TOL + GAP_REL_TOL * expected:
                gap_state = "MATCH"
            else:
                gap_state = "MISMATCH"
                bad.append(
                    f"reported gap {gap!r} != |primal - bound| / |primal| = {expected!r} "
                    f"(primal {primal!r}, bound {bound_min_form!r})"
                )

    if bad:
        return MetadataCheck("INCONSISTENT", bound_state, gap_state, "; ".join(bad))
    if bound_state == "UNAVAILABLE":
        return MetadataCheck("UNAVAILABLE", bound_state, gap_state, "no dual bound reported")
    return MetadataCheck("CONSISTENT", bound_state, gap_state, "bound direction and gap agree")


@dataclass(frozen=True)
class IncumbentCheck:
    source: str  # the candidate that was verified: "raw" or "integer_snapped"
    primal: PrimalCheck  # of the verified candidate
    integrality_violation: Fraction  # of the verified candidate
    integer_columns: int
    feasible: bool  # within the policy tolerances
    exact: bool  # every bound, row and integrality holds exactly (no tolerance used)
    raw_primal: PrimalCheck  # the solver's own point, unmodified
    raw_integrality: Fraction
    snap_max_change: Fraction  # largest change made by the permitted normalization (0 if none)


def _integer_columns(m: CanonicalRangedLP) -> list[int]:
    return [j for j in range(m.num_variables) if m.var_type(j) != "C"]


def check_incumbent(
    m: CanonicalRangedLP, x_raw: Sequence[float], policy: VerificationPolicy
) -> IncumbentCheck:
    """Check the solver's raw incumbent and, ONLY when it is already integral within
    ``integrality_tolerance``, also a normalized copy with integer columns snapped to the nearest
    integer (continuous columns untouched). The raw candidate is never modified or replaced in the
    result; the normalization is a separate, recorded verification candidate that lets round-off
    such as 0.9999999999 be checked EXACTLY. It is never applied to a genuinely fractional point, so
    it cannot turn an LP-like answer into an integer one, and the normalized point must itself pass
    every bound and row."""
    ints = _integer_columns(m)
    raw = exact_vector(x_raw, m.num_variables, "primal_solution")
    zero = Fraction(0)

    def evaluate(x: list[Fraction]) -> tuple[PrimalCheck, Fraction, bool, bool]:
        primal = check_primal(m, x)
        intv = max((abs(x[j] - round(x[j])) for j in ints), default=zero)
        return (
            primal,
            intv,
            primal.max_violation <= Fraction(policy.primal_tolerance)
            and intv <= Fraction(policy.integrality_tolerance),
            primal.exactly_feasible and intv == 0,
        )

    raw_primal, raw_intv, raw_feasible, raw_exact = evaluate(list(raw))
    chosen = IncumbentCheck(
        "raw", raw_primal, raw_intv, len(ints), raw_feasible, raw_exact,
        raw_primal, raw_intv, zero,
    )  # fmt: skip
    if raw_exact or raw_intv > Fraction(policy.integrality_tolerance):
        return chosen
    snapped = list(raw)
    for j in ints:
        snapped[j] = Fraction(round(raw[j]))
    primal, intv, feasible, exact = evaluate(snapped)
    if exact:  # the normalized copy is exactly feasible and integral: prefer its stronger claim
        change = max((abs(snapped[j] - raw[j]) for j in ints), default=zero)
        return IncumbentCheck(
            "integer_snapped", primal, intv, len(ints), feasible, exact,
            raw_primal, raw_intv, change,
        )  # fmt: skip
    return chosen  # the raw candidate decides when nothing is exact


def verify_milp(
    m: CanonicalRangedLP,
    response: WorkerResponse,
    low_claim: VerificationClaim,
    low_evidence: LoweringEvidence,
    policy: VerificationPolicy,
    meta: Callable[[Mapping[str, str]], dict[str, str]],
    relaxation_certificate: FarkasVerdict | None = None,
    relaxation_note: str = "",
) -> SolverRuntimeResult:
    """Independent MILP verdict. ``response.status`` must not be FAILED (handled by the caller)."""
    n = m.num_variables
    notes: dict[str, str] = {
        "problem_class": "MILP",
        "optimality_independently_verified": "false",
        "incumbent_verification": "NONE",
    }
    for key, val in (
        ("solver_reported_mip_dual_bound", response.mip_dual_bound),
        ("solver_reported_mip_gap", response.mip_gap),
        ("solver_reported_mip_node_count", response.mip_node_count),
        ("solver_reported_incumbent_available", response.incumbent_available),
    ):
        if val is not None:
            notes[key] = repr(val) if not isinstance(val, bool) else str(val).lower()
    if relaxation_note:
        notes["relaxation_check"] = relaxation_note

    x_raw = response.primal_solution
    if x_raw is not None and len(x_raw) != n:
        notes["primal_solution_ignored"] = f"length {len(x_raw)} != {n}"
        x_raw = None

    claims: list[VerificationClaim] = [low_claim]
    inc: IncumbentCheck | None = None
    objective: Fraction | None = None
    consistent = False
    min_form: float | None = None
    if x_raw is not None:
        inc = check_incumbent(m, x_raw, policy)
        objective = to_original_sense(m, inc.primal.objective_min_form)  # of the verified candidate
        claims.append(
            VerificationClaim(
                claim_kind=_K.PRIMAL_FEASIBILITY,
                status=_S.VERIFIED if inc.feasible else _S.REFUTED,
                level=_L.EXACT_RATIONAL if inc.exact else _L.NUMERICAL,
                exactness_scope=CANONICALIZED_INPUT_VALUES if inc.exact else None,
                details=(
                    f"bounds, rows and integrality of {inc.integer_columns} integer column(s); "
                    f"max bound/row violation {inc.primal.max_violation}; integrality violation "
                    f"{inc.integrality_violation}; candidate {inc.source}"
                )[:500],
                residual=safe_float(max(inc.primal.max_violation, inc.integrality_violation))
                or 0.0,
            )
        )
        notes["incumbent_source"] = inc.source
        notes["verified_candidate"] = inc.source
        notes["candidate_normalization"] = (
            "INTEGER_SNAP" if inc.source == "integer_snapped" else "NONE"
        )
        notes["raw_candidate_integrality_violation"] = repr(safe_float(inc.raw_integrality) or 0.0)
        if inc.source == "integer_snapped":
            notes["candidate_normalization_max_change"] = repr(
                safe_float(inc.snap_max_change) or 0.0
            )
            notes["verified_candidate_objective"] = repr(safe_float(objective) or 0.0)
        # the returned objective belongs to the RAW candidate that is returned as primal_solution
        objective = to_original_sense(m, inc.raw_primal.objective_min_form)
        notes["incumbent_verification"] = (
            ("VERIFIED_EXACT" if inc.exact else "VERIFIED_NUMERICAL") if inc.feasible else "REFUTED"
        )
        # The worker solves the minimization form, so its objective is compared in that form.
        reported = response.objective_value
        min_form = safe_float(inc.primal.objective_min_form)
        if reported is None or min_form is None:
            notes["objective_consistency"] = "UNAVAILABLE"
        else:
            scale = max(1.0, abs(min_form))
            tol = policy.absolute_gap_tolerance + policy.relative_gap_tolerance * scale
            consistent = abs(min_form - reported) <= tol
            notes["objective_consistency"] = (
                "OK"
                if consistent
                else f"MISMATCH (minimization form): recomputed {min_form!r} vs {reported!r}"
            )
    verified = inc is not None and inc.feasible and consistent
    if inc is not None and inc.feasible and not consistent:
        notes["incumbent_verification"] = "OBJECTIVE_INCONSISTENT"
    status = classify_milp_status(
        response.termination, response.status, response.raw_solver_status, verified
    )
    check = check_mip_metadata(
        m.original_sense,
        min_form if verified else None,
        response.objective_value,
        response.mip_dual_bound,
        response.mip_gap,
        response.diagnostics,
        policy,
    )
    notes["solver_metadata_consistency"] = check.state
    notes["solver_metadata_bound_check"] = check.bound
    notes["solver_metadata_gap_check"] = check.gap
    notes["objective_convention"] = "minimization form including offset; sense via the model"
    if check.state == "INCONSISTENT":
        notes["solver_metadata_detail"] = check.detail[:300]
        if status is MilpStatus.SOLVER_REPORTED_WITHIN_GAP:
            status = MilpStatus.FEASIBLE  # contradictory solver claims are not shown as optimal
    notes["milp_status"] = status.value
    notes["optimality_status"] = (
        OptimalityStatus.SOLVER_REPORTED_WITHIN_GAP.value
        if status is MilpStatus.SOLVER_REPORTED_WITHIN_GAP
        else OptimalityStatus.NOT_PROVEN.value
        if verified
        else OptimalityStatus.NOT_APPLICABLE.value
    )

    if verified and inc is not None and objective is not None and x_raw is not None:
        claims.append(
            VerificationClaim(
                claim_kind=_K.DUAL_GAP,
                status=_S.NOT_ATTEMPTED,
                level=_L.NUMERICAL,
                details=(
                    "MILP optimality has no independent certificate; solver-reported "
                    f"bound={response.mip_dual_bound!r}, gap={response.mip_gap!r} are not evidence"
                )[:500],
            )
        )
        # Verified feasible and integral, but optimality is at most solver-reported: UNKNOWN.
        return SolverRuntimeResult(
            outcome=MathOutcome.UNKNOWN, solver_termination=response.termination,
            claims=tuple(claims),
            objective_value=safe_float(objective),
            primal_solution=map_vector(m.variable_ids, x_raw), lowering_evidence=low_evidence,
            metadata=meta(notes),
        )  # fmt: skip

    # No verified incumbent: only an exact certificate may establish infeasibility.
    farkas = relaxation_certificate
    if (
        farkas is not None
        and farkas.certificate_value is not None
        and (inc is None or not inc.feasible)
    ):
        notes["milp_status"] = MilpStatus.INFEASIBLE.value
        notes["optimality_status"] = OptimalityStatus.NOT_APPLICABLE.value
        notes["certificate_source"] = farkas.source
        return SolverRuntimeResult(
            outcome=MathOutcome.INFEASIBLE, solver_termination=response.termination,
            claims=(
                low_claim,
                VerificationClaim(
                    claim_kind=_K.INFEASIBILITY, status=_S.VERIFIED, level=_L.EXACT_RATIONAL,
                    exactness_scope=CANONICALIZED_INPUT_VALUES,
                    details=(
                        "exact Farkas certificate of the LP relaxation proves the MILP infeasible "
                        f"(source: {farkas.source})"
                    ),
                ),
            ),
            lowering_evidence=low_evidence,
            infeasibility_evidence=FarkasEvidence(
                model_sha256=m.model_sha256,
                multipliers={
                    rid: str(mult) for rid, mult in zip(m.row_ids, farkas.multipliers, strict=True)
                },
                certificate_value=str(farkas.certificate_value),
            ),
            metadata=meta(notes),
        )  # fmt: skip
    if response.termination in (
        SolverTermination.INFEASIBLE,
        SolverTermination.UNBOUNDED,
        SolverTermination.UNBOUNDED_OR_INFEASIBLE,
    ):
        claims.append(
            VerificationClaim(
                claim_kind=(
                    _K.INFEASIBILITY
                    if response.termination is SolverTermination.INFEASIBLE
                    else _K.UNBOUNDEDNESS
                ),
                status=_S.INCONCLUSIVE,
                level=_L.NUMERICAL,
                details="solver-reported MILP status without an exact certificate is not evidence",
            )
        )
    if inc is not None and inc.feasible and not consistent:
        notes["incumbent_rejected"] = "objective inconsistent with the solver's report"
    return SolverRuntimeResult(
        outcome=MathOutcome.UNKNOWN, solver_termination=response.termination, claims=tuple(claims),
        primal_solution=map_vector(m.variable_ids, x_raw) if x_raw is not None else None,
        lowering_evidence=low_evidence, metadata=meta(notes),
    )  # fmt: skip
