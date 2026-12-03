"""Cross-tenant attacks on the industrial API, through real HTTP and real verified tokens.

Tenant ``acme`` creates data. Tenant ``rival`` holds a valid token with the same roles, asset grants
and (deliberately) the same session ids and factory ids, and must see and change none of it.
Nothing is injected into ``app.state``: this is the application's own composition.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qorvexa.api.app import create_app
from tests.auth_helpers import AuthKit
from tests.test_formulation import FACTS

API = "/api/v1/industrial"
FACTORY = "metropt3-apu-1"  # the same factory id is granted to both tenants on purpose
TEXT = "\n".join(f"{k} is {v}" for k, v in FACTS.items())
CLAIMS = [{"key": k, "value": v, "quote": f"{k} is {v}"} for k, v in FACTS.items()]
ROLES = ("engineer", "approver")


@pytest.fixture
def kit(tmp_path: Path) -> AuthKit:
    return AuthKit(tmp_path)


@pytest.fixture
def client(kit: AuthKit) -> Iterator[TestClient]:
    with TestClient(create_app(kit.settings())) as running:
        yield running


@pytest.fixture
def acme(kit: AuthKit) -> dict[str, str]:
    return kit.headers(sub="ana", tenant="acme", roles=ROLES)


@pytest.fixture
def rival(kit: AuthKit) -> dict[str, str]:
    return kit.headers(sub="rex", tenant="rival", roles=ROLES)


def make_session(client: TestClient, headers: dict[str, str], sid: str, title: str) -> None:
    body = {"session_id": sid, "title": title}
    assert client.post(f"{API}/sessions", headers=headers, json=body).status_code == 201


def seeded(client: TestClient, acme: dict[str, str]) -> str:
    make_session(client, acme, "SHARED-ID", "acme secret plan")
    ingest = client.post(
        f"{API}/sessions/SHARED-ID/ingest", headers=acme, json={"text": TEXT, "claims": CLAIMS}
    )
    assert ingest.status_code == 200, ingest.text
    return "SHARED-ID"


def test_listing_shows_only_the_callers_sessions(
    client: TestClient, acme: dict[str, str], rival: dict[str, str]
) -> None:
    seeded(client, acme)
    assert client.get(f"{API}/sessions", headers=rival).json() == []
    assert [s["id"] for s in client.get(f"{API}/sessions", headers=acme).json()] == ["SHARED-ID"]


ATTACKS: list[tuple[str, str, Any]] = [
    ("get", "state", None),
    ("get", "history", None),
    ("post", "ingest", {"text": TEXT, "claims": CLAIMS}),
    ("post", "confirm", {"keys": [next(iter(FACTS))]}),
    ("post", "assert", {"key": next(iter(FACTS)), "value": "999"}),
    ("post", "assume", {"rationale": "attack"}),
    ("post", "retract", {"seq": 1}),
    ("post", "resolve", {"winner_seq": 1}),
    ("post", "convert-units", {"slot": "x", "to_unit": "h", "rationale": "attack"}),
    ("post", "build", None),
    ("post", "decide", {"scenarios": []}),
    (
        "post",
        "decide-on",
        {"brief_sha256": "0" * 64, "verdict": "REJECTED", "reason": "attack"},
    ),
]


@pytest.mark.parametrize(("method", "action", "body"), ATTACKS, ids=[a[1] for a in ATTACKS])
def test_another_tenant_cannot_read_or_write_a_session_by_id(
    client: TestClient,
    acme: dict[str, str],
    rival: dict[str, str],
    method: str,
    action: str,
    body: Any,
) -> None:
    sid = seeded(client, acme)
    before = client.get(f"{API}/sessions/{sid}/state", headers=acme).json()
    url = f"{API}/sessions/{sid}/{action}"
    kwargs: dict[str, Any] = {"headers": rival}
    if body is not None:
        kwargs["json"] = body
    response = getattr(client, method)(url, **kwargs)
    assert response.status_code == 404, (action, response.status_code, response.text[:200])
    assert "UNKNOWN_SESSION" in response.text
    assert client.get(f"{API}/sessions/{sid}/state", headers=acme).json() == before


def test_the_same_session_id_is_independent_per_tenant_and_not_an_existence_oracle(
    client: TestClient, acme: dict[str, str], rival: dict[str, str]
) -> None:
    sid = seeded(client, acme)
    make_session(client, rival, sid, "rival plan")  # 201, never 409
    theirs = client.get(f"{API}/sessions/{sid}/state", headers=rival).json()
    ours = client.get(f"{API}/sessions/{sid}/state", headers=acme).json()
    assert theirs != ours
    titles = [s["title"] for s in client.get(f"{API}/sessions", headers=rival).json()]
    assert titles == ["rival plan"]


def test_understanding_and_ontology_link_caches_do_not_cross_tenants(
    client: TestClient, acme: dict[str, str], rival: dict[str, str]
) -> None:
    make_session(client, acme, "UND-1", "acme intake")
    posted = client.post(
        f"{API}/sessions/UND-1/ingest",
        headers=acme,
        json={"text": "Machine M1 has 100 hours.", "factory_id": FACTORY},
    )
    assert posted.status_code == 200, posted.text
    for view in ("understanding", "ontology-links"):
        assert client.get(f"{API}/sessions/UND-1/{view}", headers=rival).status_code == 404
    clar = client.get(
        f"{API}/sessions/UND-1/clarifications", headers=rival, params={"factory_id": FACTORY}
    )
    assert clar.status_code == 404, clar.text[:200]


def test_clarifications_refuse_a_factory_other_than_the_reports_own(
    client: TestClient, kit: AuthKit
) -> None:
    both = kit.headers(sub="ana", tenant="acme", roles=ROLES)
    make_session(client, both, "UND-2", "intake")
    posted = client.post(
        f"{API}/sessions/UND-2/ingest",
        headers=both,
        json={"text": "Machine M1 has 100 hours.", "factory_id": FACTORY},
    )
    assert posted.status_code == 200, posted.text
    other = client.get(  # "acme" is also a factory this principal holds
        f"{API}/sessions/UND-2/clarifications", headers=both, params={"factory_id": "acme"}
    )
    assert other.status_code == 404, other.text[:200]


def test_terminology_is_partitioned_even_for_a_shared_factory_id(
    client: TestClient, acme: dict[str, str], rival: dict[str, str]
) -> None:
    proposed = client.post(
        f"{API}/terminology/{FACTORY}/propose",
        headers=acme,
        json={"expression": "the big press", "concept": "MACHINE", "meaning": "acme secret"},
    )
    assert proposed.status_code in (200, 201), proposed.text
    assert client.get(f"{API}/terminology/{FACTORY}", headers=rival).json() == []
    term_id = proposed.json()["term_id"]
    history = client.get(f"{API}/terminology/{FACTORY}/{term_id}", headers=rival)
    assert history.status_code == 404 or history.json() == []
    assert len(client.get(f"{API}/terminology/{FACTORY}", headers=acme).json()) == 1


def test_a_token_without_a_recognised_role_gets_no_industrial_access(
    client: TestClient, kit: AuthKit
) -> None:
    nobody = kit.headers(sub="no_role", tenant="acme", roles=("intern",))
    assert client.get(f"{API}/sessions", headers=nobody).status_code == 403
    assert client.get(f"{API}/sessions/any/history", headers=nobody).status_code == 403


def test_within_one_tenant_a_missing_factory_grant_is_still_denied(
    client: TestClient, kit: AuthKit, acme: dict[str, str]
) -> None:
    make_session(client, acme, "UND-3", "intake")
    posted = client.post(
        f"{API}/sessions/UND-3/ingest",
        headers=acme,
        json={"text": "Machine M1 has 100 hours.", "factory_id": FACTORY},
    )
    assert posted.status_code == 200, posted.text
    ungranted = kit.headers(sub="eve", tenant="acme", roles=ROLES, assets=())
    for view in ("understanding", "ontology-links"):
        assert client.get(f"{API}/sessions/UND-3/{view}", headers=ungranted).status_code == 403
