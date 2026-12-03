"""ADV-P1-02/-03 over HTTP and configuration, and the version-4 governance migration. SYNTHETIC."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from qorvexa.api.app import create_app
from qorvexa.industrial.governance.decisions import DecisionError
from qorvexa.industrial.governance.store import MIGRATIONS, SqliteStore
from qorvexa.industrial.production_planning.acceptance import PolicyError, load_policies
from qorvexa.industrial.tenancy import tenant_database
from qorvexa.persistence.schema import versions
from tests.auth_helpers import AuthKit
from tests.test_numerical_governance import APPROVER, SID, TENANT, approve, decided, sessions
from tests.test_strict_api_e2e import serving
from tests.test_unit_aware_formulation import strict


# ------------------------------------------------------------------ ADV-P1-03 over HTTP
@pytest.mark.parametrize("environment", ["development", "test"])
@pytest.mark.parametrize("separation", [True, False])
def test_separation_of_duties_is_the_setting_in_every_environment(
    tmp_path: Path, environment: str, separation: bool
) -> None:
    with serving(
        tmp_path / "app", environment=environment, require_separation_of_duties=separation
    ) as api:
        both = api.token("solo", "engineer", "approver")
        api.planner = both
        api.ready("S1", strict())
        brief = api.decide("S1")
        if separation:
            api.review("S1", brief, both, 400)
            assert api.approvals("S1") == []
        else:
            record = api.review("S1", brief, both, 200)
            assert record["self_approved"] is True


@pytest.mark.parametrize("separation", [True, False])
def test_production_keeps_its_floor_whatever_the_setting(tmp_path: Path, separation: bool) -> None:
    with serving(
        tmp_path / "app", environment="production", require_separation_of_duties=separation
    ) as api:
        both = api.token("solo", "engineer", "approver")
        api.planner = both
        api.ready("S1", strict())
        brief = api.decide("S1")
        refusal = api.review("S1", brief, both, 400)
        assert "PRODUCTION_APPROVAL_BLOCKED" in refusal["detail"]


# ------------------------------------------------------------------ ADV-P1-02: configuration
def write_policy(
    directory: Path, name: str, tenant: str, kind: str = "NO_LIMITS_ACKNOWLEDGED"
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{name}.json").write_text(
        json.dumps(
            {
                "policy_id": f"{tenant}-policy",
                "version": "1",
                "approved_by": "SYNTHETIC process owner",
                "tenant_id": tenant,
                "kind": kind,
                "limits": [],
            }
        ),
        "utf-8",
    )


def test_each_tenant_has_its_own_file_and_a_second_one_is_a_conflict(tmp_path: Path) -> None:
    write_policy(tmp_path, "a", "acme")
    write_policy(tmp_path, "b", "globex")
    assert set(load_policies(tmp_path)) == {"acme", "globex"}
    write_policy(tmp_path, "c", "acme")
    with pytest.raises(PolicyError, match="CONFLICTING_POLICIES"):
        load_policies(tmp_path)


def test_an_unusable_policy_directory_stops_the_application_at_startup(tmp_path: Path) -> None:
    kit = AuthKit(tmp_path)
    broken = tmp_path / "policies"
    broken.mkdir()
    (broken / "bad.json").write_text("{not json", "utf-8")
    with pytest.raises(PolicyError):
        create_app(kit.settings(business_tolerance_policy_dir=broken))
    with pytest.raises(PolicyError, match="BUSINESS_POLICY_INVALID"):
        create_app(kit.settings(business_tolerance_policy_dir=tmp_path / "missing"))


def test_a_tenant_without_a_file_is_blocked_once_policies_are_configured(tmp_path: Path) -> None:
    write_policy(tmp_path / "policies", "other", "globex")  # nothing for acme
    with serving(tmp_path / "app", business_tolerance_policy_dir=tmp_path / "policies") as api:
        api.ready("P1", strict(a="3", b="7"))
        brief = api.decide("P1")
        assert brief["recommendation"]["status"] == "NO_VERIFIED_RECOMMENDATION"
        assert any(
            "policy=MISSING" in level
            for e in brief["evidence"]
            for level in e["verification_levels"]
        )
        api.review("P1", brief, api.approver, 400)


# ------------------------------------------------------------------ the version-4 migration
def downgrade_to_v3(db: Path) -> None:
    with closing(sqlite3.connect(tenant_database(db, TENANT))) as c, c:
        c.execute("DROP TABLE brief_evidence")
        c.execute("DELETE FROM schema_migrations WHERE component='governance' AND version=4")


def test_a_version_3_partition_is_upgraded_with_its_data_intact_and_repeatably(
    tmp_path: Path,
) -> None:
    db = tmp_path / "g.db"
    service, brief = decided(db)
    approve(service, brief)  # an existing approval in history
    before = service.history(SID, APPROVER)
    downgrade_to_v3(db)
    path = tenant_database(db, TENANT)
    assert versions(path)["governance"] == 3
    for _ in range(2):  # opening it again changes nothing the second time
        reopened = sessions(db, solver=False)
        assert reopened.history(SID, APPROVER) == before  # approvals and chain verify as before
        assert versions(path)["governance"] == len(MIGRATIONS) == 4
    assert SqliteStore(db).scoped(TENANT).get_brief(SID, brief.brief_sha256) is not None


def test_a_brief_made_before_the_migration_stays_on_record_but_cannot_be_approved(
    tmp_path: Path,
) -> None:
    db = tmp_path / "g.db"
    _, brief = decided(db)
    downgrade_to_v3(db)
    legacy = sessions(db, solver=False)
    with pytest.raises(DecisionError) as caught:
        approve(legacy, brief)
    assert caught.value.code == "EVIDENCE_UNAVAILABLE"
    assert legacy.history(SID, APPROVER).records == ()  # nothing was approved, nothing lost
    assert SqliteStore(db).scoped(TENANT).get_brief(SID, brief.brief_sha256) is not None
