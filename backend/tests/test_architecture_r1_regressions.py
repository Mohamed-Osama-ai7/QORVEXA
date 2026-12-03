"""Regression tests for R1: the two import cycles stay gone and every moved name keeps working.

Static proof comes from the architecture check; the subprocess tests add runtime proof (a fresh
interpreter must not load the packages that used to be imported).
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, get_args

import pytest
from starlette.requests import Request
from tools import architecture_check as ac

from qorvexa import request_context
from qorvexa.anomaly import events as anomaly_events
from qorvexa.anomaly import regimes as anomaly_regimes
from qorvexa.api import security
from qorvexa.contracts import events as contract_events
from qorvexa.db.repository import IncidentRepo, RepositoryScope
from qorvexa.db.session import Database
from tests.auth_helpers import ASSET
from tests.test_repository_scoping import new_incident

BACKEND = Path(__file__).resolve().parents[1]


def modules_loaded_by(statement: str, prefixes: tuple[str, ...]) -> list[str]:
    """Run ``statement`` in a fresh interpreter; return the loaded modules under ``prefixes``."""
    code = (
        "import sys\n"
        f"{statement}\n"
        f"prefixes = {prefixes!r}\n"
        "print(sorted(m for m in sys.modules if any(m == p or m.startswith(p + '.') "
        "for p in prefixes)))\n"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    done = subprocess.run(  # noqa: S603 - fixed interpreter and code, no external input
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, check=False
    )
    assert done.returncode == 0, done.stderr
    return list(eval(done.stdout.strip().splitlines()[-1], {}))  # noqa: S307 - our own list repr


# ============================================================================ the cycles stay gone
class TestNoCycles:
    def test_the_real_source_tree_has_no_import_cycle_between_units(self) -> None:
        tools = BACKEND / "tools"
        report, _ = ac.analyse(
            BACKEND / "src" / "qorvexa",
            tools / "architecture_rules.toml",
            tools / "architecture_baseline.toml",
        )
        assert report.cycles == ()
        assert not [v for v in report.new if v.rule == "cycle"]

    def test_the_edges_that_caused_the_cycles_are_forbidden_by_rules(self) -> None:
        tools = BACKEND / "tools"
        report, _ = ac.analyse(BACKEND / "src" / "qorvexa", tools / "architecture_rules.toml", None)
        offending = {(v.rule, v.source, v.target) for v in report.new}
        for gone in (
            ("contracts-leaf", "contracts", "anomaly"),
            ("nothing-imports-api", "auth", "api"),
            ("storage-independent-of-identity", "db", "auth"),
        ):
            assert gone not in offending


# ============================================================================ cycle 2: vocabularies
class TestVocabularyMove:
    def test_the_names_are_the_same_objects_at_the_old_and_the_new_location(self) -> None:
        assert anomaly_events.EventClass is contract_events.EventClass
        assert anomaly_regimes.OperatingRegime is contract_events.OperatingRegime

    def test_the_vocabularies_are_unchanged(self) -> None:
        assert get_args(contract_events.EventClass) == (
            "informational",
            "sensor_consistency_warning",
            "air_leak_alarm",
            "insufficient_evidence",
        )
        assert get_args(contract_events.OperatingRegime) == (
            "stopped",
            "unloaded",
            "loaded",
            "starting",
            "insufficient_evidence",
        )

    def test_both_names_remain_part_of_their_old_modules_public_api(self) -> None:
        assert "EventClass" in anomaly_events.__all__
        assert "OperatingRegime" in anomaly_regimes.__all__

    def test_importing_the_contracts_loads_no_anomaly_code(self) -> None:
        loaded = modules_loaded_by("import qorvexa.contracts.events", ("qorvexa.anomaly",))
        assert loaded == []


# ============================================================================ cycle 1: request id
class TestRequestContext:
    def test_request_id_of_reads_the_state_and_defaults_to_a_dash(self) -> None:
        class State:
            request_id = "abc123"

        class Holder:
            def __init__(self, state: object) -> None:
                self.state = state

        assert request_context.request_id_of(Holder(State())) == "abc123"
        assert (
            request_context.request_id_of(Holder(object())) == request_context.NO_REQUEST_ID == "-"
        )

    def test_the_historical_import_location_is_the_same_function(self) -> None:
        assert security.request_id_of is request_context.request_id_of

    @staticmethod
    def _scope_after_middleware(headers: list[tuple[bytes, bytes]]) -> dict[str, Any]:
        seen: dict[str, Any] = {}

        async def app(scope: Any, receive: Any, send: Any) -> None:
            seen.update(scope)
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        async def receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: Any) -> None:
            return None

        scope: dict[str, Any] = {"type": "http", "method": "GET", "path": "/", "headers": headers}
        asyncio.run(security.SecurityMiddleware(app, max_body_bytes=1000)(scope, receive, send))
        return seen

    def test_the_middleware_writes_the_key_the_readers_use(self) -> None:
        scope = self._scope_after_middleware([(b"x-request-id", b"client-id-12345")])
        assert scope["state"][request_context.REQUEST_ID_STATE_KEY] == "client-id-12345"
        assert request_context.request_id_of(Request(scope)) == "client-id-12345"

    def test_an_invalid_client_request_id_is_replaced_by_a_generated_one(self) -> None:
        scope = self._scope_after_middleware([(b"x-request-id", b"bad id!")])
        assigned = request_context.request_id_of(Request(scope))
        assert re.fullmatch(r"[0-9a-f]{32}", assigned)

    def test_importing_auth_deps_loads_no_api_code(self) -> None:
        loaded = modules_loaded_by("import qorvexa.auth.deps", ("qorvexa.api",))
        assert loaded == []

    def test_the_request_context_module_imports_no_other_qorvexa_module(self) -> None:
        loaded = modules_loaded_by("import qorvexa.request_context", ("qorvexa",))
        assert loaded == ["qorvexa", "qorvexa.request_context"]


# ============================================================================ cycle 1: repository
@dataclass(frozen=True)
class ForeignScope:
    """Not a ``Principal``: only what ``RepositoryScope`` asks for."""

    actor_id: str
    tenant_id: str
    asset_ids: frozenset[str]

    def can_access_asset(self, asset_id: str) -> bool:
        return asset_id in self.asset_ids


@pytest.fixture
def db(tmp_path: Path) -> Database:
    return Database(f"sqlite:///{(tmp_path / 'scope.sqlite3').as_posix()}")


class TestRepositoryScope:
    def test_a_foreign_scope_object_satisfies_the_protocol(self) -> None:
        scope: RepositoryScope = ForeignScope("eve", "acme", frozenset({ASSET}))
        assert scope.can_access_asset(ASSET) and scope.tenant_id == "acme"

    def test_the_repository_works_for_any_object_with_the_four_members(self, db: Database) -> None:
        acme = ForeignScope("eve", "acme", frozenset({ASSET}))
        globex = ForeignScope("zoe", "globex", frozenset({ASSET}))
        with db.session() as session:
            created = IncidentRepo(session, acme).create(**new_incident())
        with db.session() as session:
            assert IncidentRepo(session, acme).get(created.id) is not None
            assert IncidentRepo(session, globex).get(created.id) is None  # tenant isolation holds
            items, total = IncidentRepo(session, acme).list_page(status=None, limit=25, offset=0)
            assert total == 1 and [i.id for i in items] == [created.id]

    def test_an_asset_outside_the_scope_is_still_refused(self, db: Database) -> None:
        nobody = ForeignScope("eve", "acme", frozenset())
        with db.session() as session, pytest.raises(PermissionError):
            IncidentRepo(session, nobody).create(**new_incident())

    def test_importing_the_repository_loads_no_auth_or_api_code(self) -> None:
        loaded = modules_loaded_by(
            "import qorvexa.db.repository", ("qorvexa.auth", "qorvexa.api", "qorvexa.copilot")
        )
        assert loaded == []
