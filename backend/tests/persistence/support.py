"""Shared helpers: governed sessions on real SQLite files with the real solver. SYNTHETIC data."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from qorvexa.industrial.formulation import ActorKind
from qorvexa.industrial.governance import GovernedSessions, Principal, Role, SqliteStore
from qorvexa.solver_fabric import LPOrchestrator
from qorvexa.solver_fabric.highs_adapter import HighsAdapter
from tests.test_unit_aware_formulation import strict

FACTS = strict()  # SYNTHETIC, unit-complete product mix; optimum 2600


def planner(tenant: str, name: str = "pat") -> Principal:
    return Principal(name, ActorKind.HUMAN, frozenset({Role.PLANNER}), tenant_id=tenant)


def approver(tenant: str, name: str = "ari") -> Principal:
    return Principal(name, ActorKind.HUMAN, frozenset({Role.APPROVER}), tenant_id=tenant)


def governed(path: Path, **options: object) -> GovernedSessions:
    return GovernedSessions(
        SqliteStore(path, **options),  # type: ignore[arg-type]
        LPOrchestrator(HighsAdapter()),
    )


def ready(sessions: GovernedSessions, who: Principal, sid: str) -> None:
    sessions.create(who, sid, "[SYNTHETIC] persistence test")
    for key, value in FACTS.items():
        sessions.assert_fact(who, sid, key, value)


def table(path: Path, name: str) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute(f"SELECT * FROM {name} ORDER BY rowid").fetchall()  # noqa: S608


def snapshot(path: Path) -> dict[str, list[tuple[object, ...]]]:
    names = ("sessions", "ledger_entries", "briefs", "decisions", "executions", "outcomes")
    found = {n: table(path, n) for n in (*names, "outbox", "idempotency", "understanding")}
    return found
