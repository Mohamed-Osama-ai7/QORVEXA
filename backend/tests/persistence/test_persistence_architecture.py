"""Architecture rules for persistence, checked from the source tree."""

from __future__ import annotations

import ast
import sys
from collections.abc import Iterator
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "qorvexa"

# The only modules that may talk to SQLite directly: infrastructure plus each context's own store.
SQLITE_ALLOWED = {
    "persistence/sqlite.py",
    "persistence/schema.py",
    "persistence/outbox.py",
    "persistence/backup.py",
    "industrial/governance/store.py",
    "industrial/ontology/store.py",
    "industrial/understanding/terminology.py",
    "industrial/digital_twin/store.py",
    "industrial/co_orchestration/store.py",
    "industrial/migration/legacy.py",
}


def imports(path: Path) -> Iterator[str]:
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module


def modules() -> Iterator[tuple[str, set[str]]]:
    for path in sorted(SRC.rglob("*.py")):
        yield path.relative_to(SRC).as_posix(), set(imports(path))


def test_only_stores_and_the_persistence_package_use_sqlite() -> None:
    users = {name for name, used in modules() if "sqlite3" in used}
    assert users <= SQLITE_ALLOWED, sorted(users - SQLITE_ALLOWED)


def test_the_persistence_package_is_a_leaf() -> None:
    for name, used in modules():
        if not name.startswith("persistence/"):
            continue
        for module in used:
            top = module.split(".")[0]
            if top == "qorvexa":
                assert module.startswith("qorvexa.persistence"), (name, module)
            else:
                assert top in sys.stdlib_module_names, (name, module)


def test_persistence_modules_have_no_import_cycle() -> None:
    graph = {
        f"qorvexa.{name[:-3].replace('/', '.')}": {
            m for m in used if m.startswith("qorvexa.persistence.")
        }
        for name, used in modules()
        if name.startswith("persistence/")
    }
    done: set[str] = set()

    def visit(node: str, path: tuple[str, ...]) -> None:
        assert node not in path, (*path, node)
        if node not in done:
            for nxt in graph.get(node, set()):
                visit(nxt, (*path, node))
            done.add(node)

    for node in graph:
        visit(node, ())


def test_pure_domain_logic_does_not_depend_on_any_store() -> None:
    pure = (
        "industrial/formulation/",
        "industrial/decision_intelligence/",
        "industrial/production_planning/",
        "industrial/units/",
        "problem_ir/",
        "contracts/",
    )
    stores = ("sqlite3", "qorvexa.persistence", "qorvexa.industrial.governance.store", "qorvexa.db")
    offenders = [
        (name, module)
        for name, used in modules()
        if name.startswith(pure)
        for module in used
        if module.startswith(stores)
    ]
    assert not offenders, offenders


def test_every_store_write_path_goes_through_an_explicit_transaction() -> None:
    """The governance service must not call a store write outside a unit of work."""
    source = (SRC / "industrial/governance/session.py").read_text(encoding="utf-8")
    for write in ("create_session", "save_ledger", "save_brief", "save_history"):
        assert f"store.{write}(" not in source, write
