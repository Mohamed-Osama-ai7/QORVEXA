"""Subscribe-only MQTT ingestion connector.

``step()`` is non-blocking and deterministic under an injected clock: it (re)connects when allowed,
polls the transport, parses, normalizes, delivers records to a sink and updates health + metrics.
Reconnects use bounded exponential backoff; after ``max_attempts`` the connector is ``FAILED`` and
stays down until ``reset()`` is called (it never hammers an endpoint forever).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from random import Random

from qorvexa.connectors.connector_health import BackoffPolicy, ConnectorHealth
from qorvexa.connectors.mqtt.parser import parse_message, validate_subscription
from qorvexa.connectors.mqtt.transport import InboundMessage, MqttTransport, TransportError
from qorvexa.connectors.readonly import ensure_read_only
from qorvexa.connectors.reconnect import Gate, ReconnectController
from qorvexa.connectors.telemetry.models import TelemetryRecord, TelemetrySource
from qorvexa.connectors.telemetry.processor import Disposition, TelemetryProcessor
from qorvexa.observability.metrics import DEFAULT_REGISTRY, MetricsRegistry

log = logging.getLogger("qorvexa.connectors.mqtt")


@dataclass(frozen=True)
class StepSummary:
    messages: int = 0
    accepted: int = 0
    duplicates: int = 0
    rejected: int = 0
    parse_errors: int = 0
    connected: bool = False


class MqttIngestConnector:
    def __init__(
        self,
        *,
        connector_id: str,
        transport: MqttTransport,
        subscriptions: Collection[str],
        allowed_factories: Collection[str],
        processor: TelemetryProcessor,
        sink: Callable[[TelemetryRecord], None],
        source: TelemetrySource = TelemetrySource.MQTT,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        backoff: BackoffPolicy | None = None,
        rng: Random | None = None,
        registry: MetricsRegistry = DEFAULT_REGISTRY,
        qos: int = 1,
        max_batch: int = 500,
    ) -> None:
        ensure_read_only(transport)
        allowed = frozenset(allowed_factories)
        if not subscriptions:
            raise ValueError("at least one subscription is required")
        for f in subscriptions:
            reason = validate_subscription(f, allowed)
            if reason is not None:
                raise ValueError(f"{reason}: {f!r}")
        if qos not in (0, 1):
            raise ValueError("qos must be 0 or 1")
        self._transport = transport
        self._subs = tuple(subscriptions)
        self._processor = processor
        self._sink = sink
        self._source = source
        self._clock = clock
        self._qos = qos
        self._max_batch = max_batch
        self._id = connector_id
        self._rc = ReconnectController(
            connector_id=connector_id,
            protocol="mqtt",
            synthetic=source is TelemetrySource.SIMULATED,
            backoff=backoff,
            rng=rng,
            registry=registry,
        )
        self._msgs = registry.counter(
            "qorvexa_connector_messages_total",
            "Messages handled by industrial connectors, by outcome.",
            ["connector", "outcome"],
        )

    @property
    def health(self) -> ConnectorHealth:
        return self._rc.health

    def reset(self) -> None:
        """Operator action: leave FAILED and allow connection attempts again."""
        self._rc.reset()

    def close(self) -> None:
        try:
            self._transport.close()
        finally:
            self._rc.on_closed()

    # -- main loop body ----------------------------------------------------------------------

    def step(self) -> StepSummary:
        now = self._clock()
        gate = self._rc.gate(now)
        if gate in (Gate.STOPPED, Gate.WAIT):
            return StepSummary()
        if gate is Gate.ATTEMPT and not self._try_connect(now):
            return StepSummary()
        try:
            batch = self._transport.poll(self._max_batch)
        except TransportError as exc:
            self._rc.on_failure(now, exc.category)
            return StepSummary()
        return self._handle(batch, now)

    def _try_connect(self, now: datetime) -> bool:
        try:
            self._transport.connect()
            for f in self._subs:
                self._transport.subscribe(f, self._qos)
        except TransportError as exc:
            self._rc.on_failure(now, exc.category)
            return False
        self._rc.on_connected(now)
        return True

    def _handle(self, batch: Sequence[InboundMessage], now: datetime) -> StepSummary:
        messages = accepted = duplicates = rejected = parse_errors = 0
        for msg in batch:
            messages += 1
            parsed = parse_message(msg.topic, msg.payload, source=self._source, source_id=self._id)
            if parsed.error is not None:
                parse_errors += 1
                self._msgs.inc(connector=self._id, outcome="parse_error")
                log.warning(
                    "message rejected",
                    extra={
                        "component": "mqtt",
                        "event_type": "parse_error",
                        "connector_id": self._id,
                        "error_category": parsed.error,
                    },
                )
                continue
            for raw in parsed.measurements:
                result = self._processor.process(raw)
                if result.disposition is Disposition.ACCEPTED and result.record is not None:
                    accepted += 1
                    self._sink(result.record)
                    self._msgs.inc(connector=self._id, outcome="accepted")
                elif result.disposition is Disposition.DUPLICATE:
                    duplicates += 1
                    self._msgs.inc(connector=self._id, outcome="duplicate")
                else:
                    rejected += 1
                    self._msgs.inc(connector=self._id, outcome="rejected")
        h = self._rc.health
        self._rc.update(
            last_message_at=now if messages else h.last_message_at,
            messages_received=h.messages_received + messages,
            records_accepted=h.records_accepted + accepted,
            duplicates=h.duplicates + duplicates,
            records_rejected=h.records_rejected + rejected,
            parse_errors=h.parse_errors + parse_errors,
        )
        return StepSummary(messages, accepted, duplicates, rejected, parse_errors, connected=True)
