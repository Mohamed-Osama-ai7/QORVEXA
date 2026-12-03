"""Legacy (unscoped) data: dry run, explicit ownership, quarantine, idempotency and rollback."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from qorvexa.industrial.migration import legacy as lm
from qorvexa.industrial.tenancy import tenant_database
from qorvexa.industrial.understanding.terminology import SqliteTerminologyStore, TerminologyBook
from tests.persistence.support import governed, planner, ready, snapshot, table

LEGACY = planner("")  # the unscoped, pre-tenancy partition


def digests(directory: Path) -> dict[str, dict[str, list[tuple[Any, ...]]]]:
    """Every row of every legacy database (what "originals preserved" means)."""
    out: dict[str, dict[str, list[tuple[Any, ...]]]] = {}
    for source in lm.SOURCES:
        path = directory / source.filename
        if path.is_file():
            with closing(sqlite3.connect(path)) as c:
                present = {r[0] for r in c.execute("SELECT name FROM sqlite_master")}
                out[source.filename] = {
                    t: c.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall()  # noqa: S608
                    for t, _ in source.tables
                    if t in present
                }
    return out


@pytest.fixture
def data(tmp_path: Path) -> Path:
    """SYNTHETIC legacy data: two solved sessions and one factory's terminology."""
    directory = tmp_path / "data"
    directory.mkdir()
    sessions = governed(directory / "industrial_governance.db")
    for sid in ("OLD-1", "OLD-2"):
        ready(sessions, LEGACY, sid)
    sessions.run_decision(LEGACY, "OLD-1", [])
    book = TerminologyBook(
        SqliteTerminologyStore(directory / "industrial_terminology.db"), "factory-1"
    )
    from qorvexa.industrial.formulation import ActorKind
    from qorvexa.industrial.governance import Principal, Role

    who = Principal("pat", ActorKind.HUMAN, frozenset({Role.PLANNER}), frozenset({"factory-1"}))
    book.propose(who, expression="the big press", concept="MACHINE", meaning="synthetic")
    return directory


def mapping(path: Path, **parts: dict[str, str]) -> Path:
    target = path / "mapping.json"
    target.write_text(json.dumps({"format": lm.MAPPING_FORMAT, **parts}), "utf-8")
    return target


def statuses(report: Any) -> dict[str, str]:
    return {i["item_id"]: i["status"] for i in report["items"]}


def run(data: Path, tmp_path: Path, file: Path, name: str = "backup", **extra: Any) -> Any:
    return lm.apply(data, file, tmp_path / name, "operator@test", **extra)


def partition(data: Path, tenant: str) -> Path:
    return tenant_database(data / "industrial_governance.db", tenant)


def full_mapping(tmp_path: Path) -> Path:
    return mapping(
        tmp_path,
        sessions={"OLD-1": "acme", "OLD-2": "globex"},
        terminology_factories={"factory-1": "acme"},
    )


def test_the_dry_run_writes_nothing(data: Path, tmp_path: Path) -> None:
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in data.glob("*.db")}
    items = lm.plan(data, lm.load_mapping(full_mapping(tmp_path))[0])
    assert {i.status for i in items} == {lm.Status.READY}
    after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in data.glob("*.db")}
    assert after == before and not (data / lm.LEDGER_DB).exists()


def test_without_an_explicit_owner_nothing_is_assigned(data: Path, tmp_path: Path) -> None:
    """One tenant, a recorded creator, a factory name: none of these is ownership."""
    report = run(data, tmp_path, mapping(tmp_path))
    assert set(statuses(report).values()) == {"QUARANTINED_UNMAPPED"}
    assert not list(data.glob("*.tenant-*"))
    assert lm.status(data)["legacy_data_present"] is True


def test_a_partial_mapping_migrates_only_what_it_names(data: Path, tmp_path: Path) -> None:
    report = run(data, tmp_path, mapping(tmp_path, sessions={"OLD-1": "acme"}))
    assert statuses(report) == {
        "OLD-1": "MIGRATED",
        "OLD-2": "QUARANTINED_UNMAPPED",
        "factory-1": "QUARANTINED_UNMAPPED",
    }
    assert [r[0] for r in table(partition(data, "acme"), "sessions")] == ["OLD-1"]


def test_migrated_data_is_identical_usable_and_isolated(data: Path, tmp_path: Path) -> None:
    originals = digests(data)
    report = run(data, tmp_path, full_mapping(tmp_path))
    assert report["status"] == "COMPLETED" and report["counts"] == {"MIGRATED": 3}
    assert digests(data) == originals  # the legacy rows are untouched
    sessions = governed(data / "industrial_governance.db")
    acme, globex = planner("acme"), planner("globex")
    assert sessions.latest_brief(acme, "OLD-1").brief_sha256
    assert sessions.state(globex, "OLD-2").status.value == "READY"
    assert [r[0] for r in sessions.list_sessions(planner_viewer("acme"))] == ["OLD-1"]
    terms = SqliteTerminologyStore(data / "industrial_terminology.db").scoped("acme")
    assert [e.expression for e in terms.latest_all("factory-1")] == ["the big press"]
    events = [json.loads(r[2]) for r in table(partition(data, "acme"), "outbox")]
    assert [e["action"] for e in events] == ["planning.legacy_session_migrated"]
    assert events[0]["actor_id"] == "operator@test"
    assert all(i["digest"] and i["source_file"] for i in report["items"])  # provenance


def planner_viewer(tenant: str) -> Any:
    from qorvexa.industrial.formulation import ActorKind
    from qorvexa.industrial.governance import Principal, Role

    return Principal("v", ActorKind.HUMAN, frozenset({Role.VIEWER}), tenant_id=tenant)


def test_running_again_changes_nothing(data: Path, tmp_path: Path) -> None:
    file = full_mapping(tmp_path)
    run(data, tmp_path, file)
    before = snapshot(partition(data, "acme"))
    again = run(data, tmp_path, file, "backup-2")
    assert again["counts"] == {"ALREADY_MIGRATED": 3}
    assert snapshot(partition(data, "acme")) == before


def test_a_backup_is_taken_first_and_never_overwritten(data: Path, tmp_path: Path) -> None:
    from qorvexa.persistence import backup

    report = run(data, tmp_path, full_mapping(tmp_path))
    assert backup.verify(Path(report["backup_dir"])).ok
    with pytest.raises(backup.BackupError, match="TARGET_NOT_EMPTY"):
        run(data, tmp_path, full_mapping(tmp_path))


def test_rollback_removes_only_the_copies_and_is_repeatable(data: Path, tmp_path: Path) -> None:
    originals = digests(data)
    report = run(data, tmp_path, full_mapping(tmp_path))
    undone = lm.rollback(data, report["run_id"], "operator@test")
    assert undone["status"] == "ROLLED_BACK" and undone["counts"] == {"ROLLED_BACK": 3}
    assert table(partition(data, "acme"), "sessions") == []
    assert table(partition(data, "acme"), "ledger_entries") == []
    assert digests(data) == originals
    assert lm.rollback(data, report["run_id"], "operator@test")["status"] == "ROLLED_BACK"
    again = run(data, tmp_path, full_mapping(tmp_path), "backup-2")
    assert again["counts"] == {"MIGRATED": 3}


def test_rollback_never_deletes_work_done_after_migration(data: Path, tmp_path: Path) -> None:
    report = run(data, tmp_path, full_mapping(tmp_path))
    sessions = governed(data / "industrial_governance.db")
    sessions.assert_fact(planner("acme"), "OLD-1", "problem:title", "edited after migration")
    undone = lm.rollback(data, report["run_id"], "operator@test")
    assert undone["status"] == "ROLLBACK_PARTIAL"
    assert statuses(undone)["OLD-1"] == "ROLLBACK_BLOCKED"
    assert statuses(undone)["OLD-2"] == "ROLLED_BACK"
    assert sessions.state(planner("acme"), "OLD-1").status.value


class CrashError(RuntimeError):
    pass


def test_a_failure_inside_one_unit_leaves_it_uncopied_and_the_rerun_finishes(
    data: Path, tmp_path: Path
) -> None:
    def fail_second(item: lm.Item) -> None:
        if item.item_id == "OLD-2":
            raise CrashError()

    report = run(data, tmp_path, full_mapping(tmp_path), before_commit=fail_second)
    assert report["status"] == "COMPLETED_WITH_FAILURES"
    assert statuses(report)["OLD-1"] == "MIGRATED"
    for name in ("sessions", "ledger_entries", "outbox"):
        assert table(partition(data, "globex"), name) == []
    again = run(data, tmp_path, full_mapping(tmp_path), "backup-2")
    assert statuses(again)["OLD-2"] == "MIGRATED"
    assert statuses(again)["OLD-1"] == "ALREADY_MIGRATED"


def test_a_run_interrupted_after_a_copy_can_still_be_rolled_back(
    data: Path, tmp_path: Path
) -> None:
    """The process dies after committing a copy but before marking it done in the ledger."""
    report = run(data, tmp_path, full_mapping(tmp_path))
    with closing(sqlite3.connect(data / lm.LEDGER_DB)) as c:
        c.execute("UPDATE items SET status='PENDING' WHERE item_id='OLD-1'")
        c.commit()
    undone = lm.rollback(data, report["run_id"], "operator@test")
    assert statuses(undone)["OLD-1"] == "ROLLED_BACK"
    assert table(partition(data, "acme"), "sessions") == []


def test_damaged_orphaned_and_conflicting_records_are_quarantined(
    data: Path, tmp_path: Path
) -> None:
    with closing(sqlite3.connect(data / "industrial_governance.db")) as c:
        body = c.execute(
            "SELECT body FROM ledger_entries WHERE session_id='OLD-2' ORDER BY seq LIMIT 1"
        ).fetchone()[0]
        forged = body.replace('"at":"', '"at":"x', 1)
        assert forged != body
        c.execute(
            "UPDATE ledger_entries SET body=? WHERE session_id='OLD-2' AND body=?", (forged, body)
        )
        c.execute("INSERT INTO ledger_entries VALUES('GHOST', 1, '{}', '2026-01-01')")
        c.commit()
    mine = governed(data / "industrial_governance.db")
    mine.create(planner("acme"), "OLD-1", "the tenant already used this id")
    report = run(data, tmp_path, full_mapping(tmp_path))
    assert statuses(report) == {
        "OLD-1": "QUARANTINED_CONFLICT",
        "OLD-2": "QUARANTINED_INVALID",
        "GHOST": "QUARANTINED_ORPHAN",
        "factory-1": "MIGRATED",
    }
    assert [r[1] for r in table(partition(data, "acme"), "sessions")] == [
        "the tenant already used this id"
    ]
    assert (
        table(partition(data, "globex"), "sessions") == []
        if partition(data, "globex").exists()
        else True
    )
    assert len(table(data / "industrial_governance.db", "sessions")) == 2


@pytest.mark.parametrize(
    "content",
    [
        {"format": "other"},
        {"format": lm.MAPPING_FORMAT, "sessions": {"OLD-1": "NOT A TENANT"}},
        {"format": lm.MAPPING_FORMAT, "default_tenant": "acme"},
    ],
    ids=["format", "bad_tenant", "default_tenant_is_not_a_thing"],
)
def test_an_unsafe_mapping_is_refused(data: Path, tmp_path: Path, content: Any) -> None:
    file = tmp_path / "bad.json"
    file.write_text(json.dumps(content), "utf-8")
    with pytest.raises(lm.MigrationError, match="BAD_MAPPING"):
        run(data, tmp_path, file)


def test_a_typo_in_the_mapping_stops_the_run(data: Path, tmp_path: Path) -> None:
    with pytest.raises(lm.MigrationError, match="UNKNOWN_IN_MAPPING"):
        run(data, tmp_path, mapping(tmp_path, sessions={"OLD-9": "acme"}))
    assert not list(data.glob("*.tenant-*"))


def test_the_command_line_reports_a_dry_run(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert lm.main(["inventory", "--data-dir", str(data)]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert {i["status"] for i in listed} == {"QUARANTINED_UNMAPPED"}
