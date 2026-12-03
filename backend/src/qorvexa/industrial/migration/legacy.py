"""Versioned, repeatable migration of the pre-tenancy (unscoped) stores into tenant partitions.

Ownership is **only** what a human wrote in the mapping file. Nothing is inferred, not from who
created a record, a factory's name, or there being a single tenant. Anything unmapped, damaged,
conflicting or orphaned is quarantined: reported with its reason and left where it is.

An ``understanding`` analysis belongs to its session and moves with it, but only if the mapping
does not give its factory to a different tenant. Every analysis row that a run does not place in a
tenant is also copied, with its provenance, into the ``quarantine`` table of the migration ledger,
which no tenant or API route reads, and every run accounts for every analysis row in the legacy
file. That table holds factory text of undecided ownership: protect the ledger like the legacy
data.

The legacy files are opened read-only and never changed. ``apply`` first takes a verified backup,
then copies one unit (a planning session, or one factory's ontology or terminology) per
transaction, byte for byte, and checks the copy before committing it. ``rollback`` removes only
copies that a given run made and that nobody has changed since. Re-running is safe at every point,
including after a crash.

Mapping file::

    {"format": "qorvexa-legacy-mapping/1",
     "sessions": {"<session id>": "<tenant id>"},
     "ontology_factories": {"<factory id>": "<tenant id>"},
     "terminology_factories": {"<factory id>": "<tenant id>"}}

    python -m qorvexa.industrial.migration.legacy inventory --data-dir DIR
    python -m qorvexa.industrial.migration.legacy plan      --data-dir DIR --mapping FILE
    python -m qorvexa.industrial.migration.legacy apply     --data-dir DIR --mapping FILE \\
        --backup-dir NEW_DIR --operator NAME
    python -m qorvexa.industrial.migration.legacy rollback  --data-dir DIR \\
        --run-id ID --operator NAME
    python -m qorvexa.industrial.migration.legacy status    --data-dir DIR
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from qorvexa.config import IDENTIFIER
from qorvexa.industrial.formulation import Entry, Ledger
from qorvexa.industrial.governance.decisions import DecisionHistory, DecisionRecord
from qorvexa.industrial.governance.store import SqliteStore
from qorvexa.industrial.ontology.model import Event
from qorvexa.industrial.ontology.store import SqliteOntologyStore
from qorvexa.industrial.ontology.understanding_record import UnderstandingRecord
from qorvexa.industrial.tenancy import tenant_database
from qorvexa.industrial.understanding.terminology import SqliteTerminologyStore, TermEntry
from qorvexa.persistence import backup, outbox
from qorvexa.persistence.schema import Migration, migrate, utc_timestamp
from qorvexa.persistence.sqlite import transaction

MAPPING_FORMAT: Final = "qorvexa-legacy-mapping/1"
LEDGER_DB: Final = "migration_ledger.db"

_LEDGER = (
    Migration(
        1,
        (
            "CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, "
            "finished_at TEXT, status TEXT NOT NULL, operator TEXT NOT NULL, "
            "mapping_sha256 TEXT NOT NULL, backup_dir TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS items(run_id TEXT NOT NULL, kind TEXT NOT NULL, "
            "item_id TEXT NOT NULL, tenant_id TEXT, status TEXT NOT NULL, digest TEXT, "
            "detail TEXT NOT NULL, source_file TEXT, updated_at TEXT NOT NULL, "
            "PRIMARY KEY(run_id, kind, item_id))",
        ),
    ),
    Migration(
        2,
        (
            "CREATE TABLE IF NOT EXISTS quarantine(run_id TEXT NOT NULL, "
            "source_file TEXT NOT NULL, source_table TEXT NOT NULL, "
            "source_rowid INTEGER NOT NULL, session_id TEXT NOT NULL, "
            "factory_id TEXT NOT NULL, body TEXT NOT NULL, updated_at TEXT NOT NULL, "
            "body_sha256 TEXT NOT NULL, tenant_id TEXT, status TEXT NOT NULL, "
            "reason TEXT NOT NULL, quarantined_at TEXT NOT NULL, "
            "PRIMARY KEY(run_id, source_file, source_table, source_rowid))",
            "CREATE TABLE IF NOT EXISTS accounting(run_id TEXT PRIMARY KEY, counts TEXT NOT NULL)",
        ),
    ),
)
_ANALYSES: Final = "understanding"


class MigrationError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class Kind(StrEnum):
    SESSION = "session"
    ONTOLOGY = "ontology_factory"
    TERMINOLOGY = "terminology_factory"


class Status(StrEnum):
    READY = "READY"  # mapped, valid, not yet in the target
    ALREADY_MIGRATED = "ALREADY_MIGRATED"  # the target holds exactly these rows
    UNMAPPED = "QUARANTINED_UNMAPPED"
    INVALID = "QUARANTINED_INVALID"
    CONFLICT = "QUARANTINED_CONFLICT"  # the target holds different data under this id
    ORPHAN = "QUARANTINED_ORPHAN"
    PENDING = "PENDING"  # recorded before copying, so a crash can be resolved
    MIGRATED = "MIGRATED"
    ROLLED_BACK = "ROLLED_BACK"
    ROLLBACK_BLOCKED = "ROLLBACK_BLOCKED"  # changed after migration: never deleted


@dataclass(frozen=True)
class _Source:
    kind: Kind
    filename: str
    tables: tuple[tuple[str, str], ...]  # (table, column that identifies the unit)


SOURCES: Final = (
    _Source(
        Kind.SESSION,
        "industrial_governance.db",
        (
            ("sessions", "id"),
            ("ledger_entries", "session_id"),
            ("briefs", "session_id"),
            ("decisions", "session_id"),
            ("executions", "session_id"),
            ("outcomes", "session_id"),
            (_ANALYSES, "session_id"),
        ),
    ),
    _Source(Kind.ONTOLOGY, "industrial_ontology.db", (("ontology_events", "factory_id"),)),
    _Source(Kind.TERMINOLOGY, "industrial_terminology.db", (("term_versions", "factory_id"),)),
)


@dataclass(frozen=True)
class Item:
    kind: str
    item_id: str
    tenant_id: str | None
    status: str
    detail: str
    digest: str | None
    rows: int


Rows = dict[str, list[tuple[Any, ...]]]


@contextmanager
def _read_only(path: Path) -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        yield connection


def _tables(c: sqlite3.Connection) -> set[str]:
    return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _rows(c: sqlite3.Connection, source: _Source, item_id: str) -> Rows:
    present = _tables(c)
    found: Rows = {}
    for table, column in source.tables:
        if table in present:
            # table and column names are the constants above, never data
            query = f"SELECT * FROM {table} WHERE {column}=? ORDER BY rowid"  # noqa: S608
            rows = c.execute(query, (item_id,)).fetchall()
            if rows:
                found[table] = [tuple(r) for r in rows]
    return found


def _digest(rows: Rows) -> str:
    canonical = {t: sorted(json.dumps(list(r), default=str) for r in rs) for t, rs in rows.items()}
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode("utf-8")).hexdigest()


def _ids(c: sqlite3.Connection, source: _Source) -> tuple[list[str], list[str]]:
    """(unit ids, orphaned child ids that have no owning record)."""
    present = _tables(c)
    seen: dict[str, set[str]] = {}
    for table, column in source.tables:
        if table in present:
            query = f"SELECT DISTINCT {column} FROM {table}"  # noqa: S608 - constants
            seen[table] = {str(r[0]) for r in c.execute(query)}
    if source.kind is Kind.SESSION:
        owners = seen.get("sessions", set())
        orphans = set().union(*seen.values()) - owners if seen else set()
        return sorted(owners), sorted(orphans)
    return sorted(set().union(*seen.values()) if seen else set()), []


def _validate(kind: Kind, item_id: str, rows: Rows) -> None:
    """The domain's own integrity rules; raises when a unit is damaged."""
    if kind is Kind.SESSION:
        entries = sorted(rows.get("ledger_entries", []), key=lambda r: r[1])
        Ledger(tuple(Entry.model_validate_json(r[2]) for r in entries)).verify()
        decisions = sorted(rows.get("decisions", []), key=lambda r: r[1])
        history = DecisionHistory(
            tuple(DecisionRecord.model_validate_json(r[2]) for r in decisions)
        )
        history.verify()
        if any(r.session_id != item_id for r in history.records):
            raise ValueError("a decision belongs to another session")
        for session_id, factory_id, body, _updated_at in rows.get(_ANALYSES, []):
            analysis = UnderstandingRecord.model_validate_json(body)
            if session_id != item_id or analysis.factory_id != factory_id:
                raise ValueError("an analysis does not match its key")
            if any(d.factory_id != factory_id for d in analysis.documents):
                raise ValueError("an analysis holds another factory's document")
    elif kind is Kind.ONTOLOGY:
        events = sorted(rows["ontology_events"], key=lambda r: r[1])
        for position, (factory, seq, sha, body) in enumerate(events, start=1):
            event = Event.model_validate_json(body)
            if (event.factory_id, event.seq, event.sha) != (factory, seq, sha) or seq != position:
                raise ValueError("ontology event does not match its key or the sequence has a gap")
    else:
        for factory, term_id, version, body in rows["term_versions"]:
            entry = TermEntry.model_validate_json(body)
            if (entry.factory_id, entry.term_id, entry.version) != (factory, term_id, version):
                raise ValueError("terminology row does not match its key")


def load_mapping(path: Path) -> tuple[dict[Kind, dict[str, str]], str]:
    try:
        raw = path.read_bytes()
        value = json.loads(raw)
        if value["format"] != MAPPING_FORMAT:
            raise ValueError("unsupported format")
        allowed = {"format", "sessions", "ontology_factories", "terminology_factories"}
        if set(value) - allowed:
            raise ValueError("unknown keys")
        mapping = {
            Kind.SESSION: dict(value.get("sessions", {})),
            Kind.ONTOLOGY: dict(value.get("ontology_factories", {})),
            Kind.TERMINOLOGY: dict(value.get("terminology_factories", {})),
        }
        for units in mapping.values():
            for tenant in units.values():
                if not isinstance(tenant, str) or not IDENTIFIER.match(tenant):
                    raise ValueError("invalid tenant id")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise MigrationError("BAD_MAPPING", str(exc)) from exc
    return mapping, hashlib.sha256(raw).hexdigest()


def _claimed_elsewhere(mapping: dict[Kind, dict[str, str]], rows: Rows, tenant: str) -> list[str]:
    """Factories of this session's analyses that the mapping gives to someone else."""
    return sorted(
        {
            str(row[1])
            for row in rows.get(_ANALYSES, [])
            for kind in (Kind.ONTOLOGY, Kind.TERMINOLOGY)
            if mapping.get(kind, {}).get(str(row[1]), tenant) != tenant
        }
    )


def _analyses(data_dir: Path) -> list[tuple[int, str, str, str, str]]:
    """(rowid, session, factory, body, updated_at) of every legacy analysis. Reads only."""
    path = data_dir / "industrial_governance.db"
    if not path.is_file():
        return []
    with _read_only(path) as c:
        if _ANALYSES not in _tables(c):
            return []
        return c.execute(
            "SELECT rowid, session_id, factory_id, body, updated_at FROM understanding "
            "ORDER BY rowid"
        ).fetchall()


def _in_tenant(data_dir: Path, tenant: str, row: Sequence[Any]) -> bool:
    """Whether the tenant's partition holds exactly this analysis row."""
    path = _target_file(data_dir, _source(Kind.SESSION), tenant)
    if not path.is_file():
        return False
    query = (
        "SELECT 1 FROM understanding "
        "WHERE session_id=? AND factory_id=? AND body=? AND updated_at=?"
    )
    with _read_only(path) as c:
        return c.execute(query, tuple(row)).fetchone() is not None


def _account_for_analyses(data_dir: Path, run_id: str) -> dict[str, int]:
    """Place every legacy analysis row: confirmed in its tenant, or copied into quarantine.

    "unaccounted" counts rows the run reported as placed that are not in the tenant (for example
    written to the legacy store while the run was in progress). They are quarantined too."""
    found = _analyses(data_dir)
    names = ("source_rows", "migrated", "already_present", "quarantined", "unaccounted")
    counts = dict.fromkeys(names, 0)
    with transaction(data_dir / LEDGER_DB) as c:
        outcomes = {
            str(item_id): (tenant, str(status), str(detail))
            for item_id, tenant, status, detail in c.execute(
                "SELECT item_id, tenant_id, status, detail FROM items WHERE run_id=? AND kind=?",
                (run_id, Kind.SESSION),
            )
        }
        for rowid, session_id, factory_id, body, updated_at in found:
            counts["source_rows"] += 1
            tenant, status, detail = outcomes.get(
                str(session_id),
                (None, "QUARANTINED_UNPLANNED", "appeared after the run was planned"),
            )
            if status in (Status.MIGRATED, Status.ALREADY_MIGRATED):
                row = (session_id, factory_id, body, updated_at)
                if _in_tenant(data_dir, str(tenant), row):
                    key = "migrated" if status == Status.MIGRATED else "already_present"
                    counts[key] += 1
                    continue
                counts["unaccounted"] += 1
                status = "QUARANTINED_NOT_IN_TENANT"
                detail = "reported as placed but not found in the tenant"
            counts["quarantined"] += 1
            c.execute(
                "INSERT OR REPLACE INTO quarantine VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    "industrial_governance.db",
                    _ANALYSES,
                    rowid,
                    session_id,
                    factory_id,
                    body,
                    updated_at,
                    hashlib.sha256(str(body).encode("utf-8")).hexdigest(),
                    tenant,
                    status,
                    detail,
                    utc_timestamp(),
                ),
            )
        c.execute("INSERT OR REPLACE INTO accounting VALUES(?,?)", (run_id, json.dumps(counts)))
    return counts


def _target_file(data_dir: Path, source: _Source, tenant: str) -> Path:
    return tenant_database(data_dir / source.filename, tenant)


def plan(data_dir: Path, mapping: dict[Kind, dict[str, str]]) -> list[Item]:
    """Dry run: what ``apply`` would do. Writes nothing anywhere."""
    items: list[Item] = []
    for source in SOURCES:
        wanted = mapping.get(source.kind, {})
        path = data_dir / source.filename
        units: list[str] = []
        orphans: list[str] = []
        if path.is_file():
            with _read_only(path) as c:
                units, orphans = _ids(c, source)
        unknown = sorted(set(wanted) - set(units))
        if unknown:  # a typo must never pass silently
            raise MigrationError(
                "UNKNOWN_IN_MAPPING", f"{source.kind}: not in the legacy data: {unknown[:5]}"
            )
        for orphan in orphans:
            with _read_only(path) as c:
                stray = _rows(c, source, orphan)
            count = sum(len(r) for r in stray.values())
            detail = "rows without a session"
            items.append(
                Item(source.kind, orphan, None, Status.ORPHAN, detail, _digest(stray), count)
            )
        for item_id in units:
            with _read_only(path) as c:
                rows = _rows(c, source, item_id)
            count = sum(len(r) for r in rows.values())
            digest, tenant = _digest(rows), wanted.get(item_id)
            try:
                _validate(source.kind, item_id, rows)
            except Exception as exc:  # any failure of the domain's checks: damaged
                detail = f"failed integrity checks: {type(exc).__name__}"
                items.append(
                    Item(source.kind, item_id, tenant, Status.INVALID, detail, digest, count)
                )
                continue
            if tenant is None:
                items.append(
                    Item(
                        source.kind,
                        item_id,
                        None,
                        Status.UNMAPPED,
                        "no owner in the mapping; needs a human decision",
                        digest,
                        count,
                    )
                )
                continue
            claimed = _claimed_elsewhere(mapping, rows, tenant)
            if claimed:
                detail = (
                    "ownership is not safe: the mapping gives the factory of an analysis to "
                    f"another tenant ({', '.join(claimed[:3])})"
                )
                items.append(
                    Item(source.kind, item_id, tenant, Status.CONFLICT, detail, digest, count)
                )
                continue
            status, detail = Status.READY, "will be copied"
            target = _target_file(data_dir, source, tenant)
            if target.is_file():
                with _read_only(target) as c:
                    existing = _rows(c, source, item_id)
                if existing and _digest(existing) == digest:
                    status, detail = Status.ALREADY_MIGRATED, "identical data already present"
                elif existing:
                    status = Status.CONFLICT
                    detail = "the tenant already has different data under this id"
            items.append(Item(source.kind, item_id, tenant, status, detail, digest, count))
    return items


def _ledger(data_dir: Path) -> Path:
    path = data_dir / LEDGER_DB
    migrate(path, "legacy_migration", _LEDGER)
    return path


def _record(ledger: Path, run_id: str, item: Item, status: Status, detail: str = "") -> None:
    with transaction(ledger) as c:
        c.execute(
            "INSERT OR REPLACE INTO items VALUES(?,?,?,?,?,?,?,?,?)",
            (
                run_id,
                item.kind,
                item.item_id,
                item.tenant_id,
                status,
                item.digest,
                detail or item.detail,
                _source(item.kind).filename,
                utc_timestamp(),
            ),
        )


def _source(kind: str) -> _Source:
    return next(s for s in SOURCES if s.kind == kind)


def _open_target(data_dir: Path, source: _Source, tenant: str) -> Path:
    """Create/upgrade the tenant's database with that store's own schema."""
    path = _target_file(data_dir, source, tenant)
    store: Callable[[Path], object] = {
        Kind.SESSION: SqliteStore,
        Kind.ONTOLOGY: SqliteOntologyStore,
        Kind.TERMINOLOGY: SqliteTerminologyStore,
    }[source.kind]
    store(path)
    return path


def _audit_event(
    action: str, tenant: str, item: str, operator: str, run_id: str
) -> outbox.OutboxEvent:
    return outbox.OutboxEvent(
        uuid.uuid4().hex,
        {
            "tenant_id": tenant,
            "actor_id": operator[:128],
            "roles": ["OPERATOR"],
            "action": action,
            "object_id": item[:128],
            "request_id": run_id[:64],
            "occurred_at": utc_timestamp(),
            "details": {"run_id": run_id},
        },
    )


def apply(
    data_dir: Path,
    mapping_file: Path,
    backup_dir: Path,
    operator: str,
    *,
    before_commit: Callable[[Item], None] = lambda item: None,  # test seam: inject failures
) -> dict[str, Any]:
    if not operator.strip():
        raise MigrationError("OPERATOR_REQUIRED", "name the person running the migration")
    mapping, mapping_sha = load_mapping(mapping_file)
    items = plan(data_dir, mapping)
    backup.create(data_dir, backup_dir, record_status=False)
    checked = backup.verify(backup_dir)
    if not checked.ok:
        raise MigrationError("BACKUP_FAILED", "; ".join(checked.problems))
    ledger = _ledger(data_dir)
    run_id = uuid.uuid4().hex
    with transaction(ledger) as c:
        c.execute(
            "INSERT INTO runs VALUES(?,?,?,?,?,?,?)",
            (run_id, utc_timestamp(), None, "RUNNING", operator, mapping_sha, str(backup_dir)),
        )
    failed = 0
    for item in items:
        if item.status != Status.READY:
            _record(ledger, run_id, item, Status(item.status))
            continue
        source, tenant = _source(item.kind), str(item.tenant_id)
        _record(ledger, run_id, item, Status.PENDING)
        try:
            target = _open_target(data_dir, source, tenant)
            with _read_only(data_dir / source.filename) as origin:
                rows = _rows(origin, source, item.item_id)
            if _digest(rows) != item.digest:
                raise MigrationError("SOURCE_CHANGED", "legacy data changed during the run")
            with transaction(target) as c:
                if _rows(c, source, item.item_id):
                    raise MigrationError("TARGET_APPEARED", "data appeared in the target")
                for table, values in rows.items():
                    marks = ",".join("?" * len(values[0]))
                    c.executemany(f"INSERT INTO {table} VALUES({marks})", values)
                if _digest(_rows(c, source, item.item_id)) != item.digest:
                    raise MigrationError("COPY_MISMATCH", "the copy differs from the source")
                if source.kind is Kind.SESSION:
                    outbox.enqueue(
                        c,
                        _audit_event(
                            "planning.legacy_session_migrated",
                            tenant,
                            item.item_id,
                            operator,
                            run_id,
                        ),
                    )
                before_commit(item)
        except Exception as exc:  # this unit rolled back as a whole; the others are unaffected
            failed += 1
            _record(ledger, run_id, item, Status.INVALID, f"not copied: {type(exc).__name__}")
            continue
        _record(ledger, run_id, item, Status.MIGRATED, "copied and verified")
    if _account_for_analyses(data_dir, run_id)["unaccounted"]:
        failed += 1
    with transaction(ledger) as c:
        c.execute(
            "UPDATE runs SET finished_at=?, status=? WHERE run_id=?",
            (utc_timestamp(), "COMPLETED_WITH_FAILURES" if failed else "COMPLETED", run_id),
        )
    return run_report(data_dir, run_id)


_PROVENANCE: Final = (
    "source_file",
    "source_table",
    "source_rowid",
    "session_id",
    "factory_id",
    "body_sha256",
    "tenant_id",
    "status",
    "reason",
    "quarantined_at",
)


def run_report(data_dir: Path, run_id: str) -> dict[str, Any]:
    with _read_only(data_dir / LEDGER_DB) as c:
        run = c.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None:
            raise MigrationError("UNKNOWN_RUN", run_id)
        rows = c.execute(
            "SELECT kind, item_id, tenant_id, status, digest, detail, source_file "
            "FROM items WHERE run_id=? ORDER BY kind, item_id",
            (run_id,),
        ).fetchall()
        kept: list[tuple[Any, ...]] = []
        if "quarantine" in _tables(c):  # a ledger written before version 2 has no such table
            query = f"SELECT {', '.join(_PROVENANCE)} FROM quarantine "  # noqa: S608 - constants
            kept = c.execute(query + "WHERE run_id=? ORDER BY source_rowid", (run_id,)).fetchall()
        accounted = None  # unknown for runs recorded before analyses were accounted for
        if "accounting" in _tables(c):
            stored = c.execute("SELECT counts FROM accounting WHERE run_id=?", (run_id,)).fetchone()
            accounted = None if stored is None else json.loads(stored[0])
    quarantined = [dict(zip(_PROVENANCE, r, strict=True)) for r in kept]  # never the content
    keys = ("kind", "item_id", "tenant_id", "status", "digest", "detail", "source_file")
    items = [dict(zip(keys, r, strict=True)) for r in rows]
    counts: dict[str, int] = {}
    for entry in items:
        counts[str(entry["status"])] = counts.get(str(entry["status"]), 0) + 1
    return {
        "run_id": run_id,
        "started_at": run[1],
        "finished_at": run[2],
        "status": run[3],
        "operator": run[4],
        "mapping_sha256": run[5],
        "backup_dir": run[6],
        "counts": counts,
        "items": items,
        "understanding": accounted,
        "quarantined_rows": quarantined,
    }


def rollback(data_dir: Path, run_id: str, operator: str) -> dict[str, Any]:
    """Remove the copies ``run_id`` made, if unchanged. Legacy files are not involved."""
    if not operator.strip():
        raise MigrationError("OPERATOR_REQUIRED", "name the person running the rollback")
    report = run_report(data_dir, run_id)
    ledger = data_dir / LEDGER_DB
    blocked = 0
    for entry in report["items"]:
        if entry["status"] not in (Status.MIGRATED, Status.PENDING, Status.ROLLBACK_BLOCKED):
            continue
        source, tenant = _source(entry["kind"]), str(entry["tenant_id"])
        item = Item(
            entry["kind"],
            entry["item_id"],
            tenant,
            entry["status"],
            entry["detail"],
            entry["digest"],
            0,
        )
        target = _target_file(data_dir, source, tenant)
        outcome_status, detail = Status.ROLLED_BACK, "removed the copy"
        if target.is_file():
            with transaction(target) as c:
                existing = _rows(c, source, item.item_id)
                if existing and _digest(existing) != item.digest:
                    outcome_status = Status.ROLLBACK_BLOCKED
                    detail = "changed since migration; kept for manual resolution"
                elif existing:
                    for table, column in source.tables:
                        if table in existing:
                            c.execute(
                                f"DELETE FROM {table} WHERE {column}=?",  # noqa: S608
                                (item.item_id,),
                            )
                    if source.kind is Kind.SESSION:
                        outbox.enqueue(
                            c,
                            _audit_event(
                                "planning.legacy_migration_rolled_back",
                                tenant,
                                item.item_id,
                                operator,
                                run_id,
                            ),
                        )
        blocked += outcome_status is Status.ROLLBACK_BLOCKED
        _record(ledger, run_id, item, outcome_status, detail)
    with transaction(ledger) as c:
        c.execute(
            "UPDATE runs SET status=? WHERE run_id=?",
            ("ROLLBACK_PARTIAL" if blocked else "ROLLED_BACK", run_id),
        )
    return run_report(data_dir, run_id)


def status(data_dir: Path) -> dict[str, Any]:
    """Whether unscoped legacy data exists, and what the migration runs did. Reads only."""
    present = False
    for source in SOURCES:
        path = data_dir / source.filename
        if path.is_file():
            try:
                with _read_only(path) as c:
                    units, orphans = _ids(c, source)
                present = present or bool(units or orphans)
            except sqlite3.DatabaseError:
                present = True
    runs: list[dict[str, Any]] = []
    if (data_dir / LEDGER_DB).is_file():
        with _read_only(data_dir / LEDGER_DB) as c:
            ids = [r[0] for r in c.execute("SELECT run_id FROM runs ORDER BY started_at")]
        runs = [
            {
                k: v
                for k, v in run_report(data_dir, i).items()
                if k not in ("items", "quarantined_rows")
            }
            for i in ids
        ]
    return {"legacy_data_present": present, "runs": runs}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="qorvexa.industrial.migration.legacy")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("inventory", "plan", "apply", "rollback", "status"):
        sub = commands.add_parser(name)
        sub.add_argument("--data-dir", type=Path, required=True)
        if name in ("plan", "apply"):
            sub.add_argument("--mapping", type=Path, required=True)
        if name == "apply":
            sub.add_argument("--backup-dir", type=Path, required=True)
        if name == "rollback":
            sub.add_argument("--run-id", required=True)
        if name in ("apply", "rollback"):
            sub.add_argument("--operator", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "inventory":
            result: Any = [asdict(i) for i in plan(args.data_dir, {})]
        elif args.command == "plan":
            result = [asdict(i) for i in plan(args.data_dir, load_mapping(args.mapping)[0])]
        elif args.command == "apply":
            result = apply(args.data_dir, args.mapping, args.backup_dir, args.operator)
        elif args.command == "rollback":
            result = rollback(args.data_dir, args.run_id, args.operator)
        else:
            result = status(args.data_dir)
    except (MigrationError, backup.BackupError) as exc:
        print(json.dumps({"ok": False, "error": exc.code, "detail": exc.message}))
        return 2
    print(json.dumps(result, indent=2, default=str))
    return 0


__all__ = [
    "LEDGER_DB",
    "MAPPING_FORMAT",
    "Item",
    "Kind",
    "MigrationError",
    "Status",
    "apply",
    "load_mapping",
    "plan",
    "rollback",
    "run_report",
    "status",
]

if __name__ == "__main__":
    sys.exit(main())
