"""Business acceptability of the numerical deviation in a verified plan.

Two different questions, never merged:

* **Numerical** (``qorvexa.verification``): is the reported point within solver tolerance of an
  exactly feasible one? Its tolerance is mathematical, relative to each value's size.
* **Business** (here): is the deviation actually present in this plan small enough to act on, in
  the plan's own units? Only a person who owns the process can say, so the limit comes from an
  explicit, versioned, attributed policy. There is **no default limit**, no limit is inferred
  from a name, and no unit is converted.

What is judged is the deviation that is *observed*, not what the tolerance would permit:

* per product: how far the reported quantity is from the exactly feasible witness, or outside its
  entered demand bounds, whichever is larger;
* per resource: by how much the reported quantities exceed the entered capacity.

A deviation of exactly zero needs no limit. A nonzero deviation without a limit for that exact
id, stated in that exact declared unit, over dimensionally validated units, is ``UNKNOWN``.
The mathematical verdict is never changed by anything here. Objective (currency) deviation is
not judged.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from qorvexa.industrial.production_planning.compiler import FormulationManifest

UNKNOWN_ACKNOWLEDGEMENT: Final = "BUSINESS_ACCEPTABILITY_UNKNOWN"
_STRICT = ConfigDict(frozen=True, extra="forbid")


class BusinessStatus(StrEnum):
    NOT_ASSESSED = "NOT_ASSESSED"  # there is no verified plan to judge
    NO_NUMERICAL_DEVIATION = "NO_NUMERICAL_DEVIATION"  # nothing numerical needs accepting
    WITHIN_BUSINESS_LIMITS = "WITHIN_BUSINESS_LIMITS"
    EXCEEDS_BUSINESS_LIMIT = "EXCEEDS_BUSINESS_LIMIT"
    UNKNOWN = "UNKNOWN"  # a person may acknowledge it, unless the policy requires known limits
    # no policy exists for this tenant and one is required: nothing can be accepted until one does
    POLICY_MISSING = "POLICY_MISSING"


Quantity = Literal["product_quantity", "resource_usage"]


class DeviationLimit(BaseModel):
    model_config = _STRICT
    quantity: Quantity
    id: str = Field(min_length=1, max_length=64)  # product id or resource id
    unit: str = Field(min_length=1, max_length=32)  # must equal the declared unit exactly
    max_deviation: Decimal = Field(ge=0, allow_inf_nan=False)
    source: str = Field(min_length=3, max_length=500)  # where this number comes from


PolicyKind = Literal["LIMITS", "NO_LIMITS_ACKNOWLEDGED"]
_TENANT = r"^[a-z0-9][a-z0-9_.-]{0,63}$"  # the pattern tenant ids already have (config.Settings)


class BusinessTolerancePolicy(BaseModel):
    model_config = _STRICT
    schema_version: Literal[1] = 1
    # "NO_LIMITS_ACKNOWLEDGED": the tenant's owner has decided, in writing, to state no limits.
    # That is a configuration someone approved, and it stays distinguishable from no configuration.
    kind: PolicyKind = "LIMITS"
    policy_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    version: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")
    approved_by: str = Field(min_length=1, max_length=128)
    # required: product and resource ids repeat across tenants, so a limit belongs to one tenant
    tenant_id: str = Field(pattern=_TENANT)
    # when true, a scenario whose acceptability is UNKNOWN cannot be recommended or approved
    require_known_limits: bool = False
    limits: tuple[DeviationLimit, ...] = ()

    @model_validator(mode="after")
    def _one_limit_per_quantity(self) -> BusinessTolerancePolicy:
        if self.kind == "NO_LIMITS_ACKNOWLEDGED" and (self.limits or self.require_known_limits):
            raise ValueError("NO_LIMITS_ACKNOWLEDGED: it states no limits and requires none")
        seen: set[tuple[str, str]] = set()
        for limit in self.limits:
            key = (limit.quantity, limit.id)
            if key in seen:  # two answers to one question: never pick one
                raise ValueError(f"CONFLICTING_LIMITS: more than one limit for {key}")
            seen.add(key)
        return self

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode("utf-8")).hexdigest()

    @property
    def reference(self) -> str:
        return f"{self.policy_id}@{self.version}:{self.sha256}"


class PolicyError(ValueError):
    """The configured policy cannot be used. The application must not run without it."""


def load_policy(path: Path) -> BusinessTolerancePolicy:
    try:
        return BusinessTolerancePolicy.model_validate_json(path.read_bytes())
    except (OSError, ValidationError) as exc:
        raise PolicyError(f"BUSINESS_POLICY_INVALID: {path.name}: {exc}") from exc


def load_policies(directory: Path) -> dict[str, BusinessTolerancePolicy]:
    """Every ``*.json`` file of ``directory`` is one tenant's policy. A second policy for a tenant
    is a conflict and a broken file is an error: the application does not start on either."""
    if not directory.is_dir():
        raise PolicyError(f"BUSINESS_POLICY_INVALID: {directory} is not a directory")
    found: dict[str, BusinessTolerancePolicy] = {}
    for path in sorted(directory.glob("*.json")):
        policy = load_policy(path)
        if policy.tenant_id in found:
            raise PolicyError(
                f"CONFLICTING_POLICIES: more than one policy for tenant {policy.tenant_id}"
            )
        found[policy.tenant_id] = policy
    return found


class Deviation(BaseModel):
    model_config = _STRICT
    quantity: Quantity
    id: str
    unit: str
    observed: str  # exact rational
    limit: Decimal | None = None
    judgement: BusinessStatus
    note: str = ""


class BusinessAssessment(BaseModel):
    model_config = _STRICT
    status: BusinessStatus
    limits_required: bool = False
    policy: str = "MISSING"  # "MISSING" = none configured; never confused with a configured one
    reason: str
    deviations: tuple[Deviation, ...] = ()  # only the nonzero ones

    @property
    def blocks_recommendation(self) -> bool:
        if self.status in (BusinessStatus.EXCEEDS_BUSINESS_LIMIT, BusinessStatus.POLICY_MISSING):
            return True
        return self.status is BusinessStatus.UNKNOWN and self.limits_required


def observed_deviations(
    manifest: FormulationManifest,
    reported: Mapping[str, float],
    witness: Mapping[str, Fraction],
) -> list[tuple[Quantity, str, str, Fraction]]:
    """Nonzero deviations of the reported plan. ``witness`` holds only the variables whose exactly
    feasible value differs from the reported one."""
    x = {k: Fraction(v) for k, v in reported.items()}
    found: list[tuple[Quantity, str, str, Fraction]] = []
    for v in manifest.variables:
        value = x[v.variable_id]
        outside = max(Fraction(v.lower) - value, Fraction(0))
        if v.upper is not None:
            outside = max(outside, value - Fraction(v.upper))
        away = abs(witness.get(v.variable_id, value) - value)
        amount = max(outside, away)
        if amount:
            found.append(("product_quantity", v.product_id, v.unit, amount))
    for c in manifest.constraints:
        used = sum((Fraction(t.coefficient) * x[t.variable_id] for t in c.terms), Fraction(0))
        excess = used - Fraction(c.capacity)
        if excess > 0:
            found.append(("resource_usage", c.resource_id, c.unit, excess))
    return found


def assess(
    policy: BusinessTolerancePolicy | None,
    deviations: list[tuple[Quantity, str, str, Fraction]],
    *,
    units_validated: bool,
    policy_required: bool = False,
) -> BusinessAssessment:
    """``policy`` is the tenant's own, or ``None`` if none is configured for it. ``policy_required``
    says that having none must stop a plan that has anything to accept."""
    reference = "MISSING" if policy is None else policy.reference
    required = policy.require_known_limits if policy is not None else policy_required
    if not deviations:
        return BusinessAssessment(
            status=BusinessStatus.NO_NUMERICAL_DEVIATION,
            limits_required=required,
            policy=reference,
            reason="the reported plan meets the entered limits and its witness exactly",
        )
    missing = policy is None and policy_required
    acknowledged_by = (
        policy.approved_by
        if policy is not None and policy.kind == "NO_LIMITS_ACKNOWLEDGED"
        else None
    )
    limits = {} if policy is None else {(i.quantity, i.id): i for i in policy.limits}
    judged: list[Deviation] = []
    for quantity, ident, unit, amount in deviations:
        limit = limits.get((quantity, ident))
        note = ""
        if missing:
            note = "no business tolerance policy is configured for this tenant"
        elif not units_validated:
            note = "units were not dimensionally validated"
        elif acknowledged_by is not None:
            note = f"limits deliberately not stated (approved by {acknowledged_by})"
        elif limit is None:
            note = "no business limit is stated for this quantity"
        elif limit.unit != unit:
            note = f"the limit is stated in {limit.unit}, the plan in {unit}; nothing is converted"
        if note or limit is None:
            judgement = BusinessStatus.UNKNOWN
        elif amount <= Fraction(limit.max_deviation):
            judgement = BusinessStatus.WITHIN_BUSINESS_LIMITS
        else:
            judgement = BusinessStatus.EXCEEDS_BUSINESS_LIMIT
        judged.append(
            Deviation(
                quantity=quantity,
                id=ident,
                unit=unit,
                observed=str(amount),
                limit=None if limit is None else limit.max_deviation,
                judgement=judgement,
                note=note,
            )
        )
    for status in (BusinessStatus.EXCEEDS_BUSINESS_LIMIT, BusinessStatus.UNKNOWN):
        hits = [d for d in judged if d.judgement is status]
        if hits:
            break
    else:
        status, hits = BusinessStatus.WITHIN_BUSINESS_LIMITS, judged
    if missing:
        status = BusinessStatus.POLICY_MISSING
    worst = max(hits, key=lambda d: Fraction(d.observed))
    explanation = (
        f"{len(hits)} quantity(ies) {status.value}; largest: {worst.quantity} {worst.id} "
        f"deviates by {float(Fraction(worst.observed)):.3g} {worst.unit}"
    )
    if worst.note:
        explanation += f" ({worst.note})"
    return BusinessAssessment(
        status=status,
        limits_required=required,
        policy=reference,
        reason=explanation,
        deviations=tuple(judged),
    )


NOT_ASSESSED: Final = BusinessAssessment(
    status=BusinessStatus.NOT_ASSESSED, reason="no verified plan to judge"
)

__all__ = [
    "NOT_ASSESSED",
    "UNKNOWN_ACKNOWLEDGEMENT",
    "BusinessAssessment",
    "BusinessStatus",
    "BusinessTolerancePolicy",
    "Deviation",
    "DeviationLimit",
    "PolicyError",
    "assess",
    "load_policies",
    "load_policy",
    "observed_deviations",
]
