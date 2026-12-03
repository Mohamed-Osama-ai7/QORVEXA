"""Consolidation regressions for the adversarial review (ADV-P1-01, -02, -03). SYNTHETIC data.

Library level: the approval race (barriers, never sleeps), per-tenant business policy, and the
separation-of-duties matrix. ``test_governance_routes.py`` covers the HTTP gate (ADV-P0-01).
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

from qorvexa.industrial.formulation import ActorKind
from qorvexa.industrial.governance.authz import Principal, Role
from qorvexa.industrial.governance.decisions import DecisionError, Verdict
from qorvexa.industrial.governance.store import StoreError
from tests.test_numerical_governance import (
    APPROVER,
    MACHINE_120,
    PLANNER,
    SID,
    TENANT,
    THIRDS,
    THIRDS_LIMITS,
    approve,
    by_tenant,
    decided,
    policy,
    sessions,
)

OTHER = "globex"


def approvals(service: Any, who: Principal = APPROVER) -> list[Any]:
    return [r for r in service.history(SID, who).records if r.verdict is Verdict.APPROVED]


# ------------------------------------------------------------------ ADV-P1-01: the approval race
def test_a_fact_changed_between_replay_and_commit_voids_the_approval(tmp_path: Path) -> None:
    """The ledger moves after the replay verified it and before the approval commits."""
    db = tmp_path / "g.db"
    service, brief = decided(db)
    rec = brief.recommendation
    replayed, may_commit = threading.Barrier(2, timeout=60), threading.Barrier(2, timeout=60)
    failures: list[BaseException] = []

    def mutate() -> None:
        try:
            replayed.wait()  # the approval has replayed the current ledger
            sessions(db, solver=False).assert_fact(
                PLANNER, SID, "problem:title", "Renamed after the replay"
            )
            may_commit.wait()
        except BaseException as exc:
            failures.append(exc)

    def hold() -> None:
        replayed.wait()
        may_commit.wait()

    worker = threading.Thread(target=mutate)
    worker.start()
    with pytest.raises(StoreError) as caught:
        service.decide_on(
            APPROVER,
            SID,
            brief.brief_sha256,
            Verdict.APPROVED,
            rec.recommended_scenario_id,
            frozenset(rec.unresolved_assumptions),
            "SYNTHETIC review racing a change",
            after_replay=hold,
        )
    worker.join(timeout=60)
    assert not failures, failures
    assert caught.value.code == "STALE_HEAD"
    assert approvals(service) == []  # nothing was recorded
    # the facts the replay verified are gone: the same brief now fails closed, whatever happens
    with pytest.raises(DecisionError) as again:
        approve(service, brief)
    assert again.value.code in {"STALE_FORMULATION", "NOT_REPRODUCIBLE"}


def test_a_change_that_leaves_the_formulation_alone_still_voids_the_approval(
    tmp_path: Path,
) -> None:
    """An appended ledger entry is a change even when the planning problem is the same."""
    db = tmp_path / "g.db"
    service, brief = decided(db)
    rec = brief.recommendation

    def move_head() -> None:  # the same value again: a new ledger entry, the same problem
        sessions(db, solver=False).assert_fact(PLANNER, SID, "problem:title", "Weekly product mix")

    with pytest.raises(StoreError) as caught:
        service.decide_on(
            APPROVER,
            SID,
            brief.brief_sha256,
            Verdict.APPROVED,
            rec.recommended_scenario_id,
            frozenset(rec.unresolved_assumptions),
            "SYNTHETIC review of a moved head",
            after_replay=move_head,
        )
    assert caught.value.code == "STALE_HEAD"
    assert approvals(service) == []


def test_an_unchanged_ledger_is_approved_through_the_same_path(tmp_path: Path) -> None:
    service, brief = decided(tmp_path / "g.db")
    rec = brief.recommendation
    record = service.decide_on(
        APPROVER,
        SID,
        brief.brief_sha256,
        Verdict.APPROVED,
        rec.recommended_scenario_id,
        frozenset(rec.unresolved_assumptions),
        "SYNTHETIC review, nothing moved",
        after_replay=lambda: None,
    )
    assert record.verdict is Verdict.APPROVED and len(approvals(service)) == 1


# ------------------------------------------------------------------ ADV-P1-02: tenant policy
def two_tenant_service(db: Path, **options: Any) -> Any:
    return sessions(db, **options)


def other_principals() -> tuple[Principal, Principal]:
    return (
        Principal("gil", ActorKind.HUMAN, frozenset({Role.PLANNER}), tenant_id=OTHER),
        Principal("gus", ActorKind.HUMAN, frozenset({Role.APPROVER}), tenant_id=OTHER),
    )


def decide_for(service: Any, who: Principal, facts: dict[str, str]) -> Any:
    service.create(who, SID, "[SYNTHETIC] tenant run")
    for key, value in facts.items():
        service.assert_fact(who, SID, key, value)
    return service.run_decision(who, SID, [MACHINE_120])


def lines(brief: Any) -> list[str]:
    return [level for e in brief.evidence for level in e.verification_levels]


def test_a_secondary_tenant_without_a_policy_is_blocked_not_defaulted(tmp_path: Path) -> None:
    chosen = policy(*THIRDS_LIMITS, require_known_limits=True)
    service = two_tenant_service(
        tmp_path / "g.db", business_policies=by_tenant(chosen), require_business_policy=True
    )
    planner_a, _ = PLANNER, APPROVER
    brief_a = decide_for(service, planner_a, THIRDS)
    planner_b, approver_b = other_principals()
    brief_b = decide_for(service, planner_b, THIRDS)
    assert any(f"policy={chosen.reference}" in x for x in lines(brief_a))
    assert not any(chosen.reference in x for x in lines(brief_b))  # never tenant A's policy
    assert any("policy=MISSING" in x for x in lines(brief_b))
    assert any("POLICY_MISSING" in x for x in lines(brief_b))
    assert brief_b.recommendation.status.value == "NO_VERIFIED_RECOMMENDATION"
    rec = brief_b.recommendation
    with pytest.raises(DecisionError, match="NOT_APPROVABLE"):
        service.decide_on(
            approver_b,
            SID,
            brief_b.brief_sha256,
            Verdict.APPROVED,
            rec.recommended_scenario_id,
            frozenset(rec.unresolved_assumptions),
            "SYNTHETIC review of an unconfigured tenant",
        )
    assert approvals(service, approver_b) == []


def test_two_authorized_tenants_each_get_their_own_policy(tmp_path: Path) -> None:
    mine = policy(*THIRDS_LIMITS, require_known_limits=True)
    theirs = policy(*THIRDS_LIMITS, tenant_id=OTHER, policy_id="globex-policy", version="7")
    service = two_tenant_service(
        tmp_path / "g.db",
        business_policies={TENANT: mine, OTHER: theirs},
        require_business_policy=True,
    )
    brief_a = decide_for(service, PLANNER, THIRDS)
    planner_b, approver_b = other_principals()
    brief_b = decide_for(service, planner_b, THIRDS)
    assert all(
        f"policy={mine.reference}" in "|".join(e.verification_levels) for e in brief_a.evidence
    )
    assert all(
        f"policy={theirs.reference}" in "|".join(e.verification_levels) for e in brief_b.evidence
    )
    assert mine.reference != theirs.reference
    assert approve(service, brief_a).verdict is Verdict.APPROVED
    rec = brief_b.recommendation
    verdict = service.decide_on(
        approver_b,
        SID,
        brief_b.brief_sha256,
        Verdict.APPROVED,
        rec.recommended_scenario_id,
        frozenset(rec.unresolved_assumptions),
        "SYNTHETIC review in the second tenant",
    )
    assert verdict.verdict is Verdict.APPROVED
    # replay in tenant B uses tenant B's policy: A's approval did not touch B's history
    assert len(approvals(service, approver_b)) == 1 and len(approvals(service)) == 1


def test_a_configured_no_limits_policy_is_not_a_missing_one(tmp_path: Path) -> None:
    stated_none = policy(kind="NO_LIMITS_ACKNOWLEDGED", policy_id="none-stated")
    service = two_tenant_service(
        tmp_path / "g.db", business_policies=by_tenant(stated_none), require_business_policy=True
    )
    brief_a = decide_for(service, PLANNER, THIRDS)
    planner_b, _ = other_principals()
    brief_b = decide_for(service, planner_b, THIRDS)
    assert any(f"policy={stated_none.reference}" in x for x in lines(brief_a))
    assert not any("policy=MISSING" in x for x in lines(brief_a))
    assert any("policy=MISSING" in x for x in lines(brief_b))  # distinguishable from "none stated"
    assert brief_a.recommendation.status.value != "NO_VERIFIED_RECOMMENDATION" or any(
        "UNKNOWN" in x for x in lines(brief_a)
    )


def test_without_any_configuration_nothing_is_blocked_and_nothing_is_invented(
    tmp_path: Path,
) -> None:
    service = two_tenant_service(tmp_path / "g.db")  # no policies, not required
    brief = decide_for(service, PLANNER, THIRDS)
    assert all("policy=MISSING" in "|".join(e.verification_levels) for e in brief.evidence)
    assert not any("POLICY_MISSING" in x for x in lines(brief))


# ------------------------------------------------------------------ ADV-P1-03: separation of duties
BOTH = Principal(
    "solo", ActorKind.HUMAN, frozenset({Role.PLANNER, Role.APPROVER}), tenant_id=TENANT
)


@pytest.mark.parametrize(
    ("production", "allow_self", "outcome"),
    [
        (False, False, "REFUSED"),  # development/test, separation required (the default setting)
        (False, True, "APPROVED"),  # only an explicit opt-out allows it, and never in production
        (True, False, "BLOCKED"),  # production: every approval is blocked
        (True, True, "BLOCKED"),  # ... and an opt-out cannot lift that floor
    ],
)
def test_self_approval_matrix(
    tmp_path: Path, production: bool, allow_self: bool, outcome: str
) -> None:
    db = tmp_path / "g.db"
    service = sessions(db, production=production, allow_self_approval=allow_self)
    service.create(BOTH, SID, "[SYNTHETIC] self review")
    for key, value in THIRDS.items():
        service.assert_fact(BOTH, SID, key, value)
    brief = service.run_decision(BOTH, SID, [MACHINE_120])
    rec = brief.recommendation
    args = (
        BOTH,
        SID,
        brief.brief_sha256,
        Verdict.APPROVED,
        rec.recommended_scenario_id,
        frozenset(rec.unresolved_assumptions),
        "SYNTHETIC approval by the planner",
    )
    if outcome == "APPROVED":
        assert service.decide_on(*args).self_approved is True
        return
    with pytest.raises(Exception) as caught:
        service.decide_on(*args)
    text = f"{getattr(caught.value, 'code', '')} {caught.value}"
    assert ("PRODUCTION_APPROVAL_BLOCKED" if outcome == "BLOCKED" else "SELF") in text.upper() or (
        outcome == "REFUSED" and "SEPARAT" in text.upper()
    ), text
    assert approvals(service, BOTH) == []
