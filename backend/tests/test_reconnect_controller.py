"""Shared reconnect state machine, tested directly (the protocol tests cover it end to end)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from random import Random

from qorvexa.connectors.connector_health import BackoffPolicy, ConnectorState
from qorvexa.connectors.reconnect import Gate, ReconnectController
from qorvexa.observability.metrics import MetricsRegistry

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def make(max_attempts: int = 3) -> tuple[ReconnectController, MetricsRegistry]:
    reg = MetricsRegistry()
    rc = ReconnectController(
        connector_id="c1",
        protocol="mqtt",
        synthetic=True,
        backoff=BackoffPolicy(base_s=10, factor=2, max_s=100, max_attempts=max_attempts, jitter=0),
        rng=Random(1),  # noqa: S311 - jitter, not security
        registry=reg,
    )
    return rc, reg


def test_initial_gate_allows_attempt_and_gauge_is_zero() -> None:
    rc, reg = make()
    assert rc.gate(T0) is Gate.ATTEMPT and rc.health.synthetic
    assert 'qorvexa_connector_up{connector="c1"} 0' in reg.render()


def test_backoff_gate_waits_then_allows() -> None:
    rc, _ = make()
    rc.on_failure(T0, "timeout")
    assert rc.health.state is ConnectorState.DISCONNECTED
    assert rc.gate(T0 + timedelta(seconds=9)) is Gate.WAIT  # first delay is exactly 10 s
    assert rc.gate(T0 + timedelta(seconds=10)) is Gate.ATTEMPT
    rc.on_failure(T0 + timedelta(seconds=10), "timeout")
    assert rc.gate(T0 + timedelta(seconds=29)) is Gate.WAIT  # second delay is 20 s
    assert rc.gate(T0 + timedelta(seconds=30)) is Gate.ATTEMPT


def test_limit_reached_stops_until_reset() -> None:
    rc, reg = make(max_attempts=2)
    rc.on_failure(T0, "refused")
    rc.on_failure(T0 + timedelta(seconds=10), "refused")
    assert rc.health.state is ConnectorState.FAILED and rc.health.last_error_category == "refused"
    assert rc.gate(T0 + timedelta(days=1)) is Gate.STOPPED
    assert 'qorvexa_connector_connection_failures_total{connector="c1"} 2' in reg.render()
    rc.reset()
    assert rc.gate(T0 + timedelta(days=1)) is Gate.ATTEMPT and rc.health.consecutive_failures == 0


def test_connect_resets_failures_and_close_marks_down() -> None:
    rc, reg = make()
    rc.on_failure(T0, "timeout")
    rc.on_connected(T0 + timedelta(seconds=10))
    h = rc.health
    assert h.state is ConnectorState.CONNECTED and h.consecutive_failures == 0
    assert h.total_connections == 1 and rc.gate(T0) is Gate.CONNECTED
    assert 'qorvexa_connector_up{connector="c1"} 1' in reg.render()
    rc.on_closed()
    assert rc.health.state is ConnectorState.DISCONNECTED
    assert 'qorvexa_connector_up{connector="c1"} 0' in reg.render()


def test_update_keeps_connection_state() -> None:
    rc, _ = make()
    rc.on_connected(T0)
    rc.update(messages_received=5)
    assert rc.health.messages_received == 5 and rc.health.state is ConnectorState.CONNECTED
