"""Read-only historian ingestion over ``HistorianTransport``.

``fetch(window)`` pages through an approved set of tags and delivers normalized records to a sink.
It is bounded (pages, points, window span), detects cursor loops, retries retriable page failures
with bounded backoff, and on an unrecoverable failure returns a ``partial`` report with a resume
cursor instead of raising. Missing values stay missing; gaps are reported, never filled.
"""

from __future__ import annotations

import itertools
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Final, Literal

from qorvexa.connectors.connector_health import ConnectorHealth, ConnectorState
from qorvexa.connectors.historian.models import (
    MAX_APPROVED_TAGS,
    ApprovedTag,
    HistorianPage,
    HistorianPoint,
    TimeWindow,
)
from qorvexa.connectors.historian.transport import HistorianTransport, HistorianTransportError
from qorvexa.connectors.readonly import ensure_read_only
from qorvexa.connectors.telemetry.models import RawMeasurement, TelemetryRecord, TelemetrySource
from qorvexa.connectors.telemetry.normalize import parse_timestamp
from qorvexa.connectors.telemetry.processor import Disposition, TelemetryProcessor
from qorvexa.observability.metrics import DEFAULT_REGISTRY, MetricsRegistry

log = logging.getLogger("qorvexa.connectors.historian")
FetchStatus = Literal["complete", "partial", "truncated", "empty"]
SeriesKey = tuple[str, str, str]
DEFAULT_MAX_SPAN: Final = timedelta(days=366)


@dataclass(frozen=True)
class RetryPolicy:
    max_retries: int = 3
    base_s: float = 0.5
    factor: float = 2.0
    max_s: float = 5.0

    def __post_init__(self) -> None:
        if self.max_retries < 0 or self.base_s <= 0 or self.factor < 1 or self.max_s < self.base_s:
            raise ValueError("invalid retry policy")

    def delay(self, attempt: int) -> float:
        return float(min(self.max_s, self.base_s * self.factor ** (attempt - 1)))


@dataclass(frozen=True)
class SeriesGaps:
    gap_count: int = 0
    missing_samples: int = 0
    largest_gap_s: float = 0.0


@dataclass(frozen=True)
class FetchReport:
    status: FetchStatus
    pages: int = 0
    points_received: int = 0
    accepted: int = 0
    duplicates: int = 0
    conflicts: int = 0
    rejected: int = 0
    outside_window: int = 0
    unapproved: int = 0
    retries: int = 0
    error_category: str | None = None
    resume_cursor: str | None = None
    gaps: dict[SeriesKey, SeriesGaps] = field(default_factory=dict)


class HistorianReadConnector:
    def __init__(
        self,
        *,
        connector_id: str,
        transport: HistorianTransport,
        tags: Sequence[ApprovedTag],
        processor: TelemetryProcessor,
        sink: Callable[[TelemetryRecord], None],
        source: TelemetrySource = TelemetrySource.HISTORIAN,
        page_size: int = 1000,
        max_pages: int = 1000,
        max_points: int = 500_000,
        max_span: timedelta = DEFAULT_MAX_SPAN,
        expected_interval_s: float | None = None,
        retry: RetryPolicy | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        registry: MetricsRegistry = DEFAULT_REGISTRY,
    ) -> None:
        ensure_read_only(transport)
        if not tags:
            raise ValueError("at least one approved tag is required")
        if len(tags) > MAX_APPROVED_TAGS:
            raise ValueError("too many approved tags")
        by_name = {t.historian_tag: t for t in tags}
        if len(by_name) != len(tags):
            raise ValueError("duplicate approved historian_tag")
        if len({(t.factory_id, t.equipment_id, t.tag_id) for t in tags}) != len(tags):
            raise ValueError("two historian tags map to the same factory/equipment/tag")
        if not 1 <= page_size <= 10_000 or max_pages < 1 or max_points < 1:
            raise ValueError("page_size, max_pages or max_points out of range")
        if expected_interval_s is not None and expected_interval_s <= 0:
            raise ValueError("expected_interval_s must be positive")
        self._transport = transport
        self._tags = by_name
        self._names = tuple(by_name)
        self._processor = processor
        self._sink = sink
        self._source = source
        self._page_size = page_size
        self._max_pages = max_pages
        self._max_points = max_points
        self._max_span = max_span
        self._interval = expected_interval_s
        self._retry = retry or RetryPolicy()
        self._sleep = sleep
        self._clock = clock
        self._id = connector_id
        self._health = ConnectorHealth(
            connector_id, "historian", synthetic=source is TelemetrySource.SIMULATED
        )
        self._msgs = registry.counter(
            "qorvexa_connector_messages_total",
            "Messages handled by industrial connectors, by outcome.",
            ["connector", "outcome"],
        )
        self._fetches = registry.counter(
            "qorvexa_historian_fetches_total",
            "Historian fetches by final status.",
            ["connector", "status"],
        )

    @property
    def health(self) -> ConnectorHealth:
        return self._health

    def close(self) -> None:
        self._transport.close()
        self._health = self._health.evolve(state=ConnectorState.DISCONNECTED)

    def fetch(self, window: TimeWindow, resume_cursor: str | None = None) -> FetchReport:
        if window.end - window.start > self._max_span:
            raise ValueError("time window exceeds the maximum span")
        counts = dict.fromkeys(
            ("pages", "received", "accepted", "duplicates", "conflicts", "rejected",
             "outside", "unapproved", "retries"),
            0,
        )  # fmt: skip
        seen: dict[tuple[str, datetime], object] = {}
        kept: dict[SeriesKey, list[datetime]] = {}
        cursor = resume_cursor
        used_cursors: set[str] = set()
        status: FetchStatus = "complete"
        error: str | None = None
        while True:
            if counts["pages"] >= self._max_pages or counts["received"] >= self._max_points:
                status = "truncated"
                break
            try:
                page = self._query_with_retry(window, cursor, counts)
            except HistorianTransportError as exc:
                status, error = "partial", exc.category
                break
            counts["pages"] += 1
            for point in page.points:
                counts["received"] += 1
                self._ingest(point, window, seen, kept, counts)
            if page.next_cursor is None:
                break
            if page.next_cursor in used_cursors or page.next_cursor == cursor:
                status, error = "partial", "cursor_loop"
                cursor = page.next_cursor
                break
            used_cursors.add(page.next_cursor)
            cursor = page.next_cursor
        if status == "complete" and counts["received"] == 0:
            status = "empty"
        report = FetchReport(
            status=status,
            pages=counts["pages"],
            points_received=counts["received"],
            accepted=counts["accepted"],
            duplicates=counts["duplicates"],
            conflicts=counts["conflicts"],
            rejected=counts["rejected"],
            outside_window=counts["outside"],
            unapproved=counts["unapproved"],
            retries=counts["retries"],
            error_category=error,
            resume_cursor=cursor if status in ("partial", "truncated") else None,
            gaps=self._gaps(kept),
        )
        self._finish(report)
        return report

    # -- internals ---------------------------------------------------------------------------

    def _query_with_retry(
        self, window: TimeWindow, cursor: str | None, counts: dict[str, int]
    ) -> HistorianPage:
        attempt = 0
        while True:
            try:
                return self._transport.query_page(
                    self._names, window.start, window.end, cursor, self._page_size
                )
            except HistorianTransportError as exc:
                attempt += 1
                if not exc.retriable or attempt > self._retry.max_retries:
                    raise
                counts["retries"] += 1
                self._sleep(self._retry.delay(attempt))

    def _ingest(
        self,
        point: HistorianPoint,
        window: TimeWindow,
        seen: dict[tuple[str, datetime], object],
        kept: dict[SeriesKey, list[datetime]],
        counts: dict[str, int],
    ) -> None:
        tag = self._tags.get(point.historian_tag)
        if tag is None:
            counts["unapproved"] += 1
            self._msgs.inc(connector=self._id, outcome="unapproved_tag")
            return
        parsed = parse_timestamp(point.timestamp, naive_tz=self._processor.config.naive_timezone)
        if parsed.value is not None:
            if not window.contains(parsed.value):
                counts["outside"] += 1
                self._msgs.inc(connector=self._id, outcome="outside_window")
                return
            key = (point.historian_tag, parsed.value)
            if key in seen:
                if seen[key] == point.value:
                    counts["duplicates"] += 1
                    self._msgs.inc(connector=self._id, outcome="duplicate")
                else:
                    counts["conflicts"] += 1
                    self._msgs.inc(connector=self._id, outcome="rejected")
                return
            seen[key] = point.value
        raw = RawMeasurement(
            factory_id=tag.factory_id,
            equipment_id=tag.equipment_id,
            tag_id=tag.tag_id,
            value=point.value,
            unit=point.unit if point.unit is not None else tag.unit,
            timestamp=point.timestamp,
            source_quality=point.quality,
            source=self._source,
            source_id=self._id,
            synthetic=self._source is TelemetrySource.SIMULATED,
        )
        result = self._processor.process(raw)
        if result.disposition is Disposition.ACCEPTED and result.record is not None:
            counts["accepted"] += 1
            self._sink(result.record)
            self._msgs.inc(connector=self._id, outcome="accepted")
            if result.record.timestamp is not None:
                kept.setdefault((tag.factory_id, tag.equipment_id, tag.tag_id), []).append(
                    result.record.timestamp
                )
        elif result.disposition is Disposition.DUPLICATE:
            counts["duplicates"] += 1
            self._msgs.inc(connector=self._id, outcome="duplicate")
        else:
            counts["rejected"] += 1
            self._msgs.inc(connector=self._id, outcome="rejected")

    def _gaps(self, kept: dict[SeriesKey, list[datetime]]) -> dict[SeriesKey, SeriesGaps]:
        if self._interval is None:
            return {}
        out: dict[SeriesKey, SeriesGaps] = {}
        for key, stamps in kept.items():
            ordered = sorted(set(stamps))
            count = missing = 0
            largest = 0.0
            for a, b in itertools.pairwise(ordered):
                delta = (b - a).total_seconds()
                if delta > 1.5 * self._interval:
                    count += 1
                    missing += round(delta / self._interval) - 1
                    largest = max(largest, delta)
            if count:
                out[key] = SeriesGaps(count, missing, largest)
        return out

    def _finish(self, r: FetchReport) -> None:
        now = self._clock()
        h = self._health
        self._fetches.inc(connector=self._id, status=r.status)
        failed = r.status == "partial"
        self._health = h.evolve(
            state=ConnectorState.DISCONNECTED if failed else ConnectorState.CONNECTED,
            last_connected_at=h.last_connected_at if failed else now,
            last_message_at=now if r.points_received else h.last_message_at,
            last_error_category=r.error_category if failed else None,
            consecutive_failures=h.consecutive_failures + 1 if failed else 0,
            next_attempt_at=None,
            total_connections=h.total_connections + (0 if failed else 1),
            messages_received=h.messages_received + r.points_received,
            records_accepted=h.records_accepted + r.accepted,
            duplicates=h.duplicates + r.duplicates,
            records_rejected=h.records_rejected + r.rejected + r.conflicts + r.unapproved,
        )
        level = logging.WARNING if failed else logging.INFO
        log.log(
            level,
            "historian fetch finished",
            extra={
                "component": "historian",
                "event_type": "fetch",
                "connector_id": self._id,
                "error_category": r.error_category or "none",
                "fetch_status": r.status,
            },
        )
