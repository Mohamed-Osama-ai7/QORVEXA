"""The whole Production Planning workflow over HTTP, on the application's OWN composition.

Nothing is injected into ``app.state``: strict admission, the bounded solver pool, real HiGHS
subprocesses, per-tenant stores and the tenant audit chain. All business data is SYNTHETIC.
Expected optima are hand-derived: base 40A+30B with 2A+B<=100, A+B<=80, A<=40 is 2600; raising the
machine hours to 120 gives 2800.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qorvexa.api.app import create_app
from qorvexa.db.audit import AuditUnavailableError
from tests.auth_helpers import AuthKit
from tests.test_formulation import FACTS as LEGACY_FACTS
from tests.test_unit_aware_formulation import strict

API = "/api/v1/industrial"
FACTS = strict()  # unit-complete: the application admits nothing without unit evidence
CLAIMS = [{"key": k, "value": v, "quote": f"{k} is {v}"} for k, v in FACTS.items()]
TEXT = "SYNTHETIC DEMONSTRATION DATA\n" + "\n".join(f"{k} is {v}" for k, v in FACTS.items())
SCENARIO = {
    "scenario_id": "MACH120",
    "description": "SYNTHETIC what-if: 120 machine hours",
    "changes": [{"kind": "capacity", "resource_id": "MACHINE", "capacity": "120"}],
}
STAGES = [
    "INDUSTRIAL_INPUT",
    "UNDERSTANDING_ONTOLOGY",
    "CANONICAL_PROBLEM_IR",
    "MATHEMATICAL_FORMULATION",
    "SOLVER_SELECTION",
    "SOLVER_EXECUTION",
    "INDEPENDENT_VERIFICATION",
    "DECISION_INTELLIGENCE",
    "HUMAN_APPROVAL",
    "AUDIT",
    "OUTCOME",
]


@pytest.fixture
def kit(tmp_path: Path) -> AuthKit:
    return AuthKit(tmp_path)


@pytest.fixture
def client(kit: AuthKit) -> Iterator[TestClient]:
    with TestClient(create_app(kit.settings())) as running:
        yield running


@pytest.fixture
def planner(kit: AuthKit) -> dict[str, str]:
    return kit.headers(sub="pat_planner", roles=("engineer",))


@pytest.fixture
def approver(kit: AuthKit) -> dict[str, str]:
    return kit.headers(sub="ari_approver", roles=("approver",))


def ok(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, (response.status_code, response.text[:600])
    return response.json()


def trace(client: TestClient, headers: dict[str, str], sid: str) -> dict[str, Any]:
    return ok(client.get(f"{API}/sessions/{sid}/workflow", headers=headers))  # type: ignore[no-any-return]


def by_stage(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {s["stage"]: s for s in body["stages"]}


def ready_session(client: TestClient, planner: dict[str, str], sid: str) -> None:
    ok(
        client.post(
            f"{API}/sessions", headers=planner, json={"session_id": sid, "title": "[SYNTHETIC]"}
        ),
        201,
    )
    ingested = ok(
        client.post(
            f"{API}/sessions/{sid}/ingest", headers=planner, json={"text": TEXT, "claims": CLAIMS}
        )
    )
    assert ingested["accepted_count"] == len(FACTS), ingested["rejected"]
    state = ok(
        client.post(f"{API}/sessions/{sid}/confirm", headers=planner, json={"keys": list(FACTS)})
    )
    if state["status"] != "READY":
        state = ok(
            client.post(
                f"{API}/sessions/{sid}/assume",
                headers=planner,
                json={"rationale": "SYNTHETIC demo defaults"},
            )
        )
    assert state["status"] == "READY", state["issues"]


def test_the_whole_workflow_runs_on_the_real_application(
    client: TestClient, planner: dict[str, str], approver: dict[str, str]
) -> None:
    sid = "E2E-1"
    ready_session(client, planner, sid)

    before = by_stage(trace(client, planner, sid))
    assert list(before) == STAGES
    assert before["SOLVER_EXECUTION"]["status"] == "PENDING"
    assert before["CANONICAL_PROBLEM_IR"]["status"] == "BUILT"

    brief = ok(
        client.post(f"{API}/sessions/{sid}/decide", headers=planner, json={"scenarios": [SCENARIO]})
    )
    assert not brief["rejected_scenarios"], brief["rejected_scenarios"]
    # a second person (the approver) can load exactly the brief that was produced
    assert ok(client.get(f"{API}/sessions/{sid}/brief", headers=approver)) == brief

    solved = trace(client, planner, sid)
    stages = by_stage(solved)
    assert [e["scenario_id"] for e in solved["executions"]] == ["BASE", "MACH120"]
    for execution in solved["executions"]:
        assert execution["selected_engine"].upper() == "HIGHS", execution
        assert execution["selection_reason"] != "NOT_RECORDED"
        assert execution["outcome"] == "SOLVED"
        assert execution["optimality_tier"] != "PROVEN"
        assert len(execution["model_sha256"]) == 64
    assert solved["executions"][0]["model_sha256"] != solved["executions"][1]["model_sha256"]
    assert (
        stages["CANONICAL_PROBLEM_IR"]["evidence"]["model_sha256"]
        == (solved["executions"][0]["model_sha256"])
    )
    assert stages["INDEPENDENT_VERIFICATION"]["status"] == "PENDING_INDEPENDENT_AUDIT"
    assert stages["INDEPENDENT_VERIFICATION"]["evidence"]["independently_verified"] is False
    assert stages["DECISION_INTELLIGENCE"]["status"] == "BRIEF_AVAILABLE_UNVERIFIED"
    assert stages["HUMAN_APPROVAL"]["status"] == "PENDING"

    record = ok(
        client.post(
            f"{API}/sessions/{sid}/decide-on",
            headers=approver,
            json={
                "brief_sha256": brief["brief_sha256"],
                "verdict": "APPROVED",
                "scenario_id": brief["recommendation"]["recommended_scenario_id"],
                "acknowledged": brief["recommendation"]["unresolved_assumptions"],
                "reason": "SYNTHETIC review",
            },
        )
    )
    reported = ok(
        client.post(
            f"{API}/sessions/{sid}/outcomes",
            headers=planner,
            json={
                "decision_record_sha256": record["record_sha256"],
                "summary": "SYNTHETIC outcome entered by a person",
                "observed_objective": "2750",
                "data_classification": "synthetic",
            },
        ),
        201,
    )
    assert reported["seq"] == 1 and reported["recorded_by"] == "pat_planner"

    final = trace(client, approver, sid)
    stages = by_stage(final)
    assert stages["HUMAN_APPROVAL"]["status"] == "HUMAN_REVIEW_RECORDED"
    assert stages["HUMAN_APPROVAL"]["evidence"]["production_approval"] == "NOT_APPROVED"
    assert final["assurance"]["production_approval"] == "NOT_APPROVED"
    assert final["assurance"]["machine_control"] == "none"
    assert stages["AUDIT"]["status"] == "CHAIN_VALID"
    assert stages["AUDIT"]["evidence"]["tenant_events"] >= 6
    assert stages["OUTCOME"]["status"] == "REPORTED"


def test_an_outcome_needs_a_real_decision_and_stays_in_its_tenant(
    client: TestClient, kit: AuthKit, planner: dict[str, str]
) -> None:
    ready_session(client, planner, "E2E-2")
    body = {
        "decision_record_sha256": "0" * 64,
        "summary": "invented",
        "data_classification": "synthetic",
    }
    invented = client.post(f"{API}/sessions/E2E-2/outcomes", headers=planner, json=body)
    assert invented.status_code == 400 and "UNKNOWN_DECISION" in invented.text
    rival = kit.headers(sub="rex", tenant="rival", roles=("engineer",))
    for call in (
        client.get(f"{API}/sessions/E2E-2/workflow", headers=rival),
        client.post(f"{API}/sessions/E2E-2/outcomes", headers=rival, json=body),
        client.get(f"{API}/sessions/E2E-2/brief", headers=rival),
    ):
        assert call.status_code == 404, call.text[:200]


def test_nothing_is_solved_when_the_audit_log_is_unavailable(
    client: TestClient, planner: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    ready_session(client, planner, "E2E-3")

    def broken(*args: object, **kwargs: object) -> None:
        raise AuditUnavailableError("audit storage offline")

    monkeypatch.setattr("qorvexa.api.industrial.append_audit", broken)
    refused = client.post(f"{API}/sessions/E2E-3/decide", headers=planner, json={"scenarios": []})
    assert refused.status_code == 503, refused.text[:200]
    monkeypatch.undo()
    assert trace(client, planner, "E2E-3")["executions"] == []


def test_production_refuses_to_record_an_approval(tmp_path: Path) -> None:
    from qorvexa.industrial.formulation import ActorKind
    from qorvexa.industrial.governance import GovernedSessions, SqliteStore, Verdict
    from qorvexa.industrial.governance.authz import Principal, Role
    from qorvexa.industrial.governance.decisions import DecisionError
    from qorvexa.solver_fabric import LPOrchestrator
    from qorvexa.solver_fabric.highs_adapter import HighsAdapter

    sessions = GovernedSessions(
        SqliteStore(tmp_path / "p.db"), LPOrchestrator(HighsAdapter()), production=True
    )
    boss = Principal("ari", ActorKind.HUMAN, frozenset({Role.APPROVER}))
    with pytest.raises(DecisionError, match="PRODUCTION_APPROVAL_BLOCKED"):
        sessions.decide_on(boss, "any", "0" * 64, Verdict.APPROVED, None, frozenset(), "ship it")


def test_facts_without_units_are_refused_with_422_and_nothing_is_solved(
    client: TestClient, planner: dict[str, str]
) -> None:
    ok(
        client.post(f"{API}/sessions", headers=planner, json={"session_id": "E2E-4", "title": "u"}),
        201,
    )
    for key, value in LEGACY_FACTS.items():
        ok(
            client.post(
                f"{API}/sessions/E2E-4/assert", headers=planner, json={"key": key, "value": value}
            )
        )
    refused = client.post(f"{API}/sessions/E2E-4/decide", headers=planner, json={"scenarios": []})
    assert refused.status_code == 422 and "UNIT_EVIDENCE_MISSING" in refused.text, refused.text[
        :300
    ]
    assert trace(client, planner, "E2E-4")["executions"] == []


def test_a_failed_completion_event_never_claims_that_nothing_was_applied(
    client: TestClient,
    planner: dict[str, str],
    approver: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The intent event is recorded before acting; if only the completion event fails, the work
    already exists, so the caller must receive it rather than "the request was not applied"."""
    from qorvexa.api import persistence_support

    ready_session(client, planner, "E2E-5")
    real = persistence_support.record_delivered_event

    def fails_on_completion(session: Any, event_id: str, event: Any) -> bool:
        if event["action"] in {"planning.brief_created", "planning.review_recorded"}:
            raise AuditUnavailableError("audit storage offline")
        return real(session, event_id, event)

    monkeypatch.setattr(persistence_support, "record_delivered_event", fails_on_completion)
    brief = ok(client.post(f"{API}/sessions/E2E-5/decide", headers=planner, json={"scenarios": []}))
    record = ok(
        client.post(
            f"{API}/sessions/E2E-5/decide-on",
            headers=approver,
            json={
                "brief_sha256": brief["brief_sha256"],
                "verdict": "REJECTED",
                "reason": "SYNTHETIC rejection for the audit test",
            },
        )
    )
    history = ok(client.get(f"{API}/sessions/E2E-5/history", headers=approver))
    assert [r["record_sha256"] for r in history["records"]] == [record["record_sha256"]]
    assert client.app.state.db.audit_failures >= 2  # type: ignore[attr-defined]
    # not lost: the completion events are still pending and are delivered once storage returns
    monkeypatch.undo()
    ok(
        client.post(f"{API}/sessions", headers=planner, json={"session_id": "E2E-6", "title": "r"}),
        201,
    )
    stages = by_stage(trace(client, planner, "E2E-5"))
    assert stages["AUDIT"]["status"] == "CHAIN_VALID"
    with client.app.state.db.session() as session:  # type: ignore[attr-defined]
        from sqlalchemy import select

        from qorvexa.db.models import AuditEvent

        actions = [e.action for e in session.execute(select(AuditEvent)).scalars()]
    assert actions.count("planning.brief_created") == 1
    assert actions.count("planning.review_recorded") == 1
