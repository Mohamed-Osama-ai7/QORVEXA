"""The API's own composition must solve only through the bounded pool and strict admission."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from qorvexa.api import industrial
from qorvexa.api.app import create_app
from qorvexa.industrial.governance import GovernedSessions, SqliteStore
from qorvexa.industrial.production_planning.admission import AdmissionPolicy
from qorvexa.solver_fabric import LPOrchestrator
from qorvexa.solver_fabric.cpsat_adapter import CpSatAdapter
from qorvexa.solver_fabric.highs_adapter import HighsAdapter
from qorvexa.solver_fabric.pool import PoolConfig, SolverPool
from qorvexa.solver_fabric.solver_router import RoutingAdapter
from tests.auth_helpers import AuthKit


class _Request:
    def __init__(self, app: Any) -> None:
        self.app = app


@pytest.fixture
def kit(tmp_path: Path) -> AuthKit:
    return AuthKit(tmp_path)


@pytest.fixture
def app(kit: AuthKit) -> Iterator[Any]:
    built = create_app(kit.settings())
    with TestClient(built):
        yield built


def sessions_of(app: Any) -> GovernedSessions:
    return industrial.get_governed_sessions(_Request(app))  # type: ignore[arg-type]


def test_the_default_composition_solves_through_the_bounded_pool(app: Any) -> None:
    sessions = sessions_of(app)
    pool = pool_of(sessions)
    assert pool is app.state.solver_pool
    assert sessions._policy is AdmissionPolicy.STRICT
    assert sessions_of(app) is sessions
    config = pool.config
    assert config.max_workers == 2 and config.max_queue == 16


def test_shutting_the_application_down_shuts_the_pool_down(kit: AuthKit) -> None:
    built = create_app(kit.settings())
    with TestClient(built):
        pool = pool_of(sessions_of(built))
    assert built.state.solver_pool is None
    assert not pool.known_pids() or pool.stats().running == 0


def pool_of(sessions: GovernedSessions) -> SolverPool:
    """The pool, after checking that EVERY engine the router can dispatch to is that pool."""
    adapter = sessions.orchestrator.adapter
    assert isinstance(adapter, RoutingAdapter), type(adapter).__name__
    engines = list(adapter.engines.values())
    assert engines and all(isinstance(e, SolverPool) and e is engines[0] for e in engines)
    return engines[0]  # type: ignore[return-value]


def unpooled(tmp_path: Path, policy: AdmissionPolicy) -> GovernedSessions:
    return GovernedSessions(
        SqliteStore(tmp_path / "g.db"), LPOrchestrator(HighsAdapter()), policy=policy
    )


@pytest.mark.parametrize("policy", [AdmissionPolicy.STRICT, AdmissionPolicy.LEGACY_UNVERIFIED])
def test_production_refuses_sessions_that_bypass_the_pool(
    kit: AuthKit, tmp_path: Path, policy: AdmissionPolicy
) -> None:
    settings = kit.settings(environment="test").model_copy(update={"environment": "production"})
    built = create_app(kit.settings())
    built.state.settings = settings
    built.state.governed_sessions = unpooled(tmp_path, policy)
    with pytest.raises(HTTPException) as refused:
        sessions_of(built)
    assert refused.value.status_code == 503


@pytest.mark.parametrize("smuggled", ["unpooled_highs", "pool_plus_in_process_cpsat"])
def test_production_refuses_a_router_with_any_engine_outside_the_pool(
    kit: AuthKit, tmp_path: Path, smuggled: str
) -> None:
    built = create_app(kit.settings())
    pool = SolverPool(PoolConfig(prestart=False))
    built.state.solver_pool = pool
    router = (
        RoutingAdapter(highs=HighsAdapter())
        if smuggled == "unpooled_highs"
        else RoutingAdapter(highs=pool, cpsat=CpSatAdapter())
    )
    built.state.governed_sessions = GovernedSessions(
        SqliteStore(tmp_path / "r.db"), LPOrchestrator(router), policy=AdmissionPolicy.STRICT
    )
    built.state.settings = kit.settings().model_copy(update={"environment": "production"})
    try:
        with pytest.raises(HTTPException) as refused:
            sessions_of(built)
        assert refused.value.status_code == 503
    finally:
        pool.shutdown(drain=False, timeout=5.0)
