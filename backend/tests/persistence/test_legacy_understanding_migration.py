"""DR-P1-2: every legacy ``understanding`` row is migrated to its session's mapped tenant or
preserved in quarantine with its provenance. None is dropped. SYNTHETIC data."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from qorvexa.industrial.migration import legacy as lm
from qorvexa.industrial.ontology.understanding_record import UnderstandingRecord
from qorvexa.industrial.tenancy import tenant_database
from qorvexa.industrial.understanding import SourceDocument
from qorvexa.industrial.understanding.pipeline import UnderstandingSession
from qorvexa.industrial.understanding.terminology import (
    SqliteTerminologyStore,
    TerminologyBook,
)
from tests.persistence.support import governed, planner, ready, table
from tests.persistence.test_legacy_migration import mapping, run, statuses

LEGACY = planner("")
# (session, factory, text): OLD-1 has two factories, to check order and per-row handling
SEED = (
    ("OLD-1", "factory-1", "Machine M1 has 100 hours."),
    ("OLD-1", "factory-2", "Machine M2 has 80 hours. آلة ثانية"),
    ("OLD-2", "factory-3", "Machine M3 has 60 hours."),
)


def record(tmp_path: Path, sid: str, factory: str, text: str) -> str:
    """A real stored analysis, built by the pipeline the API uses."""
    book = TerminologyBook(SqliteTerminologyStore(tmp_path / "scratch-terms.db"), factory)
    dialogue = UnderstandingSession(book)
    document = SourceDocument(source_id=f"{sid}-turn-0", factory_id=factory, text=text, turn=0)
    report = dialogue.submit(document)
    return UnderstandingRecord(
        factory_id=factory,
        documents=(document,),
        report=report,
        links=None,
        clarification=dialogue.clarification_state,
    ).model_dump_json()


@pytest.fixture
def data(tmp_path: Path) -> Path:
    directory = tmp_path / "data"
    directory.mkdir()
    sessions = governed(directory / "industrial_governance.db")
    for sid in ("OLD-1", "OLD-2"):
        ready(sessions, LEGACY, sid)
    for sid, factory, text in SEED:
        with sessions.store.unit_of_work() as unit:
            unit.save_understanding(
                sid, factory, record(tmp_path, sid, factory, text), "2026-01-01T00:00:00+00:00"
            )
    return directory


def legacy_rows(data: Path) -> list[tuple[Any, ...]]:
    return table(data / "industrial_governance.db", "understanding")


def tenant_rows(data: Path, tenant: str) -> list[tuple[Any, ...]]:
    path = tenant_database(data / "industrial_governance.db", tenant)
    return table(path, "understanding") if path.is_file() else []


def quarantine(data: Path, run_id: str) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(data / lm.LEDGER_DB)) as c:
        c.row_factory = sqlite3.Row
        found = c.execute(
            "SELECT * FROM quarantine WHERE run_id=? ORDER BY source_rowid", (run_id,)
        ).fetchall()
    return [dict(r) for r in found]


def preserved(entry: dict[str, Any]) -> tuple[Any, ...]:
    return (entry["session_id"], entry["factory_id"], entry["body"], entry["updated_at"])


BOTH = {"OLD-1": "acme", "OLD-2": "globex"}


def test_mapped_rows_move_byte_for_byte_to_their_sessions_tenant_only(
    data: Path, tmp_path: Path
) -> None:
    originals = legacy_rows(data)
    report = run(data, tmp_path, mapping(tmp_path, sessions=BOTH))
    assert report["status"] == "COMPLETED"
    assert report["understanding"] == {
        "source_rows": 3,
        "migrated": 3,
        "already_present": 0,
        "quarantined": 0,
        "unaccounted": 0,
    }
    assert tenant_rows(data, "acme") == originals[:2]
    assert tenant_rows(data, "globex") == originals[2:]
    assert legacy_rows(data) == originals
    assert quarantine(data, report["run_id"]) == []


def test_the_migrated_analysis_is_readable_by_the_owner_and_no_one_else(
    data: Path, tmp_path: Path
) -> None:
    run(data, tmp_path, mapping(tmp_path, sessions=BOTH))
    sessions = governed(data / "industrial_governance.db")
    latest = sessions.understanding_of(planner("acme"), "OLD-1")
    assert latest == legacy_rows(data)[1][2]  # "latest" keeps its legacy meaning
    assert UnderstandingRecord.model_validate_json(latest).factory_id == "factory-2"
    assert sessions.understanding_of(planner("acme"), "OLD-1", "factory-1")
    for tenant, sid in (("globex", "OLD-1"), ("acme", "OLD-2"), ("initech", "OLD-1")):
        with pytest.raises(Exception, match="UNKNOWN_SESSION"):
            sessions.understanding_of(planner(tenant), sid)


@pytest.mark.parametrize("owners", [{}, {"OLD-2": "globex"}])
def test_rows_without_an_owner_are_preserved_in_quarantine(
    data: Path, tmp_path: Path, owners: dict[str, str]
) -> None:
    originals = legacy_rows(data)
    report = run(data, tmp_path, mapping(tmp_path, sessions=owners))
    unowned = [r for r in originals if r[0] not in owners]
    kept = quarantine(data, report["run_id"])
    assert [preserved(e) for e in kept] == unowned
    counts = report["understanding"]
    assert counts["quarantined"] == len(unowned) and counts["unaccounted"] == 0
    assert counts["migrated"] + counts["quarantined"] == counts["source_rows"] == 3
    assert tenant_rows(data, "acme") == []
    assert legacy_rows(data) == originals
    for entry in kept:  # provenance
        assert entry["tenant_id"] is None
        assert entry["source_file"] == "industrial_governance.db"
        assert entry["source_table"] == "understanding"
        assert entry["status"] == "QUARANTINED_UNMAPPED" and entry["reason"]
        assert entry["source_rowid"] >= 1 and entry["quarantined_at"]
        assert entry["body_sha256"] == hashlib.sha256(entry["body"].encode()).hexdigest()
    public = [q for q in report["quarantined_rows"]]
    assert len(public) == len(unowned) and all("body" not in q for q in public)


def test_a_factory_mapped_to_another_tenant_makes_ownership_unsafe(
    data: Path, tmp_path: Path
) -> None:
    """The factory of an analysis is claimed by someone other than the session's owner."""
    book = TerminologyBook(SqliteTerminologyStore(data / "industrial_terminology.db"), "factory-2")
    from qorvexa.industrial.formulation import ActorKind
    from qorvexa.industrial.governance import Principal, Role

    who = Principal("pat", ActorKind.HUMAN, frozenset({Role.PLANNER}), frozenset({"factory-2"}))
    book.propose(who, expression="the big press", concept="MACHINE", meaning="synthetic")
    report = run(
        data,
        tmp_path,
        mapping(tmp_path, sessions=BOTH, terminology_factories={"factory-2": "globex"}),
    )
    assert statuses(report)["OLD-1"] == "QUARANTINED_CONFLICT"
    assert statuses(report)["OLD-2"] == "MIGRATED"
    assert tenant_rows(data, "acme") == []
    assert [preserved(e) for e in quarantine(data, report["run_id"])] == legacy_rows(data)[:2]


def _execute(path: Path, sql: str, *args: Any) -> None:
    with closing(sqlite3.connect(path)) as c, c:
        c.execute(sql, args)


@pytest.mark.parametrize(
    "damage",
    [
        "not json",
        json.dumps({"schema_version": 1}),
        "FACTORY_MISMATCH",
    ],
)
def test_a_damaged_row_is_quarantined_with_its_content_never_dropped(
    data: Path, tmp_path: Path, damage: str
) -> None:
    body = legacy_rows(data)[2][2] if damage == "FACTORY_MISMATCH" else damage
    if damage == "FACTORY_MISMATCH":
        body = legacy_rows(data)[0][2]  # a valid record of factory-1 filed under factory-3
    _execute(
        data / "industrial_governance.db",
        "UPDATE understanding SET body=? WHERE session_id='OLD-2'",
        body,
    )
    report = run(data, tmp_path, mapping(tmp_path, sessions=BOTH))
    assert statuses(report) == {"OLD-1": "MIGRATED", "OLD-2": "QUARANTINED_INVALID"}
    (entry,) = quarantine(data, report["run_id"])
    assert entry["session_id"] == "OLD-2" and entry["body"] == body
    assert tenant_rows(data, "globex") == []
    assert report["understanding"]["unaccounted"] == 0


def test_an_orphaned_row_is_preserved_and_never_assigned(data: Path, tmp_path: Path) -> None:
    _execute(
        data / "industrial_governance.db",
        "INSERT INTO understanding VALUES('GHOST','factory-1','{}','2026-01-01T00:00:00+00:00')",
    )
    report = run(data, tmp_path, mapping(tmp_path, sessions=BOTH))
    assert statuses(report)["GHOST"] == "QUARANTINED_ORPHAN"
    (entry,) = quarantine(data, report["run_id"])
    assert preserved(entry) == ("GHOST", "factory-1", "{}", "2026-01-01T00:00:00+00:00")
    assert report["understanding"] == {
        "source_rows": 4,
        "migrated": 3,
        "already_present": 0,
        "quarantined": 1,
        "unaccounted": 0,
    }


def test_rerunning_is_idempotent_and_quarantine_history_is_kept(data: Path, tmp_path: Path) -> None:
    file = mapping(tmp_path, sessions={"OLD-1": "acme"})
    first = run(data, tmp_path, file)
    copied = tenant_rows(data, "acme")
    second = run(data, tmp_path, file, "backup-2")
    assert tenant_rows(data, "acme") == copied
    assert second["understanding"] == {
        "source_rows": 3,
        "migrated": 0,
        "already_present": 2,
        "quarantined": 1,
        "unaccounted": 0,
    }
    for report in (first, second):
        assert [e["session_id"] for e in quarantine(data, report["run_id"])] == ["OLD-2"]


def test_a_later_mapping_migrates_a_previously_quarantined_row(data: Path, tmp_path: Path) -> None:
    first = run(data, tmp_path, mapping(tmp_path, sessions={"OLD-1": "acme"}))
    run(data, tmp_path, mapping(tmp_path, sessions=BOTH), "backup-2")
    assert tenant_rows(data, "globex") == legacy_rows(data)[2:]
    assert len(quarantine(data, first["run_id"])) == 1  # evidence of the earlier run stays


def test_a_failure_before_commit_leaves_no_partial_copy_and_quarantines_the_rows(
    data: Path, tmp_path: Path
) -> None:
    def fail_first(item: lm.Item) -> None:
        if item.item_id == "OLD-1":
            raise RuntimeError("injected")

    file = mapping(tmp_path, sessions=BOTH)
    report = run(data, tmp_path, file, before_commit=fail_first)
    assert report["status"] == "COMPLETED_WITH_FAILURES"
    assert tenant_rows(data, "acme") == []
    assert [preserved(e) for e in quarantine(data, report["run_id"])] == legacy_rows(data)[:2]
    assert report["understanding"]["unaccounted"] == 0
    recovered = run(data, tmp_path, file, "backup-2")
    assert recovered["status"] == "COMPLETED"
    assert tenant_rows(data, "acme") == legacy_rows(data)[:2]


def test_a_crash_after_the_copy_is_resolved_by_rerunning(data: Path, tmp_path: Path) -> None:
    class Killed(BaseException):
        pass

    def kill(item: lm.Item) -> None:
        if item.item_id == "OLD-2":
            raise Killed

    file = mapping(tmp_path, sessions=BOTH)
    with pytest.raises(Killed):
        run(data, tmp_path, file, before_commit=kill)
    assert tenant_rows(data, "globex") == []
    report = run(data, tmp_path, file, "backup-2")
    assert statuses(report) == {"OLD-1": "ALREADY_MIGRATED", "OLD-2": "MIGRATED"}
    assert tenant_rows(data, "acme") + tenant_rows(data, "globex") == legacy_rows(data)


def test_rollback_removes_the_copies_keeps_the_originals_and_can_be_reapplied(
    data: Path, tmp_path: Path
) -> None:
    originals = legacy_rows(data)
    file = mapping(tmp_path, sessions=BOTH)
    report = run(data, tmp_path, file)
    undone = lm.rollback(data, report["run_id"], "operator@test")
    assert undone["status"] == "ROLLED_BACK"
    assert tenant_rows(data, "acme") == tenant_rows(data, "globex") == []
    assert legacy_rows(data) == originals
    run(data, tmp_path, file, "backup-2")
    assert tenant_rows(data, "acme") == originals[:2]


def test_rollback_refuses_to_delete_an_analysis_changed_after_migration(
    data: Path, tmp_path: Path
) -> None:
    report = run(data, tmp_path, mapping(tmp_path, sessions=BOTH))
    acme = tenant_database(data / "industrial_governance.db", "acme")
    _execute(
        acme,
        "UPDATE understanding SET updated_at='2027-01-01' WHERE factory_id='factory-1'",
    )
    changed = tenant_rows(data, "acme")
    undone = lm.rollback(data, report["run_id"], "operator@test")
    assert statuses(undone)["OLD-1"] == "ROLLBACK_BLOCKED"
    assert tenant_rows(data, "acme") == changed
    assert tenant_rows(data, "globex") == []


def test_a_session_copied_without_its_analysis_by_the_old_tool_is_not_silently_accepted(
    data: Path, tmp_path: Path
) -> None:
    """What the defective version left behind: the tenant has the session but no analysis."""
    file = mapping(tmp_path, sessions=BOTH)
    run(data, tmp_path, file)
    acme = tenant_database(data / "industrial_governance.db", "acme")
    _execute(acme, "DELETE FROM understanding")
    report = run(data, tmp_path, file, "backup-2")
    assert statuses(report)["OLD-1"] == "QUARANTINED_CONFLICT"
    assert [preserved(e) for e in quarantine(data, report["run_id"])] == legacy_rows(data)[:2]
    assert tenant_rows(data, "acme") == []  # nothing is merged without a human decision


def test_a_backup_and_the_dry_run_include_the_rows(data: Path, tmp_path: Path) -> None:
    from qorvexa.persistence import backup

    file = mapping(tmp_path, sessions=BOTH)
    items = {i.item_id: i for i in lm.plan(data, lm.load_mapping(file)[0])}
    assert not (data / lm.LEDGER_DB).exists()
    legacy = data / "industrial_governance.db"
    for sid in ("OLD-1", "OLD-2"):  # the dry run counts the analyses with the other rows
        expected = sum(
            sum(r[0] == sid for r in table(legacy, name))
            for name in (
                "sessions",
                "ledger_entries",
                "briefs",
                "decisions",
                "executions",
                "outcomes",
                "understanding",
            )
        )
        assert items[sid].rows == expected
    report = run(data, tmp_path, file)
    saved = Path(report["backup_dir"])
    assert backup.verify(saved).ok
    assert table(saved / "industrial_governance.db", "understanding") == legacy_rows(data)


def test_a_run_recorded_before_accounting_existed_does_not_claim_any(
    data: Path, tmp_path: Path
) -> None:
    """A ledger written by the old tool has no accounting: unknown, never "migrated"."""
    report = run(data, tmp_path, mapping(tmp_path, sessions=BOTH))
    _execute(data / lm.LEDGER_DB, "DELETE FROM accounting")
    assert lm.run_report(data, report["run_id"])["understanding"] is None


def test_a_row_that_is_not_really_in_the_tenant_fails_the_run_and_is_quarantined(
    data: Path, tmp_path: Path
) -> None:
    """A row written to the legacy store after its session was copied (app left running)."""
    late = record(tmp_path, "OLD-1", "factory-9", "Machine M9 has 9 hours.")

    def write_late(item: lm.Item) -> None:
        if item.item_id == "OLD-2":
            _execute(
                data / "industrial_governance.db",
                "INSERT INTO understanding VALUES('OLD-1','factory-9',?,'2026-01-02')",
                late,
            )

    report = run(data, tmp_path, mapping(tmp_path, sessions=BOTH), before_commit=write_late)
    assert report["status"] == "COMPLETED_WITH_FAILURES"
    assert report["understanding"] == {
        "source_rows": 4,
        "migrated": 3,
        "already_present": 0,
        "quarantined": 1,
        "unaccounted": 1,
    }
    (entry,) = quarantine(data, report["run_id"])
    assert entry["body"] == late and entry["status"] == "QUARANTINED_NOT_IN_TENANT"
