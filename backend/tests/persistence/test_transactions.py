"""Atomicity under injected failure, concurrency, idempotency and process crashes."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
from pathlib import Path
from typing import Any

import pytest

from qorvexa.industrial.governance import GovernedSessions, Verdict
from qorvexa.industrial.governance.store import GovernanceUnit, SqliteStore, StoreError
from qorvexa.persistence.schema import Migration, SchemaError, migrate
from qorvexa.persistence.sqlite import DatabaseBusyError, connect, contention, transaction
from tests.persistence.support import approver, governed, planner, ready, snapshot, table

TENANT = "acme"
KEY = ("retry-key-0001", "a" * 64)


class InjectedError(RuntimeError):
    pass


def break_at(monkeypatch: pytest.MonkeyPatch, step: str) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise InjectedError(step)

    monkeypatch.setattr(GovernanceUnit, step, broken)


def decided(tmp_path: Path) -> tuple[GovernedSessions, Any, Any]:
    sessions = governed(tmp_path / "g.db")
    who = planner(TENANT)
    ready(sessions, who, "S1")
    brief = sessions.run_decision(who, "S1", [])
    return sessions, who, brief


def review(sessions: GovernedSessions, brief: Any, **extra: Any) -> Any:
    return sessions.decide_on(
        approver(TENANT),
        "S1",
        brief.brief_sha256,
        Verdict.REJECTED,
        None,
        frozenset(),
        "SYNTHETIC rejection for a test",
        **extra,
    )


def partition(sessions: GovernedSessions) -> Path:
    return sessions.store.scoped(TENANT).path


@pytest.mark.parametrize("step", ["save_brief", "save_executions", "emit", "remember"])
def test_a_solve_that_fails_at_any_write_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    sessions = governed(tmp_path / "g.db")
    who = planner(TENANT)
    ready(sessions, who, "S1")
    before = snapshot(partition(sessions))
    break_at(monkeypatch, step)
    with pytest.raises(InjectedError):
        sessions.run_decision(who, "S1", [], idempotency=KEY)
    assert snapshot(partition(sessions)) == before
    monkeypatch.undo()
    assert sessions.run_decision(who, "S1", [], idempotency=KEY)  # the retry works


@pytest.mark.parametrize("step", ["save_history", "emit", "remember"])
def test_a_review_that_fails_at_any_write_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    sessions, _, brief = decided(tmp_path)
    before = snapshot(partition(sessions))
    break_at(monkeypatch, step)
    with pytest.raises(InjectedError):
        review(sessions, brief, idempotency=KEY)
    assert snapshot(partition(sessions)) == before


@pytest.mark.parametrize("step", ["append_outcome", "emit", "remember"])
def test_an_outcome_that_fails_at_any_write_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    sessions, who, brief = decided(tmp_path)
    record = review(sessions, brief)
    before = snapshot(partition(sessions))
    break_at(monkeypatch, step)
    with pytest.raises(InjectedError):
        sessions.record_outcome(
            who,
            "S1",
            decision_record_sha256=record.record_sha256,
            summary="SYNTHETIC",
            observed_objective=None,
            data_classification="synthetic",
            idempotency=KEY,
        )
    assert snapshot(partition(sessions)) == before


@pytest.mark.parametrize("step", ["save_ledger", "save_understanding", "emit"])
def test_proposals_and_their_analysis_are_all_or_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    sessions = governed(tmp_path / "g.db")
    who = planner(TENANT)
    sessions.create(who, "S1", "atomic proposals")
    before = snapshot(partition(sessions))
    break_at(monkeypatch, step)
    with pytest.raises(InjectedError):
        sessions.append_proposals(
            who, "S1", lambda led: (led, None), understanding=("f1", lambda _: "{}")
        )
    assert snapshot(partition(sessions)) == before


@pytest.mark.parametrize("step", ["create_session", "emit", "remember"])
def test_a_failed_create_can_be_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    sessions = governed(tmp_path / "g.db")
    break_at(monkeypatch, step)
    with pytest.raises(InjectedError):
        sessions.create(planner(TENANT), "S1", "t", idempotency=KEY)
    monkeypatch.undo()
    sessions.create(planner(TENANT), "S1", "t", idempotency=KEY)
    assert len(table(partition(sessions), "sessions")) == 1


def test_every_change_commits_with_exactly_one_audit_event(tmp_path: Path) -> None:
    sessions, who, brief = decided(tmp_path)
    record = review(sessions, brief)
    sessions.record_outcome(
        who,
        "S1",
        decision_record_sha256=record.record_sha256,
        summary="SYNTHETIC",
        observed_objective="2600",
        data_classification="synthetic",
    )
    events = table(partition(sessions), "outbox")
    facts = len(table(partition(sessions), "ledger_entries"))
    assert len(events) == 1 + facts + 3  # create, each fact, solve, review, outcome


def test_concurrent_writers_never_lose_or_duplicate_a_ledger_entry(tmp_path: Path) -> None:
    sessions = governed(tmp_path / "g.db")
    who = planner(TENANT)
    sessions.create(who, "S1", "race")
    errors: list[BaseException] = []

    def write(n: int) -> None:
        for _ in range(60):
            try:
                sessions.assert_fact(who, "S1", f"product:P{n}:name", f"name {n}")
                return
            except StoreError as exc:
                if exc.code != "STALE_HEAD":  # optimistic conflict: read again and retry
                    errors.append(exc)
                    return
            except BaseException as exc:
                errors.append(exc)
                return
        errors.append(RuntimeError(f"writer {n} never succeeded"))

    threads = [threading.Thread(target=write, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert not errors, errors[:3]
    ledger = sessions.store.scoped(TENANT).load_ledger("S1")  # verifies the whole hash chain
    assert len(ledger.entries) == 8
    assert len(table(partition(sessions), "outbox")) == 1 + 8


def test_readers_are_not_blocked_by_an_open_write(tmp_path: Path) -> None:
    sessions = governed(tmp_path / "g.db")
    who = planner(TENANT)
    sessions.create(who, "S1", "wal")
    with sessions.store.scoped(TENANT).unit_of_work() as unit:
        unit.create_session("S2", "uncommitted", "x", "2026-01-01T00:00:00+00:00")
        assert [row[0] for row in sessions.list_sessions(planner_viewer())] == ["S1"]


def planner_viewer() -> Any:
    from qorvexa.industrial.formulation import ActorKind
    from qorvexa.industrial.governance import Principal, Role

    return Principal("v", ActorKind.HUMAN, frozenset({Role.VIEWER}), tenant_id=TENANT)


def test_a_lock_timeout_is_reported_counted_and_writes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "g.db"
    store = SqliteStore(path, busy_timeout_ms=200)
    holder = connect(path)
    holder.execute("BEGIN IMMEDIATE")
    failures = contention.snapshot().busy_failures
    try:
        with pytest.raises(DatabaseBusyError):
            store.create_session("S1", "t", "p", "2026-01-01T00:00:00+00:00")
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert contention.snapshot().busy_failures == failures + 1
    assert table(path, "sessions") == []


def test_connections_use_wal_full_sync_and_the_configured_timeout(tmp_path: Path) -> None:
    connection = connect(tmp_path / "x.db")
    try:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert connection.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 10_000
    finally:
        connection.close()


def test_a_killed_process_keeps_committed_work_and_drops_the_open_transaction(
    tmp_path: Path,
) -> None:
    path = tmp_path / "crash.db"
    SqliteStore(path)
    script = textwrap.dedent(
        f"""
        import os
        from qorvexa.industrial.governance.store import SqliteStore
        store = SqliteStore({str(path)!r})
        store.create_session("COMMITTED", "t", "p", "2026-01-01T00:00:00+00:00")
        with store.unit_of_work() as unit:
            unit.create_session("HALF-DONE", "t", "p", "2026-01-01T00:00:00+00:00")
            os._exit(17)  # the process dies inside the transaction
        """
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    done = subprocess.run(  # noqa: S603 - fixed interpreter and generated test code
        [sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 17, done.stderr[-800:]
    assert [row[0] for row in table(path, "sessions")] == ["COMMITTED"]


def test_the_same_request_is_applied_once(tmp_path: Path) -> None:
    sessions, _, brief = decided(tmp_path)
    first = review(sessions, brief, idempotency=KEY)
    with pytest.raises(StoreError, match=r"DUPLICATE_REQUEST|STALE_HEAD"):
        review(sessions, brief, idempotency=KEY)
    assert len(table(partition(sessions), "decisions")) == 1
    stored = sessions.replay(approver(TENANT), "S1", "decide-on", *KEY)
    assert stored is not None and first.record_sha256 in stored
    with pytest.raises(StoreError, match="IDEMPOTENCY_KEY_REUSED"):
        sessions.replay(approver(TENANT), "S1", "decide-on", KEY[0], "b" * 64)


# ------------------------------------------------------------------ schema versions
V1 = Migration(1, ("CREATE TABLE IF NOT EXISTS thing(id TEXT PRIMARY KEY)",))
V2 = Migration(2, ("ALTER TABLE thing ADD COLUMN note TEXT",))


def test_migrations_apply_once_and_keep_rows(tmp_path: Path) -> None:
    path = tmp_path / "s.db"
    assert migrate(path, "demo", (V1,)) == 1
    with transaction(path) as connection:
        connection.execute("INSERT INTO thing(id) VALUES('keep')")
    assert migrate(path, "demo", (V1, V2)) == 2
    assert migrate(path, "demo", (V1, V2)) == 2
    assert table(path, "thing") == [("keep", None)]


def test_a_failing_migration_changes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "s.db"
    migrate(path, "demo", (V1,))
    bad = Migration(2, ("ALTER TABLE thing ADD COLUMN a TEXT", "THIS IS NOT SQL"))
    with pytest.raises(Exception, match="syntax"):
        migrate(path, "demo", (V1, bad))
    assert [r[1] for r in table(path, "schema_migrations")] == [1]
    assert migrate(path, "demo", (V1, V2)) == 2


@pytest.mark.parametrize(
    ("migrations", "code"),
    [
        ((V1,), "SCHEMA_TOO_NEW"),
        ((Migration(1, ("CREATE TABLE other(x)",)), V2), "SCHEMA_DRIFT"),
    ],
)
def test_an_unknown_or_altered_schema_is_refused(
    tmp_path: Path, migrations: tuple[Migration, ...], code: str
) -> None:
    path = tmp_path / "s.db"
    migrate(path, "demo", (V1, V2))
    with pytest.raises(SchemaError, match=code):
        migrate(path, "demo", migrations)


# ------------------------------------------------------------------ tenant isolation in storage
def test_no_store_operation_reaches_another_tenants_partition(tmp_path: Path) -> None:
    sessions, _, brief = decided(tmp_path)
    rival, rival_boss = planner("rival"), approver("rival")
    attempts: list[Any] = [
        lambda: sessions.state(rival, "S1"),
        lambda: sessions.assert_fact(rival, "S1", "problem:title", "stolen"),
        lambda: sessions.run_decision(rival, "S1", []),
        lambda: sessions.latest_brief(rival, "S1"),
        lambda: sessions.understanding_of(rival, "S1"),
        lambda: sessions.history("S1", rival),
        lambda: sessions.replay(rival_boss, "S1", "decide-on", *KEY),
        lambda: sessions.decide_on(
            rival_boss, "S1", brief.brief_sha256, Verdict.REJECTED, None, frozenset(), "x" * 20
        ),
    ]
    before = snapshot(partition(sessions))
    for attempt in attempts:
        with pytest.raises(StoreError, match="UNKNOWN_SESSION"):
            attempt()
    assert snapshot(partition(sessions)) == before
    assert sessions.list_sessions(planner_viewer())[0][0] == "S1"
    assert sessions.store.scoped("rival").list_sessions() == []
    assert sessions.store.list_sessions() == []  # nothing leaks into the unscoped file
