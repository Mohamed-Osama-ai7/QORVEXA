"""Explicit, ordered, checksummed schema versions per component in each database file.

A migration runs once, inside one transaction with the record that it ran. A database written by a
newer build, or whose applied migration differs from this build's, is refused: guessing at an
unknown schema is how data gets damaged. Migrations only ever add; none drops or rewrites rows.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from qorvexa.persistence.sqlite import DEFAULT_BUSY_TIMEOUT_MS, connect, transaction

_TABLE = (
    "CREATE TABLE IF NOT EXISTS schema_migrations(component TEXT NOT NULL, "
    "version INTEGER NOT NULL, checksum TEXT NOT NULL, applied_at TEXT NOT NULL, "
    "PRIMARY KEY(component, version))"
)


class SchemaError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Migration:
    version: int
    statements: tuple[str, ...]

    @property
    def checksum(self) -> str:
        text = "\n".join(" ".join(s.split()) for s in self.statements)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()


def utc_timestamp() -> str:
    """The one timestamp format written by persistence code: UTC, ISO 8601, explicit offset."""
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _applied(path: str | Path, component: str, busy_timeout_ms: int) -> dict[int, str]:
    with closing(connect(path, busy_timeout_ms=busy_timeout_ms)) as connection:
        if (
            connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            is None
        ):
            return {}
        rows = connection.execute(
            "SELECT version, checksum FROM schema_migrations WHERE component=?", (component,)
        ).fetchall()
    return {int(version): str(checksum) for version, checksum in rows}


def _check(component: str, applied: dict[int, str], known: dict[int, Migration]) -> None:
    for version, checksum in applied.items():
        if version not in known:
            raise SchemaError(
                "SCHEMA_TOO_NEW", f"{component} version {version} is unknown to this build"
            )
        if checksum != known[version].checksum:
            raise SchemaError(
                "SCHEMA_DRIFT", f"{component} version {version} differs from this build"
            )


def migrate(
    path: str | Path,
    component: str,
    migrations: Sequence[Migration],
    *,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
) -> int:
    """Bring ``component`` in ``path`` to the newest version. Safe to call repeatedly."""
    known = {m.version: m for m in migrations}
    if sorted(known) != list(range(1, len(migrations) + 1)):
        raise ValueError("migration versions must be 1..n")
    applied = _applied(path, component, busy_timeout_ms)
    _check(component, applied, known)
    if len(applied) == len(known):
        return len(known)
    with transaction(path, busy_timeout_ms=busy_timeout_ms) as connection:
        connection.execute(_TABLE)
        done = {
            int(v)
            for (v,) in connection.execute(
                "SELECT version FROM schema_migrations WHERE component=?", (component,)
            )
        }
        for version in sorted(known):
            if version in done:
                continue
            for statement in known[version].statements:
                connection.execute(statement)
            connection.execute(
                "INSERT INTO schema_migrations VALUES(?,?,?,?)",
                (component, version, known[version].checksum, utc_timestamp()),
            )
    return len(known)


def versions(path: str | Path) -> dict[str, int]:
    """Component -> newest applied version in this file (read only)."""
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    import sqlite3

    with closing(sqlite3.connect(uri, uri=True)) as connection:
        if (
            connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            is None
        ):
            return {}
        return {
            str(c): int(v)
            for c, v in connection.execute(
                "SELECT component, MAX(version) FROM schema_migrations GROUP BY component"
            )
        }
