"""What a brief must carry, and be able to reproduce, before it can be approved *now*.

A stored brief is a historical record. Whether it is still **approvable** is a separate question,
answered from today's rules every time:

1. ``check_current_evidence`` (needs only the brief): the baseline and the approved scenario each
   carry exactly one verdict from the *current* verifier rules, with an admissible mathematical
   status and an admissible business status. Missing, duplicated, older or unknown values refuse.
2. Replay (needs the stored inputs; see ``GovernedSessions``): the same decision is rebuilt from
   the *current* ledger and the stored raw solver results by today's verifier and decision code,
   without calling a solver. Only an identical brief may be approved. Nothing is ever upgraded:
   a brief that no longer reproduces stays as it was, and a new decision run must be made.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from qorvexa.contracts.solver_runtime import SolverRuntimeResult
from qorvexa.industrial.decision_intelligence import DecisionBrief
from qorvexa.industrial.decision_intelligence.explanation import (
    BUSINESS_PREFIX,
    GATE_PREFIX,
    EvidenceRef,
)
from qorvexa.industrial.decision_intelligence.models import DecisionConfig
from qorvexa.industrial.production_planning import ScenarioSpec
from qorvexa.industrial.production_planning.acceptance import (
    UNKNOWN_ACKNOWLEDGEMENT,
    BusinessStatus,
)
from qorvexa.verification.recheck import RECHECK_ID, SCALING_POLICY_ID, VerdictStatus

EVIDENCE_SCHEMA: Final = 1
_MATHEMATICAL: Final = frozenset({VerdictStatus.EXACT.value, VerdictStatus.WITHIN_TOLERANCE.value})
_BUSINESS_CLEAR: Final = frozenset(
    {BusinessStatus.NO_NUMERICAL_DEVIATION.value, BusinessStatus.WITHIN_BUSINESS_LIMITS.value}
)


class StoredRun(BaseModel):
    """One solved formulation: what is needed to verify it again."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    scenario_id: str
    spec: ScenarioSpec | None  # None = the baseline
    model_sha256: str | None
    result_json: str | None  # SolverRuntimeResult, exactly as received

    def result(self) -> SolverRuntimeResult | None:
        if self.result_json is None:
            return None
        return SolverRuntimeResult.model_validate_json(self.result_json)


class BriefEvidence(BaseModel):
    """Saved with a brief, in the same transaction."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    schema_version: Literal[1] = 1
    config_json: str  # DecisionConfig, without the business policy (the server's, at approval)
    runs: tuple[StoredRun, ...]
    # What business policy the brief was made under, kept for provenance. Approval always uses the
    # policy in force *now*; a different one makes the brief fail to reproduce.
    business_policy_json: str | None = None
    business_policy_required: bool = False

    def config(self) -> DecisionConfig:
        return DecisionConfig.model_validate_json(self.config_json)


class EvidenceError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _only(ref: EvidenceRef, prefix: str) -> str:
    found = [v[len(prefix) :] for v in ref.verification_levels if v.startswith(prefix)]
    if len(found) != 1:
        what = "is missing" if not found else "appears more than once"
        raise EvidenceError("VERIFICATION_EVIDENCE_INVALID", f"{ref.scenario_id}: {prefix} {what}")
    return found[0]


def check_current_evidence(brief: DecisionBrief, scenario_ids: Sequence[str]) -> None:
    """Refuse unless every named scenario carries current, admissible verification metadata."""
    expected_rules = f"{RECHECK_ID},{SCALING_POLICY_ID}"
    acknowledged_unknown = UNKNOWN_ACKNOWLEDGEMENT in brief.recommendation.unresolved_assumptions
    for scenario_id in dict.fromkeys(scenario_ids):
        refs = [r for r in brief.evidence if r.scenario_id == scenario_id]
        if len(refs) != 1:
            raise EvidenceError(
                "VERIFICATION_EVIDENCE_INVALID", f"{scenario_id}: no single evidence entry"
            )
        rules = _only(refs[0], f"{GATE_PREFIX}rules=")
        if rules != expected_rules:
            raise EvidenceError(
                "STALE_VERIFICATION_RULES",
                f"{scenario_id}: verified under {rules}; current rules are {expected_rules}",
            )
        status = _only(refs[0], f"{GATE_PREFIX}status=")
        if status not in _MATHEMATICAL:
            raise EvidenceError("VERIFICATION_NOT_ADMISSIBLE", f"{scenario_id}: {status}")
        business = _only(refs[0], f"{BUSINESS_PREFIX}status=")
        required = _only(refs[0], f"{BUSINESS_PREFIX}limits_required=")
        if business in _BUSINESS_CLEAR:
            continue
        unknown_ok = (
            business == BusinessStatus.UNKNOWN.value
            and required == "false"
            and acknowledged_unknown
        )
        if not unknown_ok:
            raise EvidenceError("BUSINESS_NOT_ACCEPTABLE", f"{scenario_id}: {business}")


__all__ = [
    "EVIDENCE_SCHEMA",
    "BriefEvidence",
    "EvidenceError",
    "StoredRun",
    "check_current_evidence",
]
