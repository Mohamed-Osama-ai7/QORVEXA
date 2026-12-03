"""DR-P1-1: a caller who may not report an outcome must leave no "allowed" audit event and no
other trace, with or without an Idempotency-Key. SYNTHETIC data."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.auth_helpers import AuthKit
from tests.persistence.test_api_reliability import (
    audit_rows,
    auditor,
    boss,
    health,
    kit,
    planner,
    review_body,
    server,
    solve,
)
from tests.test_planning_workflow_e2e import API, ok, ready_session, trace

__all__ = ["auditor", "boss", "kit", "planner"]  # fixtures

SID = "AUTHZ-1"
INTENT = "planning.outcome_report_requested"
DENIED_ROLES = [("viewer",), ("auditor",), ("terminology_reviewer",), ()]
ALLOWED_ROLES = [("engineer",), ("approver",), ("admin",)]
KEYS = [None, "outcome-authz-key-1"]


@pytest.fixture
def decided(
    kit: AuthKit, planner: dict[str, str], boss: dict[str, str]
) -> Iterator[tuple[TestClient, dict[str, Any]]]:
    """A session with one recorded human decision, and a valid outcome body for it."""
    with server(kit) as client:
        ready_session(client, planner, SID)
        brief = ok(solve(client, planner, SID))
        record = ok(
            client.post(f"{API}/sessions/{SID}/decide-on", headers=boss, json=review_body(brief))
        )
        yield (
            client,
            {
                "decision_record_sha256": record["record_sha256"],
                "summary": "SYNTHETIC outcome",
                "data_classification": "synthetic",
            },
        )


def post(
    client: TestClient,
    headers: dict[str, str],
    body: dict[str, Any],
    key: str | None,
    sid: str = SID,
) -> Any:
    extra = {} if key is None else {"Idempotency-Key": key}
    return client.post(f"{API}/sessions/{sid}/outcomes", headers={**headers, **extra}, json=body)


def snapshot(client: TestClient, planner: dict[str, str], auditor: dict[str, str]) -> Any:
    return (
        [(r.id, r.actor_id, r.action, r.outcome) for r in audit_rows(client)],
        trace(client, planner, SID)["outcomes"],
        health(client, auditor)["outbox"],
    )


def only_the_denial_was_recorded(before: Any, after: Any) -> None:
    """The central gate audits every denial: the one new event is that refusal; no data changed."""
    assert after[0][:-1] == before[0] and after[1] == before[1]
    assert after[0][-1][1:] == ("vic", "authz.denied", "denied")
    assert {k: v for k, v in after[2].items() if k != "delivered"} == {
        k: v for k, v in before[2].items() if k != "delivered"
    }


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("roles", DENIED_ROLES)
def test_a_denied_caller_gets_403_and_changes_nothing(
    kit: AuthKit,
    planner: dict[str, str],
    auditor: dict[str, str],
    decided: tuple[TestClient, dict[str, Any]],
    roles: tuple[str, ...],
    key: str | None,
) -> None:
    client, body = decided
    intruder = kit.headers(sub="vic", roles=roles)
    before = snapshot(client, planner, auditor)
    response = post(client, intruder, body, key)
    assert response.status_code == 403, response.text
    only_the_denial_was_recorded(before, snapshot(client, planner, auditor))
    assert [r.action for r in audit_rows(client) if r.actor_id == "vic"] == ["authz.denied"]


@pytest.mark.parametrize("key", KEYS)
def test_a_denied_caller_learns_nothing_about_which_sessions_exist(
    kit: AuthKit, decided: tuple[TestClient, dict[str, Any]], key: str | None
) -> None:
    client, body = decided
    viewer = kit.headers(sub="vic", roles=("viewer",))
    assert post(client, viewer, body, key, sid="NO-SUCH").status_code == 403


def test_a_viewer_cannot_replay_a_key_that_an_authorized_caller_used(
    kit: AuthKit,
    planner: dict[str, str],
    auditor: dict[str, str],
    decided: tuple[TestClient, dict[str, Any]],
) -> None:
    client, body = decided
    ok(post(client, planner, body, KEYS[1]), 201)
    before = snapshot(client, planner, auditor)
    response = post(client, kit.headers(sub="vic", roles=("viewer",)), body, KEYS[1])
    assert response.status_code == 403
    assert "Idempotency-Replayed" not in response.headers
    only_the_denial_was_recorded(before, snapshot(client, planner, auditor))


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("roles", ALLOWED_ROLES)
def test_an_authorized_caller_is_recorded_intent_first_and_once(
    kit: AuthKit,
    planner: dict[str, str],
    auditor: dict[str, str],
    decided: tuple[TestClient, dict[str, Any]],
    roles: tuple[str, ...],
    key: str | None,
) -> None:
    client, body = decided
    actor = kit.headers(sub="rae", roles=roles)
    before_ids = {r.id for r in audit_rows(client)}
    ok(post(client, actor, body, key), 201)
    new = [r for r in audit_rows(client) if r.id not in before_ids]
    assert [r.actor_id for r in new] == ["rae"] * len(new)
    assert [r.action for r in new].count(INTENT) == 1
    assert new[0].action == INTENT and len(new) == 2, [r.action for r in new]
    assert {r.outcome for r in new} == {"allowed"}
    assert len(trace(client, planner, SID)["outcomes"]) == 1
    assert health(client, auditor)["outbox"]["pending"] == 0


@pytest.mark.parametrize("key", KEYS)
def test_another_tenant_gets_404_and_no_audit_event(
    kit: AuthKit,
    planner: dict[str, str],
    auditor: dict[str, str],
    decided: tuple[TestClient, dict[str, Any]],
    key: str | None,
) -> None:
    client, body = decided
    rival = kit.headers(sub="riv", roles=("engineer",), tenant="rival-tenant")
    before = snapshot(client, planner, auditor)
    assert post(client, rival, body, key).status_code == 404
    assert snapshot(client, planner, auditor) == before
