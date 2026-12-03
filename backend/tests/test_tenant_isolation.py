"""Cross-tenant isolation of the industrial API and its storage, attacked over real HTTP against
the production composition. SYNTHETIC data.

The attacker holds a validly signed token of another tenant with **every** role and a grant for
the same factory id the victim uses (two tenants may legitimately name a factory alike).
Every industrial route is attacked; a route that is not
listed here fails ``test_every_industrial_route_is_attacked``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from qorvexa.api import industrial as industrial_api
from qorvexa.api.app import create_app
from qorvexa.industrial.formulation import ActorKind
from qorvexa.industrial.governance.authz import Principal, Role
from qorvexa.industrial.governance.decisions import Verdict
from qorvexa.industrial.governance.session import GovernedSessions
from qorvexa.industrial.governance.store import SqliteStore
from qorvexa.industrial.tenancy import tenant_database
from tests.auth_helpers import ASSET, AuthKit
from tests.test_numerical_governance import by_tenant, limit, policy, sessions
from tests.test_strict_api_e2e import SCENARIO, Api, serving
from tests.test_unit_aware_formulation import strict

PREFIX = "/api/v1/industrial"
VICTIM = "acme"
FACTORY = ASSET  # both tenants hold a grant for this factory id
SID = "ACME-PLAN-1"
MARKER = "ZEBRAFISH"  # appears only in the victim's data
EVERY_ROLE = ("engineer", "approver", "admin", "auditor", "viewer", "terminology_reviewer")


class World:
    def __init__(self, api: Api) -> None:
        self.api = api
        api.ready(SID, strict())
        self.brief = api.decide(SID)
        # a second session with an understanding report, and a factory term, all secret
        api.call(
            "POST", "/sessions", api.planner, 201, {"session_id": "ACME-NOTE", "title": MARKER}
        )
        api.call(
            "POST",
            "/sessions/ACME-NOTE/ingest",
            api.planner,
            200,
            {"text": f"Machine {MARKER} has 100 hours.", "factory_id": FACTORY},
        )
        self.term = api.call(
            "POST",
            f"/terminology/{FACTORY}/propose",
            api.planner,
            201,
            {"expression": f"the {MARKER} press", "concept": "MACHINE", "meaning": "synthetic"},
        )
        self.rival = api.kit.headers(
            sub="mallory", roles=EVERY_ROLE, tenant="rival-tenant", assets=[FACTORY]
        )

    def view(self) -> Any:
        """Everything the victim can see about its own data."""
        api, who = self.api, self.api.token("owner", "engineer", "approver", "viewer")
        paths = (
            "/sessions",
            f"/sessions/{SID}/state",
            f"/sessions/{SID}/history",
            "/sessions/ACME-NOTE/state",
            "/sessions/ACME-NOTE/understanding",
            f"/terminology/{FACTORY}",
            f"/terminology/{FACTORY}/{self.term['term_id']}",
        )
        return [api.call("GET", p, who, 200) for p in paths]


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    import os

    from tests.settings_isolation import hermetic_settings

    with pytest.MonkeyPatch.context() as patch, hermetic_settings(patch):
        assert not any(k.startswith("QORVEXA_BUSINESS") for k in os.environ)
        busy = {"rate_limit_read_per_min": 100_000, "rate_limit_write_per_min": 100_000}
        with serving(tmp_path_factory.mktemp("tenancy") / "app", **busy) as api:
            yield World(api)


def attacks(brief_sha: str, term_id: str) -> list[tuple[str, str, str, Any]]:
    """(method, route template, concrete path, body) for every industrial route."""
    review = {
        "brief_sha256": brief_sha,
        "verdict": "APPROVED",
        "scenario_id": "MACH120",
        "acknowledged": [],
        "reason": "SYNTHETIC cross-tenant attack",
    }
    fact = {"key": "resource:MACHINE:capacity", "value": "1"}
    session = [
        ("GET", "state", None),
        ("GET", "history", None),
        ("GET", "brief", None),
        ("GET", "workflow", None),
        (
            "POST",
            "outcomes",
            {
                "decision_record_sha256": "0" * 64,
                "summary": "SYNTHETIC cross-tenant attack",
                "data_classification": "synthetic",
            },
        ),
        ("GET", "understanding", None),
        ("GET", "clarifications", None),
        ("GET", "ontology-links", None),
        ("POST", "ingest", {"text": "x", "claims": [{**fact, "quote": "x"}]}),
        ("POST", "confirm", {"keys": ["resource:MACHINE:capacity"]}),
        ("POST", "assert", fact),
        ("POST", "assume", {"rationale": "SYNTHETIC cross-tenant attack"}),
        ("POST", "retract", {"seq": 1}),
        ("POST", "resolve", {"winner_seq": 1}),
        (
            "POST",
            "convert-units",
            {"slot": "resource:MACHINE", "to_unit": "min", "rationale": "SYNTHETIC attack"},
        ),
        ("POST", "build", None),
        ("POST", "decide", {"scenarios": [SCENARIO]}),
        ("POST", "decide-on", review),
    ]
    out = []
    for method, name, body in session:
        suffix = f"?factory_id={FACTORY}" if name == "clarifications" else ""
        sid = "ACME-NOTE" if name in {"understanding", "clarifications", "ontology-links"} else SID
        out.append(
            (method, f"/sessions/{{session_id}}/{name}", f"/sessions/{sid}/{name}{suffix}", body)
        )
    out += [
        ("GET", "/ontology/{factory_id}/context", f"/ontology/{FACTORY}/context?roots=M1", None),
        (
            "GET",
            "/ontology/{factory_id}/planning-candidates",
            f"/ontology/{FACTORY}/planning-candidates",
            None,
        ),
        ("GET", "/ontology/{factory_id}/verify", f"/ontology/{FACTORY}/verify", None),
        ("GET", "/terminology/{factory_id}", f"/terminology/{FACTORY}", None),
        ("GET", "/terminology/{factory_id}/{term_id}", f"/terminology/{FACTORY}/{term_id}", None),
    ]
    for action, body in (
        ("confirm", {"note": "attack"}),
        ("reject", {"note": "attack"}),
        ("correct", {"note": "attack", "meaning": "poisoned"}),
        ("deprecate", {"note": "attack"}),
        ("rollback", {"note": "attack", "to_version": 1}),
    ):
        out.append(
            (
                "POST",
                f"/terminology/{{factory_id}}/{{term_id}}/{action}",
                f"/terminology/{FACTORY}/{term_id}/{action}",
                body,
            )
        )
    return out


# these create or list in the caller's own partition; they get their own tests below
OWN_PARTITION = {
    ("GET", "/health"),
    ("GET", "/assurance"),
    ("GET", "/persistence/health"),
    ("GET", "/sessions"),
    ("POST", "/sessions"),
    ("POST", "/terminology/{factory_id}/propose"),
}


def test_every_industrial_route_is_attacked(tmp_path: Path) -> None:
    app = create_app(AuthKit(tmp_path).settings())
    real = {
        (method, path.removeprefix(PREFIX))
        for path, operations in app.openapi()["paths"].items()
        if path.startswith(PREFIX)
        for method in (m.upper() for m in operations)
    }
    covered = {(m, t) for m, t, _, _ in attacks("0" * 64, "t")} | OWN_PARTITION
    assert real == covered, (sorted(real - covered), sorted(covered - real))


def _attack_names() -> list[str]:
    return [f"{m} {t}" for m, t, _, _ in attacks("0" * 64, "t")]


@pytest.mark.parametrize("index", range(len(_attack_names())), ids=_attack_names())
def test_another_tenant_neither_reads_nor_changes_anything(world: World, index: int) -> None:
    method, template, path, body = attacks(world.brief["brief_sha256"], world.term["term_id"])[
        index
    ]
    before = world.view()
    response = world.api.http.request(method, PREFIX + path, headers=world.rival, json=body)
    assert response.status_code < 500, response.text[:300]
    text = response.text
    assert MARKER not in text and world.brief["brief_sha256"] not in text, text[:300]
    if template.startswith("/sessions/"):
        assert response.status_code in {403, 404}, (response.status_code, text[:200])
    elif response.status_code == 200:  # the caller's own (empty) factory data, never the victim's
        assert response.json() in ([], {}) or world.term["term_id"] not in text, text[:300]
    assert world.view() == before


@pytest.mark.parametrize(
    "smuggled",
    [
        {"headers": {"X-Tenant-ID": VICTIM, "X-Tenant": VICTIM}},
        {"params": {"tenant_id": VICTIM, "tenant": VICTIM}},
    ],
    ids=["header", "query"],
)
def test_a_caller_cannot_choose_its_tenant(world: World, smuggled: dict[str, Any]) -> None:
    headers = {**world.rival, **smuggled.get("headers", {})}
    response = world.api.http.get(
        f"{PREFIX}/sessions/{SID}/state", headers=headers, params=smuggled.get("params")
    )
    assert response.status_code == 404, response.text[:200]


def test_a_tenant_field_in_a_body_is_not_accepted(world: World) -> None:
    body = {"session_id": "SMUGGLE", "title": "x", "tenant_id": VICTIM}
    response = world.api.http.post(f"{PREFIX}/sessions", headers=world.rival, json=body)
    assert response.status_code == 422


def test_listing_and_creating_stay_in_the_callers_own_partition(world: World) -> None:
    before = world.view()
    api, rival = world.api, world.rival
    assert MARKER not in json.dumps(api.call("GET", "/sessions", rival, 200))
    # the same identifier as the victim's session is a different, empty session here
    api.call("POST", "/sessions", rival, 201, {"session_id": SID, "title": "rival's own"})
    state = api.call("GET", f"/sessions/{SID}/state", rival, 200)
    assert state["facts"] == []
    assert api.call("GET", f"/sessions/{SID}/history", rival, 200)["records"] == []
    proposed = api.call(
        "POST",
        f"/terminology/{FACTORY}/propose",
        rival,
        201,
        {"expression": "rival words", "concept": "MACHINE", "meaning": "rival"},
    )
    assert proposed["expression"] == "rival words"
    assert world.view() == before


def test_the_victims_brief_cannot_be_approved_through_an_own_session_of_the_same_name(
    world: World,
) -> None:
    api, rival = world.api, world.rival
    api.http.post(f"{PREFIX}/sessions", headers=rival, json={"session_id": "TWIN", "title": "x"})
    for sid in ("TWIN", SID):
        response = api.http.post(
            f"{PREFIX}/sessions/{sid}/decide-on",
            headers=rival,
            json={
                "brief_sha256": world.brief["brief_sha256"],
                "verdict": "APPROVED",
                "scenario_id": "MACH120",
                "acknowledged": [],
                "reason": "SYNTHETIC brief transplant",
            },
        )
        assert response.status_code in {400, 404}, response.text[:200]
        assert "UNKNOWN_BRIEF" in response.text or "UNKNOWN_SESSION" in response.text


@pytest.mark.parametrize("roles", [(), ("nonsense",)])
def test_a_token_without_a_recognised_role_has_no_industrial_access(
    world: World, roles: tuple[str, ...]
) -> None:
    nobody = world.api.kit.headers(sub="nobody", roles=roles, tenant=VICTIM)
    for path in ("/sessions", f"/sessions/{SID}/state", f"/sessions/{SID}/history"):
        response = world.api.http.get(PREFIX + path, headers=nobody)
        assert response.status_code == 403, (path, response.status_code, response.text[:200])


def test_an_admin_of_the_same_tenant_has_no_approval_right_and_none_elsewhere(
    world: World,
) -> None:
    """There is no cross-tenant or system role. ADMIN means planner, in its own tenant only."""
    own = world.api.kit.headers(sub="root", roles=("admin",), tenant=VICTIM)
    world.api.review(SID, world.brief, own, 403)
    other = world.api.kit.headers(sub="root", roles=("admin",), tenant="rival-tenant")
    response = world.api.http.get(f"{PREFIX}/sessions/ACME-NOTE/state", headers=other)
    assert response.status_code == 404


def test_the_same_tenant_approver_still_approves_and_only_the_owner_sees_it(
    world: World,
) -> None:
    record = world.api.review(SID, world.brief, world.api.approver, 200)
    assert record["approver_id"] == "synthetic_approver"
    assert len(world.api.approvals(SID)) == 1
    response = world.api.http.get(f"{PREFIX}/sessions/{SID}/history", headers=world.rival)
    assert world.brief["brief_sha256"] not in response.text


# ------------------------------------------------------------------ below the API
def principal(tenant: str, role: Role, name: str = "pat") -> Principal:
    return Principal(name, ActorKind.HUMAN, frozenset({role, Role.VIEWER}), tenant_id=tenant)


def service_with_brief(tmp_path: Path) -> tuple[GovernedSessions, Any]:
    service = sessions(tmp_path / "g.db")
    planner = principal("tenant-a", Role.PLANNER)
    service.create(planner, SID, "[SYNTHETIC] tenant a")
    for key, value in strict().items():
        service.assert_fact(planner, SID, key, value)
    return service, service.run_decision(planner, SID, [])


def test_every_service_path_is_confined_to_the_principals_tenant(tmp_path: Path) -> None:
    service, brief = service_with_brief(tmp_path)
    planner = principal("tenant-b", Role.PLANNER, "mallory")
    approver = principal("tenant-b", Role.APPROVER, "mallory")
    reads_and_writes: list[Callable[[], Any]] = [
        lambda: service.state(planner, SID),
        lambda: service.history(SID, approver),
        lambda: service.build(planner, SID),
        lambda: service.assert_fact(planner, SID, "resource:MACHINE:capacity", "1"),
        lambda: service.confirm(planner, SID, ["resource:MACHINE:capacity"]),
        lambda: service.assume_defaults(planner, SID, "SYNTHETIC attack rationale"),
        lambda: service.retract(planner, SID, 1),
        lambda: service.resolve(planner, SID, 1),
        lambda: service.append_proposals(planner, SID, lambda ledger: (ledger, None)),
        lambda: service.run_decision(planner, SID, []),
        lambda: service.decide_on(
            approver, SID, brief.brief_sha256, Verdict.APPROVED, "BASE", frozenset(), "x" * 12
        ),
    ]
    for attempt in reads_and_writes:
        with pytest.raises(Exception, match="UNKNOWN_SESSION"):
            attempt()
    assert service.list_sessions(planner) == []
    owner = principal("tenant-a", Role.APPROVER, "ari")
    assert service.history(SID, owner).records == ()


def test_storage_itself_holds_nothing_of_another_tenant(tmp_path: Path) -> None:
    _, brief = service_with_brief(tmp_path)
    base = SqliteStore(tmp_path / "g.db")
    other = base.scoped("tenant-b")
    attempts: list[Callable[[], Any]] = [
        lambda: other.load_ledger(SID),
        lambda: other.get_brief(SID, brief.brief_sha256),
        lambda: other.get_brief_evidence(SID, brief.brief_sha256),
        lambda: other.load_history(SID),
    ]
    for attempt in attempts:
        with pytest.raises(Exception, match="UNKNOWN_SESSION"):
            attempt()
    assert base.list_sessions() == []  # the unscoped partition holds no tenant data
    with pytest.raises(Exception, match="UNKNOWN_SESSION"):
        base.load_history(SID)
    assert base.scoped("tenant-a").get_brief_evidence(SID, brief.brief_sha256)


@pytest.mark.parametrize(
    "tenant", ["Tenant-A", "TENANT-A", "../tenant-a", "tenant-a/..", "tenant-a ", "%"]
)
def test_look_alike_and_hostile_tenant_ids_never_share_or_escape(
    tmp_path: Path, tenant: str
) -> None:
    base = tmp_path / "g.db"
    mine, theirs = tenant_database(base, "tenant-a"), tenant_database(base, tenant)
    assert theirs.parent == tmp_path and theirs.name.lower() != mine.name.lower()


def test_a_blank_tenant_can_never_select_a_partition(tmp_path: Path) -> None:
    for blank in ("", "   "):
        with pytest.raises(ValueError, match="tenant id is required"):
            tenant_database(tmp_path / "g.db", blank)


def test_a_business_policy_applies_only_to_the_tenant_it_names(tmp_path: Path) -> None:
    """Both tenants use the ids A, B, MACHINE and LABOR."""
    limits = tuple(
        limit(quantity, ident, unit, "0.001")
        for quantity, ident, unit in (
            ("product_quantity", "A", "piece"),
            ("product_quantity", "B", "piece"),
            ("resource_usage", "MACHINE", "h"),
            ("resource_usage", "LABOR", "h"),
        )
    )
    service = sessions(
        tmp_path / "g.db", business_policies=by_tenant(policy(*limits, tenant_id="tenant-a"))
    )
    seen = {}
    for tenant in ("tenant-a", "tenant-b"):
        planner = principal(tenant, Role.PLANNER)
        service.create(planner, SID, "[SYNTHETIC]")
        for key, value in strict(a="3", b="7").items():
            service.assert_fact(planner, SID, key, value)
        brief = service.run_decision(planner, SID, [])
        seen[tenant] = [
            line
            for line in brief.evidence[0].verification_levels
            if line.startswith("BUSINESS_ACCEPTANCE:")
        ]
    assert "BUSINESS_ACCEPTANCE:status=WITHIN_BUSINESS_LIMITS" in seen["tenant-a"]
    assert "BUSINESS_ACCEPTANCE:status=UNKNOWN" in seen["tenant-b"]
    assert "BUSINESS_ACCEPTANCE:policy=MISSING" in seen["tenant-b"]


def test_the_api_never_touches_a_store_directly() -> None:
    """Every access goes through the service, which selects the partition from the principal."""
    source = Path(industrial_api.__file__).read_text("utf-8")
    assert not re.findall(r"sessions\._|\._conn\b|\.history\(session_id\)", source)
