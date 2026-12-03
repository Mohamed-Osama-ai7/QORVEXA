"""NR-P1-2: the application as composed for real use, driven over real HTTP.

A uvicorn server runs ``create_app(settings)`` with its real startup routine, STRICT admission and
separation of duties (the default setting). Nothing on the application is replaced. Identities are
signed test tokens verified against a static key set. All data is SYNTHETIC.

Production refuses every approval until the integrated verification has passed independent audit
(``test_production_refuses_every_approval``), so the approval journeys run in the ``test``
environment, where only separation of duties stands between a planner and an approval.

The single fault injection (the uncertain case) makes the witness *search* find nothing; no
admission, approval or verification rule is changed. (``test_industrial_api_e2e.py`` remains the
compatibility test of the LEGACY_UNVERIFIED policy and is not evidence about this composition.)
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx2
import pytest
import uvicorn

from qorvexa.api.app import create_app
from qorvexa.verification import recheck as recheck_module
from qorvexa.verification.witness import WitnessSearch
from tests.auth_helpers import AuthKit
from tests.test_formulation import FACTS
from tests.test_unit_aware_formulation import strict

THIRDS = strict(a="3", b="7")
SCENARIO = {
    "scenario_id": "MACH120",
    "description": "SYNTHETIC",
    "changes": [{"kind": "capacity", "resource_id": "MACHINE", "capacity": "120"}],
}


class Api:
    def __init__(self, client: httpx2.Client, kit: AuthKit, app: Any = None) -> None:
        self.http, self.kit, self.app = client, kit, app
        self.planner = self.token("synthetic_planner", "engineer")
        self.approver = self.token("synthetic_approver", "approver")

    def token(self, sub: str, *roles: str) -> dict[str, str]:
        return self.kit.headers(sub=sub, roles=roles)

    def call(
        self, method: str, path: str, who: dict[str, str] | None, expect: int, body: Any = None
    ) -> Any:
        response = self.http.request(
            method, "/api/v1/industrial" + path, headers=who or {}, json=body
        )
        assert response.status_code == expect, (path, response.status_code, response.text[:500])
        return response.json()

    def ready(self, sid: str, facts: dict[str, str]) -> None:
        claims = [{"key": k, "value": v, "quote": f"{k} is {v}"} for k, v in facts.items()]
        text = "SYNTHETIC DATA\n" + "\n".join(f"{k} is {v}" for k, v in facts.items())
        self.call("POST", "/sessions", self.planner, 201, {"session_id": sid, "title": "[SYN]"})
        self.call(
            "POST", f"/sessions/{sid}/ingest", self.planner, 200, {"text": text, "claims": claims}
        )
        self.call("POST", f"/sessions/{sid}/confirm", self.planner, 200, {"keys": list(facts)})

    def decide(self, sid: str, expect: int = 200) -> Any:
        body = {"scenarios": [SCENARIO]}
        return self.call("POST", f"/sessions/{sid}/decide", self.planner, expect, body)

    def review(
        self, sid: str, brief: Any, who: dict[str, str] | None, expect: int, **changes: Any
    ) -> Any:
        rec = brief["recommendation"]
        body = {
            "brief_sha256": brief["brief_sha256"],
            "verdict": "APPROVED",
            "scenario_id": rec["recommended_scenario_id"],
            "acknowledged": rec["unresolved_assumptions"],
            "reason": "SYNTHETIC review over HTTP",
            **changes,
        }
        return self.call("POST", f"/sessions/{sid}/decide-on", who, expect, body)

    def approvals(self, sid: str) -> list[Any]:
        history = self.call("GET", f"/sessions/{sid}/history", self.approver, 200)
        return [r for r in history["records"] if r["verdict"] == "APPROVED"]


@contextmanager
def serving(root: Path, **settings: Any) -> Iterator[Api]:
    root.mkdir(parents=True, exist_ok=True)
    kit = AuthKit(root)
    app = create_app(kit.settings(**settings))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 60
        while not server.started:
            assert thread.is_alive() and time.monotonic() < deadline, "server did not start"
            time.sleep(0.02)
        port = server.servers[0].sockets[0].getsockname()[1]
        with httpx2.Client(base_url=f"http://127.0.0.1:{port}", timeout=120) as client:
            yield Api(client, kit, app)
    finally:
        server.should_exit = True
        thread.join(timeout=30)


@pytest.fixture
def api(tmp_path: Path) -> Iterator[Api]:
    with serving(tmp_path / "app") as running:
        yield running


def test_the_composition_under_test_is_the_real_one(api: Api) -> None:
    health = api.call("GET", "/health", api.planner, 200)
    assert health["admission_policy"] == "STRICT"


def test_production_refuses_every_approval(tmp_path: Path) -> None:
    """The fixed floor of production: no approval, whoever asks and however correct the brief."""
    with serving(tmp_path / "prod", environment="production") as prod:
        prod.ready("P1", strict())
        brief = prod.decide("P1")
        assert brief["recommendation"]["recommended_scenario_id"] == "MACH120"
        for who in (prod.approver, prod.token("both", "engineer", "approver")):
            refusal = prod.review("P1", brief, who, 400)
            assert "PRODUCTION_APPROVAL_BLOCKED" in refusal["detail"], refusal
        assert prod.approvals("P1") == []


def test_a_valid_recommendation_is_approved_by_a_separate_approver(api: Api) -> None:
    api.ready("S1", strict())
    brief = api.decide("S1")
    assert brief["baseline_status"] == "VERIFIED_NUMERICAL_SOLUTION"
    assert brief["recommendation"]["recommended_scenario_id"] == "MACH120"
    for entry in brief["evidence"]:
        assert "INDEPENDENT_GATE:status=EXACT" in entry["verification_levels"]
        assert "BUSINESS_ACCEPTANCE:status=NO_NUMERICAL_DEVIATION" in entry["verification_levels"]
    record = api.review("S1", brief, api.approver, 200)
    assert record["approver_id"] == "synthetic_approver" and record["self_approved"] is False
    assert len(api.approvals("S1")) == 1


def test_who_may_not_approve(api: Api) -> None:
    api.ready("S2", strict())
    brief = api.decide("S2")
    api.review("S2", brief, None, 401)
    api.review("S2", brief, api.planner, 403)
    api.review("S2", brief, api.token("vic", "viewer"), 403)
    api.review("S2", brief, api.token("aud", "auditor"), 403)
    # one person holding both roles, approving the brief they created
    both = api.token("synthetic_planner", "engineer", "approver")
    refusal = api.review("S2", brief, both, 400)
    assert "SELF_APPROVAL" in refusal["detail"], refusal
    assert api.approvals("S2") == []
    api.review("S2", brief, api.approver, 200)


def test_facts_without_units_cannot_be_solved(api: Api) -> None:
    api.ready("S3", dict(FACTS))
    refusal = api.decide("S3", 422)
    assert "UNIT_EVIDENCE_MISSING" in refusal["detail"]
    assert api.approvals("S3") == []


def test_a_brief_is_stale_once_the_facts_change(api: Api) -> None:
    api.ready("S4", strict())
    brief = api.decide("S4")
    api.call(
        "POST",
        "/sessions/S4/assert",
        api.planner,
        200,
        {"key": "resource:MACHINE:capacity", "value": "90"},
    )
    refusal = api.review("S4", brief, api.approver, 400)
    assert "STALE_FORMULATION" in refusal["detail"] or "REVERIFICATION_FAILED" in refusal["detail"]
    assert api.approvals("S4") == []


def test_a_stored_brief_from_older_rules_cannot_be_approved(api: Api, tmp_path: Path) -> None:
    from tests.test_numerical_governance import OLD_RULES, RULES, plant, reseal

    api.ready("GOV-1", strict())
    brief = api.decide("GOV-1")
    from qorvexa.industrial.decision_intelligence import DecisionBrief

    current = DecisionBrief.model_validate(brief)
    legacy = reseal(
        current, lambda v: [x.replace(RULES, f"INDEPENDENT_GATE:rules={OLD_RULES}") for x in v]
    )
    database = tmp_path / "app" / "data" / "industrial_governance.db"
    plant(database, legacy, current, evidence=True)  # as data saved by an earlier version
    refusal = api.review("GOV-1", legacy.model_dump(mode="json"), api.approver, 400)
    assert "STALE_VERIFICATION_RULES" in refusal["detail"], refusal
    assert api.approvals("GOV-1") == []


def test_a_numerically_uncertain_result_is_not_recommended_or_approvable(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        recheck_module, "find_witness", lambda *a: WitnessSearch(None, "injected: none found")
    )
    api.ready("S5", THIRDS)
    brief = api.decide("S5")
    assert brief["recommendation"]["status"] == "NO_VERIFIED_RECOMMENDATION"
    assert "NUMERICALLY_UNCERTAIN" in brief["baseline_status"]
    refusal = api.review("S5", brief, api.approver, 400, scenario_id="BASE")
    assert "NOT_APPROVABLE" in refusal["detail"]
    assert api.approvals("S5") == []


def test_unknown_business_acceptability_must_be_acknowledged(api: Api) -> None:
    api.ready("S6", THIRDS)
    brief = api.decide("S6")
    assert "BUSINESS_ACCEPTABILITY_UNKNOWN" in brief["recommendation"]["unresolved_assumptions"]
    refusal = api.review("S6", brief, api.approver, 400, acknowledged=[])
    assert "ASSUMPTIONS_NOT_ACKNOWLEDGED" in refusal["detail"]
    api.review("S6", brief, api.approver, 200)


def policy_dir(path: Path, limits: list[dict[str, str]]) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "acme.json").write_text(
        json.dumps(
            {
                "policy_id": "synthetic-http",
                "version": "1",
                "approved_by": "SYNTHETIC process owner",
                "tenant_id": "acme",
                "require_known_limits": True,
                "limits": limits,
            }
        ),
        "utf-8",
    )
    return path


@pytest.mark.parametrize("stated", [False, True])
def test_a_configured_policy_that_requires_limits(tmp_path: Path, stated: bool) -> None:
    limits = [
        {"quantity": q, "id": i, "unit": u, "max_deviation": "0.001", "source": "SYNTHETIC"}
        for q, i, u in (
            ("product_quantity", "A", "piece"),
            ("product_quantity", "B", "piece"),
            ("resource_usage", "MACHINE", "h"),
            ("resource_usage", "LABOR", "h"),
        )
    ]
    path = policy_dir(tmp_path / "policies", limits if stated else [])
    with serving(tmp_path / "app", business_tolerance_policy_dir=path) as api:
        api.ready("S7", THIRDS)
        brief = api.decide("S7")
        status = brief["recommendation"]["status"]
        if not stated:
            assert status == "NO_VERIFIED_RECOMMENDATION", status
            api.review("S7", brief, api.approver, 400, scenario_id="BASE")
            assert api.approvals("S7") == []
        else:
            assert (
                "BUSINESS_ACCEPTABILITY_UNKNOWN"
                not in (brief["recommendation"]["unresolved_assumptions"])
            )
            api.review("S7", brief, api.approver, 200)
