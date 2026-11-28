"""Shared reconnect state machine for read-only connectors (MQTT, OPC UA, ...).

One place owns the bounded exponential backoff, the FAILED terminal state, the health record and
the two connection metrics (``qorvexa_connector_up``, ``..._connection_failures_total``) so every
protocol behaves, logs and is monitored identically. Time is injected by the caller; nothing here
sleeps or does I/O.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from enum import StrEnum
from random import Random

from qorvexa.connectors.connector_health import BackoffPolicy, ConnectorHealth, ConnectorState
from qorvexa.observability.metrics import MetricsRegistry


class Gate(StrEnum):
    STOPPED = "STOPPED"  # FAILED: needs an operator reset()
    WAIT = "WAIT"  # disconnected, backoff delay not elapsed yet
    CONNECTED = "CONNECTED"  # already connected: go on and read
    ATTEMPT = "ATTEMPT"  # not connected and allowed to try now


class ReconnectController:
    def __init__(
        self,
        *,
        connector_id: str,
        protocol: str,
        synthetic: bool,
        backoff: BackoffPolicy | None,
        rng: Random | None,
        registry: MetricsRegistry,
    ) -> None:
        self._id = connector_id
        self._protocol = protocol
        # Same logger name as before the refactor, so existing log filters keep working.
        self._log = logging.getLogger(f"qorvexa.connectors.{protocol}")
        self._backoff = backoff or BackoffPolicy()
        self._rng = rng or Random(0)  # noqa: S311 - jitter only, not security
        self._health = ConnectorHealth(connector_id, protocol, synthetic=synthetic)
        self._failures = registry.counter(
            "qorvexa_connector_connection_failures_total",
            "Connection failures of industrial connectors.",
            ["connector"],
        )
        self._up = registry.gauge(
            "qorvexa_connector_up", "1 when the connector is connected.", ["connector"]
        )
        self._up.set(0, connector=connector_id)

    @property
    def health(self) -> ConnectorHealth:
        return self._health

    def update(self, **changes: object) -> None:
        """Apply non-connection health changes (message counters etc.)."""
        self._health = self._health.evolve(**changes)

    def gate(self, now: datetime) -> Gate:
        h = self._health
        if h.state is ConnectorState.FAILED:
            return Gate.STOPPED
        if h.state is ConnectorState.CONNECTED:
            return Gate.CONNECTED
        if h.next_attempt_at is not None and now < h.next_attempt_at:
            return Gate.WAIT
        return Gate.ATTEMPT

    def reset(self) -> None:
        """Operator action: leave FAILED and allow connection attempts again."""
        self._health = self._health.evolve(
            state=ConnectorState.DISCONNECTED, consecutive_failures=0, next_attempt_at=None
        )

    def on_closed(self) -> None:
        self._health = self._health.evolve(state=ConnectorState.DISCONNECTED, next_attempt_at=None)
        self._up.set(0, connector=self._id)

    def on_connected(self, now: datetime) -> None:
        self._health = self._health.evolve(
            state=ConnectorState.CONNECTED,
            last_connected_at=now,
            consecutive_failures=0,
            next_attempt_at=None,
            total_connections=self._health.total_connections + 1,
        )
        self._up.set(1, connector=self._id)
        self._log.info(
            "connector connected",
            extra={"component": self._protocol, "event_type": "connect", "connector_id": self._id},
        )

    def on_failure(self, now: datetime, category: str) -> None:
        h = self._health
        failures = h.consecutive_failures + 1
        self._failures.inc(connector=self._id)
        self._up.set(0, connector=self._id)
        extra = {
            "component": self._protocol,
            "connector_id": self._id,
            "error_category": category,
        }
        if failures >= self._backoff.max_attempts:
            self._health = h.evolve(
                state=ConnectorState.FAILED,
                consecutive_failures=failures,
                last_error_category=category,
                next_attempt_at=None,
            )
            self._log.error(
                "reconnect limit reached; connector stopped",
                extra={**extra, "event_type": "reconnect_limit"},
            )
            return
        delay = self._backoff.delay(failures, self._rng)
        self._health = h.evolve(
            state=ConnectorState.DISCONNECTED,
            consecutive_failures=failures,
            last_error_category=category,
            next_attempt_at=now + timedelta(seconds=delay),
        )
        self._log.warning(
            "connector disconnected; will retry", extra={**extra, "event_type": "disconnect"}
        )
