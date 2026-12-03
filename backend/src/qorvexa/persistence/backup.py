"""Consistent, checksummed backups of every SQLite database in a data directory.

Each database is copied with SQLite's online backup API, which yields a transactionally consistent
snapshot even while the application writes. Databases are copied one after another, so across files
the set is not a single point in time: the outbox makes governance and audit converge again after a
restore (stop the application first when an exact common instant is required).

Nothing is ever overwritten: a backup goes into a new directory, and a restore only into a
directory that is empty or does not exist.

    python -m qorvexa.persistence.backup create  --data-dir DIR --out NEW_DIR
    python -m qorvexa.persistence.backup verify  --backup DIR
    python -m qorvexa.persistence.backup restore --backup DIR --into EMPTY_DIR
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from qorvexa.persistence.schema import utc_timestamp
from qorvexa.persistence.sqlite import integrity_errors

MANIFEST: Final = "backup_manifest.json"
STATUS: Final = "backup_status.json"
FORMAT: Final = "qorvexa-backup/1"
PATTERNS: Final = ("*.db", "*.sqlite3", "*.sqlite")


class BackupError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Verification:
    ok: bool
    files: int
    problems: tuple[str, ...]


def databases(data_dir: Path) -> list[Path]:
    return sorted({p for pattern in PATTERNS for p in data_dir.glob(pattern) if p.is_file()})


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _row_counts(path: Path) -> dict[str, int]:
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        names = [
            r[0]
            for r in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        return {
            # names come from the database's own catalogue and are quoted as identifiers
            n: int(connection.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0])  # noqa: S608
            for n in names
        }


def _empty_or_absent(path: Path) -> bool:
    return not path.exists() or (path.is_dir() and not any(path.iterdir()))


def copy_database(source: Path, target: Path) -> None:
    """A consistent copy of a possibly live database into a file that does not exist yet."""
    if target.exists():
        raise BackupError("TARGET_EXISTS", target.name)
    uri = source.resolve().as_uri() + "?mode=ro"
    with (
        closing(sqlite3.connect(uri, uri=True, timeout=10)) as origin,
        closing(sqlite3.connect(target)) as copy,
    ):
        origin.backup(copy)
        copy.execute("PRAGMA journal_mode=DELETE")  # one self-contained file


def create(data_dir: Path, out: Path, *, record_status: bool = True) -> dict[str, Any]:
    sources = databases(data_dir)
    if not sources:
        raise BackupError("NOTHING_TO_BACK_UP", "no database found in the data directory")
    if not _empty_or_absent(out):
        raise BackupError("TARGET_NOT_EMPTY", "choose a new backup directory")
    out.mkdir(parents=True, exist_ok=True)
    entries = []
    for source in sources:
        target = out / source.name
        copy_database(source, target)
        errors = integrity_errors(target)
        if errors:
            raise BackupError("COPY_CORRUPT", f"{source.name}: {errors[0]}")
        entries.append(
            {
                "name": source.name,
                "bytes": target.stat().st_size,
                "sha256": _sha256(target),
                "rows": _row_counts(target),
            }
        )
    manifest = {"format": FORMAT, "created_at": utc_timestamp(), "databases": entries}
    (out / MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True), "utf-8")
    if record_status:
        (data_dir / STATUS).write_text(
            json.dumps(
                {
                    "created_at": manifest["created_at"],
                    "databases": len(entries),
                    "verified": verify(out).ok,
                }
            ),
            "utf-8",
        )
    return manifest


def _manifest(backup: Path) -> dict[str, Any]:
    try:
        manifest = json.loads((backup / MANIFEST).read_text("utf-8"))
        if manifest["format"] != FORMAT or not isinstance(manifest["databases"], list):
            raise ValueError("unsupported format")
        for entry in manifest["databases"]:
            if Path(entry["name"]).name != entry["name"]:
                raise ValueError("unsafe file name")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise BackupError("BAD_MANIFEST", type(exc).__name__) from exc
    return dict(manifest)


def verify(backup: Path) -> Verification:
    """Checksums, SQLite integrity and row counts of every listed database."""
    entries = _manifest(backup)["databases"]
    problems: list[str] = []
    for entry in entries:
        path = backup / entry["name"]
        if not path.is_file():
            problems.append(f"{entry['name']}: missing")
        elif _sha256(path) != entry["sha256"]:
            problems.append(f"{entry['name']}: checksum differs")
        elif integrity_errors(path):
            problems.append(f"{entry['name']}: fails the integrity check")
        elif _row_counts(path) != entry["rows"]:
            problems.append(f"{entry['name']}: row counts differ")
    listed = {e["name"] for e in entries}
    problems += [
        f"{p.name}: not in the manifest" for p in databases(backup) if p.name not in listed
    ]
    return Verification(not problems, len(entries), tuple(problems))


def restore(backup: Path, into: Path) -> Verification:
    """Verify, then copy into an empty directory. Point ``QORVEXA_DATA_DIR`` at it to use it."""
    checked = verify(backup)
    if not checked.ok:
        raise BackupError("BACKUP_INVALID", "; ".join(checked.problems))
    if not _empty_or_absent(into):
        raise BackupError("TARGET_NOT_EMPTY", "restore never overwrites existing data")
    into.mkdir(parents=True, exist_ok=True)
    for entry in _manifest(backup)["databases"]:
        shutil.copyfile(backup / entry["name"], into / entry["name"])
        if _sha256(into / entry["name"]) != entry["sha256"]:
            raise BackupError("RESTORE_CORRUPT", entry["name"])
    return checked


def read_status(data_dir: Path) -> dict[str, Any] | None:
    try:
        value = json.loads((data_dir / STATUS).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="qorvexa.persistence.backup")
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("create")
    make.add_argument("--data-dir", type=Path, required=True)
    make.add_argument("--out", type=Path, required=True)
    check = commands.add_parser("verify")
    check.add_argument("--backup", type=Path, required=True)
    back = commands.add_parser("restore")
    back.add_argument("--backup", type=Path, required=True)
    back.add_argument("--into", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "create":
            result: Any = create(args.data_dir, args.out)
        else:
            outcome = (
                verify(args.backup) if args.command == "verify" else restore(args.backup, args.into)
            )
            result = {"ok": outcome.ok, "files": outcome.files, "problems": outcome.problems}
    except BackupError as exc:
        print(json.dumps({"ok": False, "error": exc.code, "detail": exc.message}))
        return 2
    print(json.dumps(result, indent=2))
    return 0 if args.command == "create" or result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
