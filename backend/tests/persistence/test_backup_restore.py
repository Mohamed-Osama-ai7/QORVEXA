"""Backups must be consistent, verifiable, restorable, and must never overwrite anything."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

import pytest

from qorvexa.industrial.governance.store import SqliteStore, StoreError
from qorvexa.persistence import backup
from qorvexa.persistence.sqlite import integrity_errors
from tests.persistence.support import governed, planner, ready, snapshot


@pytest.fixture
def data(tmp_path: Path) -> Path:
    directory = tmp_path / "data"
    directory.mkdir()
    sessions = governed(directory / "industrial_governance.db")
    ready(sessions, planner("acme"), "S1")
    sessions.run_decision(planner("acme"), "S1", [])
    return directory


def tenant_file(directory: Path) -> Path:
    return SqliteStore(directory / "industrial_governance.db").scoped("acme").path


def test_a_restore_reproduces_every_row_and_stays_usable(data: Path, tmp_path: Path) -> None:
    original = snapshot(tenant_file(data))
    manifest = backup.create(data, tmp_path / "b1")
    assert {d["name"] for d in manifest["databases"]} == {p.name for p in backup.databases(data)}
    assert backup.verify(tmp_path / "b1").ok
    status = backup.read_status(data)
    assert status is not None and status["verified"] is True
    backup.restore(tmp_path / "b1", tmp_path / "restored")
    assert snapshot(tenant_file(tmp_path / "restored")) == original
    sessions = governed(tmp_path / "restored" / "industrial_governance.db")
    assert sessions.latest_brief(planner("acme"), "S1").brief_sha256
    sessions.assert_fact(planner("acme"), "S1", "problem:title", "writable after restore")


def test_nothing_is_ever_overwritten(data: Path, tmp_path: Path) -> None:
    backup.create(data, tmp_path / "b1")
    with pytest.raises(backup.BackupError, match="TARGET_NOT_EMPTY"):
        backup.create(data, tmp_path / "b1")
    before = tenant_file(data).read_bytes()
    with pytest.raises(backup.BackupError, match="TARGET_NOT_EMPTY"):
        backup.restore(tmp_path / "b1", data)
    assert tenant_file(data).read_bytes() == before


@pytest.mark.parametrize("damage", ["flip_byte", "truncate", "delete", "extra", "manifest"])
def test_any_damage_to_a_backup_is_detected_and_blocks_restore(
    data: Path, tmp_path: Path, damage: str
) -> None:
    out = tmp_path / "b1"
    manifest = backup.create(data, out)
    target = out / max(manifest["databases"], key=lambda d: d["bytes"])["name"]
    if damage == "flip_byte":
        raw = bytearray(target.read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        target.write_bytes(raw)
    elif damage == "truncate":
        target.write_bytes(target.read_bytes()[:4096])
    elif damage == "delete":
        target.unlink()
    elif damage == "extra":
        (out / "smuggled.db").write_bytes(b"x")
    else:
        listed = json.loads((out / backup.MANIFEST).read_text("utf-8"))
        listed["databases"][0]["name"] = "../escape.db"
        (out / backup.MANIFEST).write_text(json.dumps(listed), "utf-8")
    if damage == "manifest":
        with pytest.raises(backup.BackupError, match="BAD_MANIFEST"):
            backup.verify(out)
    else:
        assert not backup.verify(out).ok
    with pytest.raises(backup.BackupError):
        backup.restore(out, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()


def test_a_backup_taken_during_writes_is_internally_consistent(data: Path, tmp_path: Path) -> None:
    sessions = governed(data / "industrial_governance.db")
    stop = threading.Event()
    errors: list[BaseException] = []

    def keep_writing() -> None:
        n = 0
        while not stop.is_set():
            try:
                sessions.assert_fact(planner("acme"), "S1", "problem:title", f"v{n}")
                n += 1
            except StoreError:
                continue
            except BaseException as exc:
                errors.append(exc)
                return

    writer = threading.Thread(target=keep_writing)
    writer.start()
    try:
        backup.create(data, tmp_path / "live", record_status=False)
    finally:
        stop.set()
        writer.join(60)
    assert not errors and backup.verify(tmp_path / "live").ok
    copy = governed(tmp_path / "live" / "industrial_governance.db")
    ledger = copy.store.scoped("acme").load_ledger("S1")  # hash chain verifies
    # each ledger change has its audit event in the same snapshot
    with closing(sqlite3.connect(tenant_file(tmp_path / "live"))) as c:
        actions = [json.loads(r[0])["action"] for r in c.execute("SELECT payload FROM outbox")]
    assert actions.count("planning.fact_asserted") == len(ledger.entries)


def test_corruption_of_a_live_database_is_detected(data: Path) -> None:
    path = tenant_file(data)
    with closing(sqlite3.connect(path)) as c:
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    raw = bytearray(path.read_bytes())
    for offset in range(4096, len(raw), 997):
        raw[offset] ^= 0xFF
    path.write_bytes(raw)
    assert integrity_errors(path)


def test_the_command_line_round_trip(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "cli"
    assert backup.main(["create", "--data-dir", str(data), "--out", str(out)]) == 0
    assert backup.main(["verify", "--backup", str(out)]) == 0
    assert backup.main(["restore", "--backup", str(out), "--into", str(tmp_path / "r")]) == 0
    assert backup.main(["restore", "--backup", str(out), "--into", str(tmp_path / "r")]) == 2
    capsys.readouterr()
