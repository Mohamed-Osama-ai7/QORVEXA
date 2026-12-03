"""Production report builder over *trusted* runtime results.

Only a ``SolverRuntimeResult`` that passes every gate below can yield a recommendation:
  SOLVED, tier GAP_NUMERICAL (never presented as exact optimality), lowering evidence bound to the
  caller-supplied model hash, a VERIFIED primal-feasibility claim, and primal values for exactly the
  manifest's variables. Anything else yields ``NO_VERIFIED_RECOMMENDATION`` with the reason; raw
  candidates are never promoted. Utilization/remaining capacity/demand fulfilment are recomputed
  here from the manifest's business coefficients and the verified primal values (no solver output
  other than the primal vector is used). "At capacity" means within tolerance on that primal
  point; it is not a shadow-price statement (the runtime result carries no verified duals).
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from typing import Final

from pydantic import BaseModel, ConfigDict

from qorvexa.contracts.solver_runtime import (
    MathOutcome,
    OptimalityTier,
    SolverRuntimeResult,
    VerificationClaimKind,
    VerificationLevel,
    VerificationStatus,
)
from qorvexa.industrial.production_planning.compiler import FormulationManifest
from qorvexa.industrial.production_planning.model import ObjectiveMode
from qorvexa.problem_ir.canonical_lp import CanonicalRangedLP
from qorvexa.verification.recheck import Recheck, VerdictStatus, recheck_result, snapshot

REPORT_TOLERANCE: Final = Decimal("1e-6")
_F = ConfigDict(frozen=True, extra="forbid")


class ReportStatus(StrEnum):
    VERIFIED_NUMERICAL_SOLUTION = "VERIFIED_NUMERICAL_SOLUTION"
    INFEASIBLE_VERIFIED = "INFEASIBLE_VERIFIED"
    UNBOUNDED_VERIFIED = "UNBOUNDED_VERIFIED"
    NO_VERIFIED_RECOMMENDATION = "NO_VERIFIED_RECOMMENDATION"


class ProductQuantity(BaseModel):
    model_config = _F
    product_id: str
    variable_id: str
    unit: str
    quantity: Decimal


class ResourceUtilization(BaseModel):
    model_config = _F
    resource_id: str
    unit: str
    capacity: Decimal
    used: Decimal
    remaining: Decimal
    utilization: Decimal | None  # None when capacity is 0
    at_capacity: bool


class DemandFulfillment(BaseModel):
    model_config = _F
    product_id: str
    quantity: Decimal
    minimum: Decimal
    maximum: Decimal | None
    meets_minimum: bool
    at_maximum: bool


class ProductionReport(BaseModel):
    model_config = _F
    status: ReportStatus
    reason: str
    problem_id: str
    mode: ObjectiveMode
    quantities: tuple[ProductQuantity, ...] = ()
    objective_value: Decimal | None = None
    objective_currency: str | None = None
    objective_matches_runtime: bool | None = None
    utilization: tuple[ResourceUtilization, ...] = ()
    demand: tuple[DemandFulfillment, ...] = ()
    bottleneck_resource_ids: tuple[str, ...] = ()
    epistemic_note: str = ""
    # The independent gate's verdict, kept as separate facts. Empty when the gate did not run.
    verification_status: str = ""  # VerdictStatus value
    feasibility: str = ""
    optimality: str = ""
    optimum_lower: str | None = None  # exact rationals enclosing the true optimum
    optimum_upper: str | None = None
    witness_distance: str | None = None  # how far the exactly feasible witness is
    # Business acceptability of the numerical deviation: a separate question from the above
    business_acceptability: str = ""
    business_reason: str = ""
    business_policy: str = ""


_NOTE: Final = (
    "Numerical gap verification only (GAP_NUMERICAL): not an exact optimality proof. "
    "Bottlenecks are resources at capacity on this primal point, not shadow prices."
)


def _verdict_fields(check: Recheck) -> dict[str, str | None]:
    return {
        "verification_status": check.status.value,
        "feasibility": check.feasibility.value,
        "optimality": check.optimality.value,
        "optimum_lower": check.optimum_lower,
        "optimum_upper": check.optimum_upper,
        "witness_distance": check.witness_distance,
    }


def _refused_by_gate(manifest: FormulationManifest, check: Recheck) -> ProductionReport:
    if check.status is VerdictStatus.NUMERICALLY_UNCERTAIN:
        reason = (
            "numerically uncertain: this result could not be independently confirmed, so it is "
            "not offered as a plan. It is not shown to be wrong. Check the data for very large "
            f"coefficients or long chains of linked constraints. Detail: {check.detail}"
        )
    else:
        reason = f"independent verification failed: {check.code}: {check.detail}"
    return _none(manifest, reason).model_copy(update=_verdict_fields(check))


def _none(manifest: FormulationManifest, reason: str) -> ProductionReport:
    return ProductionReport(
        status=ReportStatus.NO_VERIFIED_RECOMMENDATION,
        reason=reason,
        problem_id=manifest.problem_id,
        mode=manifest.mode,
    )


def _claim_ok(
    result: SolverRuntimeResult, kind: VerificationClaimKind, level: VerificationLevel | None = None
) -> bool:
    return any(
        c.claim_kind == kind
        and c.status == VerificationStatus.VERIFIED
        and (level is None or c.level == level)
        for c in result.claims
    )


def _domain_violation(manifest: FormulationManifest, qty: dict[str, Decimal]) -> str | None:
    """Check a plan against the manifest's own data (capacities and demand bounds).

    A second net beside the canonical-model check: it does not go through the compiler's output,
    so an encoding error there cannot hide a plan that breaks the entered limits.
    """
    for c in manifest.constraints:
        used = sum((t.coefficient * qty[t.variable_id] for t in c.terms), Decimal(0))
        if used - c.capacity > REPORT_TOLERANCE * max(Decimal(1), abs(c.capacity)):
            return f"resource {c.resource_id} uses {used} of capacity {c.capacity}"
    for v in manifest.variables:
        q = qty[v.variable_id]
        if v.lower - q > REPORT_TOLERANCE * max(Decimal(1), abs(v.lower)):
            return f"product {v.product_id} quantity {q} is below its minimum {v.lower}"
        if v.upper is not None and q - v.upper > REPORT_TOLERANCE * max(Decimal(1), abs(v.upper)):
            return f"product {v.product_id} quantity {q} is above its maximum {v.upper}"
    return None


def _is_image(number: Fraction | None, entered: Decimal | None, sign: int = 1) -> bool:
    if number is None or entered is None:
        return number is None and entered is None
    return sign * number in (Fraction(entered), Fraction(float(entered)))


def _manifest_mismatch(manifest: FormulationManifest, model: CanonicalRangedLP) -> str | None:
    """Why ``model`` is not exactly the mathematics ``manifest`` describes (None when it is).

    Without this a caller could pair this plan with another problem's model and proof. Compared with
    exact rationals: sense, variables, bounds, objective and every constraint, in both directions.
    A model number may be the entered decimal itself or its nearest binary64 value, which is what
    the canonical ingress produces from it (``0.1`` becomes the double nearest to 0.1).
    """
    sense = manifest.objective.direction.lower()
    if model.original_sense != sense or model.is_mip:
        return "objective sense or variable type differs"
    ids = [v.variable_id for v in manifest.variables]
    if sorted(ids) != sorted(model.variable_ids) or len(set(ids)) != len(ids):
        return "variables differ"
    sign = -1 if sense == "maximize" else 1
    costs = {t.variable_id: t.coefficient for t in manifest.objective.terms}
    if not _is_image(model.offset, manifest.objective.constant, sign):
        return "objective constant differs"
    column = {name: j for j, name in enumerate(model.variable_ids)}
    for variable in manifest.variables:
        j = column[variable.variable_id]
        if not _is_image(model.col_lower[j], variable.lower) or not _is_image(
            model.col_upper[j], variable.upper
        ):
            return f"bounds of {variable.variable_id} differ"
        if not _is_image(model.cost[j], costs.get(variable.variable_id, Decimal(0)), sign):
            return f"objective coefficient of {variable.variable_id} differs"
    rows = {
        row_id: (
            {model.variable_ids[j]: a for j, a in model.rows[i] if a != 0},
            model.row_lower[i],
            model.row_upper[i],
        )
        for i, row_id in enumerate(model.row_ids)
    }
    for constraint in manifest.constraints:
        terms = {t.variable_id: t.coefficient for t in constraint.terms if t.coefficient != 0}
        found = rows.pop(constraint.constraint_id, None)
        if found is None:
            if terms:  # only a row without any term may be absent from the matrix
                return f"constraint {constraint.constraint_id} is missing"
            continue
        coefficients, lower, upper = found
        if (
            lower is not None
            or not _is_image(upper, constraint.capacity)
            or set(coefficients) != set(terms)
            or not all(_is_image(coefficients[name], value) for name, value in terms.items())
        ):
            return f"constraint {constraint.constraint_id} differs"
    return "the model has constraints the plan does not" if rows else None


def build_production_report(
    manifest: FormulationManifest,
    result: SolverRuntimeResult,
    *,
    expected_model_sha256: str,
    model: CanonicalRangedLP,
) -> ProductionReport:
    """The report of ``build_verified_report``."""
    return build_verified_report(
        manifest, result, expected_model_sha256=expected_model_sha256, model=model
    )[0]


def build_verified_report(
    manifest: FormulationManifest,
    result: SolverRuntimeResult,
    *,
    expected_model_sha256: str,
    model: CanonicalRangedLP,
) -> tuple[ProductionReport, Recheck | None]:
    """The report together with the one independent verdict it rests on (``None`` when the
    report was refused before the mathematics was examined). Nothing is cached: the verdict is
    computed here, from these arguments, once."""
    verdicts: list[Recheck] = []

    def judge(m: CanonicalRangedLP, r: SolverRuntimeResult) -> Recheck:
        verdicts.append(recheck_result(m, r))
        return verdicts[-1]

    report = _report(manifest, result, expected_model_sha256, model, judge)
    return report, verdicts[-1] if verdicts else None


def _report(
    manifest: FormulationManifest,
    result: SolverRuntimeResult,
    expected_model_sha256: str,
    model: CanonicalRangedLP,
    judge: Callable[[CanonicalRangedLP, SolverRuntimeResult], Recheck],
) -> ProductionReport:
    """Report a result, issuing a verified status only after re-verifying it independently.

    ``model`` is the canonical model the caller derived from the problem. The result's claims are
    necessary but never sufficient: ``recheck_result`` must confirm the mathematics.
    """
    fresh = snapshot(result)
    if fresh is None:
        return _none(manifest, "result is not a valid SolverRuntimeResult")
    result = fresh
    if model.model_sha256 != expected_model_sha256:
        return _none(manifest, "supplied canonical model does not match the expected model hash")
    mismatch = _manifest_mismatch(manifest, model)
    if mismatch is not None:
        return _none(manifest, f"the model does not describe this plan: {mismatch}")
    low = result.lowering_evidence
    if low is None or low.model_sha256 != expected_model_sha256:
        return _none(manifest, "result is not bound to the expected canonical model hash")

    if result.outcome == MathOutcome.INFEASIBLE:
        ev = result.infeasibility_evidence
        if (
            ev is not None
            and ev.model_sha256 == expected_model_sha256
            and _claim_ok(
                result, VerificationClaimKind.INFEASIBILITY, VerificationLevel.EXACT_RATIONAL
            )
        ):
            check = judge(model, result)
            if not check.accepted:
                return _refused_by_gate(manifest, check)
            return ProductionReport(
                **_verdict_fields(check),
                status=ReportStatus.INFEASIBLE_VERIFIED,
                reason="exact Farkas certificate: no production plan satisfies all constraints",
                problem_id=manifest.problem_id,
                mode=manifest.mode,
            )
        return _none(manifest, "infeasibility claim lacks bound exact evidence")
    if result.outcome == MathOutcome.UNBOUNDED:
        ev2 = result.unbounded_evidence
        if (
            ev2 is not None
            and ev2.model_sha256 == expected_model_sha256
            and _claim_ok(
                result, VerificationClaimKind.UNBOUNDEDNESS, VerificationLevel.EXACT_RATIONAL
            )
        ):
            check = judge(model, result)
            if not check.accepted:
                return _refused_by_gate(manifest, check)
            return ProductionReport(
                **_verdict_fields(check),
                status=ReportStatus.UNBOUNDED_VERIFIED,
                reason="exact unbounded ray: objective is unbounded; add capacity or demand limits",
                problem_id=manifest.problem_id,
                mode=manifest.mode,
            )
        return _none(manifest, "unboundedness claim lacks bound exact evidence")
    if (
        result.outcome != MathOutcome.SOLVED
        or result.optimality_tier != OptimalityTier.GAP_NUMERICAL
    ):
        return _none(manifest, f"outcome {result.outcome.value} carries no verified solution")
    if not _claim_ok(result, VerificationClaimKind.PRIMAL_FEASIBILITY):
        return _none(manifest, "primal feasibility is not verified")
    primal = result.primal_solution
    ids = {v.variable_id for v in manifest.variables}
    if primal is None or set(primal) != ids:
        return _none(manifest, "primal solution does not match the formulation's variables")

    qty = {v.variable_id: Decimal(repr(float(primal[v.variable_id]))) for v in manifest.variables}
    check = judge(model, result)
    # OBJECTIVE_MISMATCH is raised only after every other check passed. It still gets NO verified
    # status (a caller reading only ``status`` must not be misled); the flag says why.
    if not check.accepted and check.code != "OBJECTIVE_MISMATCH":
        return _refused_by_gate(manifest, check)
    violation = _domain_violation(manifest, qty)
    if violation is not None:
        return _none(manifest, f"independent verification failed: DOMAIN_CHECK: {violation}")
    coef_obj = {t.variable_id: t.coefficient for t in manifest.objective.terms}
    objective = sum((coef_obj[k] * qty[k] for k in qty), Decimal(0)) + manifest.objective.constant
    if not check.accepted:
        return ProductionReport(
            status=ReportStatus.NO_VERIFIED_RECOMMENDATION,
            reason="the reported objective disagrees with the verified plan",
            problem_id=manifest.problem_id,
            mode=manifest.mode,
            objective_value=objective,
            objective_matches_runtime=False,
        )

    quantities = tuple(
        ProductQuantity(
            product_id=v.product_id,
            variable_id=v.variable_id,
            unit=v.unit,
            quantity=qty[v.variable_id],
        )
        for v in manifest.variables
    )
    utils: list[ResourceUtilization] = []
    for c in manifest.constraints:
        used = sum((t.coefficient * qty[t.variable_id] for t in c.terms), Decimal(0))
        tol = REPORT_TOLERANCE * abs(c.capacity)  # relative: see at_maximum
        utils.append(
            ResourceUtilization(
                resource_id=c.resource_id,
                unit=c.unit,
                capacity=c.capacity,
                used=used,
                remaining=c.capacity - used,
                utilization=None if c.capacity == 0 else used / c.capacity,
                at_capacity=abs(c.capacity - used) <= tol,
            )
        )
    dem: list[DemandFulfillment] = []
    for v in manifest.variables:
        q = qty[v.variable_id]
        tol = REPORT_TOLERANCE * max(Decimal(1), abs(v.lower))
        dem.append(
            DemandFulfillment(
                product_id=v.product_id,
                quantity=q,
                minimum=v.lower,
                maximum=v.upper,
                meets_minimum=q >= v.lower - tol,
                # relative to the limit itself: a tiny limit is not "reached" by zero
                at_maximum=v.upper is not None
                and abs(v.upper - q) <= REPORT_TOLERANCE * abs(v.upper),
            )
        )
    runtime_obj = result.objective_value
    matches = None
    if runtime_obj is not None:
        matches = abs(Decimal(repr(runtime_obj)) - objective) <= REPORT_TOLERANCE * max(
            Decimal(1), abs(objective)
        )
    return ProductionReport(
        **_verdict_fields(check),
        status=ReportStatus.VERIFIED_NUMERICAL_SOLUTION,
        reason="result re-verified against the canonical model: exact primal/dual numerical gap",
        problem_id=manifest.problem_id,
        mode=manifest.mode,
        quantities=quantities,
        objective_value=objective,
        objective_currency=manifest.objective.currency,
        objective_matches_runtime=matches,
        utilization=tuple(utils),
        demand=tuple(dem),
        bottleneck_resource_ids=tuple(u.resource_id for u in utils if u.at_capacity),
        epistemic_note=_NOTE,
    )
