"""Through HTTP on the application's own composition: restart durability, audit recovery,
duplicate requests and the health report. SYNTHETIC data."""

from __future__ import annotations

import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from qorvexa.api import persistence_support
from qorvexa.api.app import create_app
from qorvexa.db.audit import AuditUnavailableError, record_delivered_event
from qorvexa.db.models import AuditDelivery, AuditEvent
from qorvexa.persistence import backup, outbox
from tests.auth_helpers import AuthKit
from tests.test_planning_workflow_e2e import API, SCENARIO, TEXT, ok, ready_session, trace


@pytest.fixture
def kit(tmp_path: Path) -> AuthKit:
    return AuthKit(tmp_path)


@contextmanager
def server(kit: AuthKit, **overrides: Any) -> Iterator[TestClient]:
    """One application process lifetime: startup, requests, shutdown."""
    with TestClient(create_app(kit.settings(**overrides))) as client:
        yield client


@pytest.fixture
def planner(kit: AuthKit) -> dict[str, str]:
    return kit.headers(sub="pat", roles=("engineer",))


@pytest.fixture
def boss(kit: AuthKit) -> dict[str, str]:
    return kit.headers(sub="ari", roles=("approver",))


@pytest.fixture
def auditor(kit: AuthKit) -> dict[str, str]:
    return kit.headers(sub="aud", roles=("auditor",))


def solve(client: TestClient, headers: dict[str, str], sid: str, **extra: str) -> Any:
    return client.post(
        f"{API}/sessions/{sid}/decide",
        headers={**headers, **extra},
        json={"scenarios": [SCENARIO]},
    )


def review_body(brief: Any) -> dict[str, Any]:
    return {
        "brief_sha256": brief["brief_sha256"],
        "verdict": "REJECTED",
        "reason": "SYNTHETIC review for a persistence test",
    }


def audit_rows(client: TestClient) -> list[AuditEvent]:
    with client.app.state.db.session() as session:  # type: ignore[attr-defined]
        return list(session.execute(select(AuditEvent).order_by(AuditEvent.id)).scalars())


def health(client: TestClient, headers: dict[str, str]) -> Any:
    return ok(client.get(f"{API}/persistence/health", headers=headers))


def test_everything_survives_a_restart(
    kit: AuthKit, planner: dict[str, str], boss: dict[str, str]
) -> None:
    note = "Machine M1 has 100 hours."
    with server(kit) as client:
        ready_session(client, planner, "R-1")
        brief = ok(solve(client, planner, "R-1"))
        record = ok(
            client.post(f"{API}/sessions/R-1/decide-on", headers=boss, json=review_body(brief))
        )
        ok(
            client.post(
                f"{API}/sessions/R-1/outcomes",
                headers=planner,
                json={
                    "decision_record_sha256": record["record_sha256"],
                    "summary": "SYNTHETIC",
                    "data_classification": "synthetic",
                },
            ),
            201,
        )
        ok(
            client.post(
                f"{API}/sessions", headers=planner, json={"session_id": "R-2", "title": "text"}
            ),
            201,
        )
        ok(
            client.post(
                f"{API}/sessions/R-2/ingest",
                headers=planner,
                json={"text": note, "factory_id": "metropt3-apu-1"},
            )
        )
        before = {
            "trace": trace(client, planner, "R-1"),
            "understanding": ok(client.get(f"{API}/sessions/R-2/understanding", headers=planner)),
            "clarifications": ok(
                client.get(
                    f"{API}/sessions/R-2/clarifications",
                    headers=planner,
                    params={"factory_id": "metropt3-apu-1"},
                )
            ),
        }

    with server(kit) as client:  # a new application: nothing carried over in memory
        assert ok(client.get(f"{API}/sessions/R-1/brief", headers=boss)) == brief
        history = ok(client.get(f"{API}/sessions/R-1/history", headers=boss))
        assert [r["record_sha256"] for r in history["records"]] == [record["record_sha256"]]
        assert trace(client, planner, "R-1")["stages"] == before["trace"]["stages"]
        assert (
            ok(client.get(f"{API}/sessions/R-2/understanding", headers=planner))
            == before["understanding"]
        )
        assert (
            ok(
                client.get(
                    f"{API}/sessions/R-2/clarifications",
                    headers=planner,
                    params={"factory_id": "metropt3-apu-1"},
                )
            )
            == before["clarifications"]
        )
        # a further turn continues the stored dialogue
        followed = ok(
            client.post(
                f"{API}/sessions/R-2/ingest",
                headers=planner,
                json={"text": "Labor has 80 hours.", "factory_id": "metropt3-apu-1", "turn": 1},
            )
        )
        assert len(followed["understanding"]["source_ids"]) == 2


def test_audit_outage_after_the_change_is_recovered_exactly_once_after_restart(
    kit: AuthKit,
    planner: dict[str, str],
    auditor: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def offline(*args: object, **kwargs: object) -> bool:
        raise AuditUnavailableError("audit storage offline")

    with server(kit) as client:
        ready_session(client, planner, "O-1")
        monkeypatch.setattr(persistence_support, "record_delivered_event", offline)
        brief = ok(solve(client, planner, "O-1"))  # applied: the answer must say so
        report = health(client, auditor)
        assert report["status"] == "degraded"
        assert "outbox_delivery_failing" in report["problems"]
        assert report["outbox"]["pending"] >= 1
        assert "planning.brief_created" not in [e.action for e in audit_rows(client)]
    monkeypatch.undo()

    with server(kit) as client:  # startup recovery delivers what was left
        actions = [e.action for e in audit_rows(client)]
        assert actions.count("planning.brief_created") == 1
        report = health(client, auditor)
        assert report["outbox"]["pending"] == 0 and report["audit_chain"]["valid"] is True
        assert ok(client.get(f"{API}/sessions/O-1/brief", headers=planner)) == brief
    with server(kit) as client:  # recovering again records nothing twice
        assert [e.action for e in audit_rows(client)].count("planning.brief_created") == 1


def test_a_crash_between_delivery_and_marking_never_records_twice(
    kit: AuthKit, planner: dict[str, str]
) -> None:
    with server(kit) as client:
        ready_session(client, planner, "D-1")
        database = client.app.state.db  # type: ignore[attr-defined]
        event = outbox.OutboxEvent(
            "e" * 32,
            {
                "tenant_id": "acme",
                "actor_id": "pat",
                "roles": ["PLANNER"],
                "action": "planning.test_event",
                "object_id": "D-1",
                "request_id": "r1",
                "occurred_at": "2026-01-01T00:00:00+00:00",
                "details": {},
            },
        )
        for expected in (True, False, False):
            recorded = database.run_with_retry(
                lambda s: record_delivered_event(s, event.event_id, event.payload)
            )
            assert recorded is expected
        assert [e.action for e in audit_rows(client)].count("planning.test_event") == 1
        with database.session() as session:
            assert session.get(AuditDelivery, event.event_id) is not None


@pytest.mark.parametrize("concurrent", [False, True], ids=["retry", "concurrent"])
def test_a_repeated_solve_request_is_applied_once(
    kit: AuthKit, planner: dict[str, str], concurrent: bool
) -> None:
    with server(kit) as client:
        ready_session(client, planner, "I-1")
        key = {"Idempotency-Key": "solve-attempt-0001"}
        if concurrent:
            with ThreadPoolExecutor(2) as pool:
                responses = list(pool.map(lambda _: solve(client, planner, "I-1", **key), range(2)))
        else:
            responses = [solve(client, planner, "I-1", **key) for _ in range(2)]
        bodies = [ok(r) for r in responses]
        assert bodies[0] == bodies[1]
        if not concurrent:
            assert responses[1].headers["Idempotency-Replayed"] == "true"
        actions = [e.action for e in audit_rows(client)]
        assert actions.count("planning.brief_created") == 1


def test_repeated_create_review_and_outcome_replay_the_original_answer(
    kit: AuthKit, planner: dict[str, str], boss: dict[str, str]
) -> None:
    with server(kit) as client:
        create = {"session_id": "I-2", "title": "t"}
        headers = {**planner, "Idempotency-Key": "create-attempt-0001"}
        for _ in range(2):
            ok(client.post(f"{API}/sessions", headers=headers, json=create), 201)
        assert client.post(f"{API}/sessions", headers=planner, json=create).status_code == 409

        ready_session(client, planner, "I-3")
        brief = ok(solve(client, planner, "I-3"))
        key = {**boss, "Idempotency-Key": "review-attempt-0001"}
        url = f"{API}/sessions/I-3/decide-on"
        first = ok(client.post(url, headers=key, json=review_body(brief)))
        assert ok(client.post(url, headers=key, json=review_body(brief))) == first
        changed = {**review_body(brief), "reason": "a DIFFERENT request with the same key"}
        reused = client.post(url, headers=key, json=changed)
        assert reused.status_code == 409 and "IDEMPOTENCY_KEY_REUSED" in reused.text
        history = ok(client.get(f"{API}/sessions/I-3/history", headers=boss))
        assert len(history["records"]) == 1

        outcome = {
            "decision_record_sha256": first["record_sha256"],
            "summary": "SYNTHETIC",
            "data_classification": "synthetic",
        }
        key = {**planner, "Idempotency-Key": "outcome-attempt-001"}
        url = f"{API}/sessions/I-3/outcomes"
        one = ok(client.post(url, headers=key, json=outcome), 201)
        assert ok(client.post(url, headers=key, json=outcome), 201) == one
        reported = by_status(trace(client, planner, "I-3"), "OUTCOME")
        assert reported["evidence"]["reported"] == 1


def by_status(body: Any, stage: str) -> Any:
    return next(s for s in body["stages"] if s["stage"] == stage)


def test_a_locked_database_answers_503_and_applies_nothing(
    kit: AuthKit, planner: dict[str, str]
) -> None:
    from qorvexa.persistence.sqlite import connect

    with server(kit, sqlite_busy_timeout_ms=200) as client:
        ok(
            client.post(
                f"{API}/sessions", headers=planner, json={"session_id": "L-1", "title": "t"}
            ),
            201,
        )
        files = sorted((kit.root / "data").glob("industrial_governance.tenant-*.db"))
        holder = connect(files[0])
        holder.execute("BEGIN IMMEDIATE")
        try:
            busy = client.post(
                f"{API}/sessions/L-1/assert",
                headers=planner,
                json={"key": "problem:title", "value": "x"},
            )
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        assert busy.status_code == 503 and "nothing was written" in busy.text, busy.text
        state = ok(client.get(f"{API}/sessions/L-1/state", headers=planner))
        assert state["facts"] == []


def test_health_is_for_auditors_and_shows_only_the_callers_tenant(
    kit: AuthKit, planner: dict[str, str], auditor: dict[str, str]
) -> None:
    with server(kit) as client:
        ready_session(client, planner, "H-1")
        assert client.get(f"{API}/persistence/health", headers=planner).status_code == 403
        assert client.get(f"{API}/persistence/health").status_code == 401
        mine = health(client, auditor)
        assert mine["outbox"]["delivered"] > 0 and mine["problems"] == ["no_backup_recorded"]
        assert mine["governance"]["schema"] == {"governance": 4}
        other = health(client, kit.headers(sub="spy", tenant="rival", roles=("auditor",)))
        assert other["outbox"] == {
            "pending": 0,
            "failing": 0,
            "oldest_pending_at": None,
            "delivered": 0,
        }
        text = json.dumps(mine)
        assert "H-1" not in text and TEXT.splitlines()[-1] not in text
        backup.create(kit.root / "data", kit.root / "backup-1")
        assert health(client, auditor)["status"] == "ok"
