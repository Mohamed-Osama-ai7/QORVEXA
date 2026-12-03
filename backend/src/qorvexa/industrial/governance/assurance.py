"""What a Production Planning result may and may not claim, and the evidence behind it.

While the P0 independent-verification change is under independent audit it is **not part of this
build**. The solver fabric checks solver candidates, but the downstream trust gate does not
independently re-verify feasibility or certificates. So no result here is presented as verified
correct and no decision is production-approved. This is a constant of the build, deliberately not a
setting: configuration must not be able to switch the warning off.
"""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from qorvexa.industrial.decision_intelligence.explanation import DecisionBrief
from qorvexa.industrial.decision_intelligence.models import ScenarioRun

_F = ConfigDict(frozen=True, extra="forbid")

VERIFICATION_AUTHORITY: Final = "PENDING_INDEPENDENT_AUDIT"
PRODUCTION_APPROVAL: Final = "NOT_APPROVED"


class Assurance(BaseModel):
    model_config = _F
    verification_authority: Literal["PENDING_INDEPENDENT_AUDIT"] = "PENDING_INDEPENDENT_AUDIT"
    production_approval: Literal["NOT_APPROVED"] = "NOT_APPROVED"
    operating_mode: Literal["advisory-read-only"] = "advisory-read-only"
    machine_control: Literal["none"] = "none"
    statement: str = (
        "Advisory only. The independent verification fix is under independent audit and is not "
        "part of this build: the trust gate here does not independently re-verify solver evidence. "
        "No result is verified correct, no optimality is proven, and no decision is approved for "
        "production. QORVEXA never writes to a PLC or machine."
    )


class ClaimSummary(BaseModel):
    model_config = _F
    kind: str
    status: str
    level: str


class ExecutionRecord(BaseModel):
    """How one scenario was solved. Everything here is reported evidence, not a proof."""

    model_config = _F
    scenario_id: str
    spec_sha256: str
    model_sha256: str | None  # canonical Problem IR identity
    selected_engine: str
    selection_reason: str
    selection_detail: str
    solver_termination: str | None
    outcome: str | None
    optimality_tier: str | None
    producer_claims: tuple[ClaimSummary, ...]
    trust_gate: str  # ADMITTED_BY_PRE_AUDIT_GATE or the gate's rejection code


def execution_records(runs: list[ScenarioRun], brief: DecisionBrief) -> tuple[ExecutionRecord, ...]:
    rejected = {r.scenario_id: r.code for r in brief.rejected_scenarios}
    records = []
    for run in runs:
        result = run.result
        meta = {} if result is None else result.metadata
        records.append(
            ExecutionRecord(
                scenario_id=run.scenario_id,
                spec_sha256=run.formulation.manifest.spec_sha256,
                model_sha256=run.model_sha256,
                selected_engine=meta.get("diag_router_engine", "NOT_RECORDED"),
                selection_reason=meta.get("diag_router_reason", "NOT_RECORDED"),
                selection_detail=meta.get("diag_router_detail", ""),
                solver_termination=None if result is None else result.solver_termination.value,
                outcome=None if result is None else result.outcome.value,
                optimality_tier=None if result is None else result.optimality_tier.value,
                producer_claims=()
                if result is None
                else tuple(
                    ClaimSummary(
                        kind=c.claim_kind.value, status=c.status.value, level=c.level.value
                    )
                    for c in result.claims
                ),
                trust_gate=rejected.get(run.scenario_id, "ADMITTED_BY_PRE_AUDIT_GATE"),
            )
        )
    return tuple(records)


class OutcomeRecord(BaseModel):
    """What a person reports happened after a recorded decision. Never read from a machine."""

    model_config = _F
    seq: int = Field(ge=1)
    decision_record_sha256: str
    summary: str
    observed_objective: str | None = None
    data_classification: Literal["synthetic", "operational"]
    recorded_by: str
    recorded_at: str


class WorkflowStage(BaseModel):
    model_config = _F
    stage: str
    status: str
    evidence: dict[str, object] = Field(default_factory=dict)


class WorkflowTrace(BaseModel):
    model_config = _F
    session_id: str
    assurance: Assurance = Field(default_factory=Assurance)
    stages: tuple[WorkflowStage, ...]
    executions: tuple[ExecutionRecord, ...] = ()
    outcomes: tuple[OutcomeRecord, ...] = ()
