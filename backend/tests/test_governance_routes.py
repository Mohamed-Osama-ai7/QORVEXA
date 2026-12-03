"""ADV-P0-01: every industrial route is authenticated, authorized, rate limited and audited, and a
sensitive change is never made while its audit is unavailable. SYNTHETIC data, real HTTP."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select

from qorvexa.api.industrial import router
from qorvexa.db.audit import AuditUnavailableError
from qorvexa.db.models import AuditEvent
from tests.auth_helpers import ASSET
from tests.test_strict_api_e2e import Api, serving
from tests.test_unit_aware_formulation import strict

FACTORY = ASSET
PREFIX = "/api/v1/industrial"
# routes that need only an authenticated caller; everything else needs a role a viewer lacks
VIEWER_MAY = {
    ("GET", "/health"),
    ("GET", "/assurance"),
    ("GET", "/persistence/health"),
}


def inventory() -> list[tuple[str, str]]:
    found = []
    for route in router.routes:
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):  # type: ignore[attr-defined]
            found.append((method, route.path.removeprefix(PREFIX)))  # type: ignore[attr-defined]
    return sorted(found)


def concrete(path: str) -> str:
    return (
        path.replace("{session_id}", "NOSUCH")
        .replace("{factory_id}", FACTORY)
        .replace("{term_id}", "T-0001")
    )


def denied_audits(api: Api, tenant: str) -> list[AuditEvent]:
    with api.app.state.db.session() as session:
        return list(
            session.execute(
                select(AuditEvent)
                .where(AuditEvent.tenant_id == tenant, AuditEvent.action == "authz.denied")
                .order_by(AuditEvent.seq)
            ).scalars()
        )


def raw(api: Api, method: str, path: str, who: dict[str, str] | None) -> int:
    return api.http.request(method, PREFIX + path, headers=who or {}, json={}).status_code


@pytest.fixture(scope="module")
def roomy(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    busy = {
        "rate_limit_read_per_min": 100_000,
        "rate_limit_write_per_min": 100_000,
        "rate_limit_auth_failures_per_min": 100_000,
    }
    with serving(tmp_path_factory.mktemp("routes") / "app", **busy) as api:
        yield api


def test_the_inventory_is_what_this_test_believes() -> None:
    assert len(inventory()) >= 34  # a new route must be added to the gate AND be seen here


def test_every_industrial_route_requires_authentication(roomy: Api) -> None:
    for method, path in inventory():
        assert raw(roomy, method, concrete(path), None) == 401, (method, path)


def test_every_role_gated_route_refuses_a_caller_without_the_role_and_audits_it(
    roomy: Api,
) -> None:
    viewer = roomy.token("vera", "viewer")
    checked = 0
    for method, path in inventory():
        if (method, path) in VIEWER_MAY or (method == "GET" and "planning-candidates" not in path):
            continue
        before = len(denied_audits(roomy, "acme"))
        assert raw(roomy, method, concrete(path), viewer) == 403, (method, path)
        assert len(denied_audits(roomy, "acme")) == before + 1, (method, path)
        checked += 1
    assert checked >= 19


def test_a_denial_still_refuses_when_the_audit_cannot_be_written(
    roomy: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise AuditUnavailableError("offline")

    monkeypatch.setattr("qorvexa.auth.deps.append_audit", broken)
    assert raw(roomy, "POST", "/sessions", roomy.token("vera", "viewer")) == 403


def test_the_rate_limit_is_per_tenant_and_per_person_and_per_kind(tmp_path: Path) -> None:
    with serving(
        tmp_path / "app", rate_limit_write_per_min=3, rate_limit_read_per_min=100_000
    ) as api:
        pat = api.token("pat", "engineer")
        codes = [
            api.http.post(
                PREFIX + "/sessions", headers=pat, json={"session_id": f"R{i}", "title": "[SYN]"}
            ).status_code
            for i in range(5)
        ]
        assert codes[:3] == [201, 201, 201] and codes[3:] == [429, 429], codes
        limited = api.http.post(PREFIX + "/sessions", headers=pat, json={})
        assert limited.status_code == 429 and "Retry-After" in limited.headers
        # the same person id in another tenant, and another person in the same tenant: untouched
        rival = api.kit.headers(sub="pat", tenant="rival", roles=("engineer",))
        other = api.token("pam", "engineer")
        for who in (rival, other):
            body = {"session_id": "OWN", "title": "[SYN]"}
            assert api.http.post(PREFIX + "/sessions", headers=who, json=body).status_code == 201
        # reads have a bucket of their own
        assert api.http.get(PREFIX + "/sessions", headers=pat).status_code == 200


def test_a_read_limit_covers_the_read_routes(tmp_path: Path) -> None:
    with serving(tmp_path / "app", rate_limit_read_per_min=2) as api:
        viewer = api.token("vera", "viewer")
        codes = [api.http.get(PREFIX + "/sessions", headers=viewer).status_code for _ in range(4)]
        assert codes == [200, 200, 429, 429], codes


def test_a_terminology_change_is_not_made_while_the_audit_is_unavailable(
    roomy: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    reviewer = roomy.token("rita", "terminology_reviewer")
    before = roomy.call("GET", f"/terminology/{FACTORY}", reviewer, 200)

    def broken(*args: object, **kwargs: object) -> None:
        raise AuditUnavailableError("offline")

    monkeypatch.setattr("qorvexa.api.industrial.append_audit", broken)
    body = {"expression": "the SYNTHETIC press", "concept": "MACHINE", "meaning": "synthetic"}
    refused = roomy.http.post(
        PREFIX + f"/terminology/{FACTORY}/propose", headers=reviewer, json=body
    )
    assert refused.status_code == 503, refused.text[:200]
    monkeypatch.undo()
    assert roomy.call("GET", f"/terminology/{FACTORY}", reviewer, 200) == before


def test_an_approval_is_not_recorded_while_the_audit_is_unavailable(
    roomy: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    roomy.ready("AUD-1", strict())
    brief = roomy.decide("AUD-1")

    def broken(*args: object, **kwargs: object) -> None:
        raise AuditUnavailableError("offline")

    monkeypatch.setattr("qorvexa.api.industrial.append_audit", broken)
    assert roomy.review("AUD-1", brief, roomy.approver, 503) is not None
    monkeypatch.undo()
    assert roomy.approvals("AUD-1") == []
    roomy.review("AUD-1", brief, roomy.approver, 200)  # and it still works once the log is back
    assert len(roomy.approvals("AUD-1")) == 1


def test_a_self_approval_is_refused_and_audited_as_denied(roomy: Api) -> None:
    both = roomy.token("solo", "engineer", "approver")
    planner, roomy.planner = roomy.planner, both  # the same person plans and then reviews
    try:
        roomy.ready("SOD-1", strict())
        brief = roomy.decide("SOD-1")
    finally:
        roomy.planner = planner
    roomy.review("SOD-1", brief, both, 400)
    assert roomy.approvals("SOD-1") == []
    with roomy.app.state.db.session() as session:
        rows = list(
            session.execute(
                select(AuditEvent).where(AuditEvent.action == "planning.review_denied")
            ).scalars()
        )
    assert any(r.actor_id == "solo" and r.outcome == "denied" for r in rows)
