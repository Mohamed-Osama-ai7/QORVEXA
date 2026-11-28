from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from qorvexa.connectors.connector_health import ConnectorState
from qorvexa.connectors.historian import (
    ApprovedTag,
    FetchReport,
    HistorianPage,
    HistorianReadConnector,
    RetryPolicy,
    TimeWindow,
)
from qorvexa.connectors.readonly import ReadOnlyViolationError, ensure_read_only
from qorvexa.connectors.simulated import (
    FaultProfile,
    SimulatedFactory,
    SimulatedHistorianTransport,
    history_tag,
)
from qorvexa.connectors.telemetry import (
    DataQuality,
    ProcessorConfig,
    TagSpec,
    TelemetryProcessor,
    TelemetryRecord,
    TelemetrySource,
)
from qorvexa.observability import MetricsRegistry

T0 = datetime(2026, 11, 23, 8, 0, 0, tzinfo=UTC)
NOW = T0 + timedelta(hours=2)
FID = "factory-sim-001"
TICKS = 60
WINDOW = TimeWindow(T0, T0 + timedelta(seconds=10 * TICKS))

TEMP = ApprovedTag(
    history_tag("machine-001", "temperature"), FID, "machine-001", "temperature", "C"
)
VIB = ApprovedTag(history_tag("machine-001", "vibration"), FID, "machine-001", "vibration", "mm/s")


def factory(**kw: Any) -> SimulatedFactory:
    return SimulatedFactory(seed=7, start=T0, **kw)


def build(
    transport: Any,
    *,
    tags: Sequence[ApprovedTag] = (TEMP, VIB),
    sink: list[TelemetryRecord] | None = None,
    sleeps: list[float] | None = None,
    registry: MetricsRegistry | None = None,
    processor_config: ProcessorConfig | None = None,
    **kw: Any,
) -> HistorianReadConnector:
    out = sink if sink is not None else []
    slept = sleeps if sleeps is not None else []
    return HistorianReadConnector(
        connector_id="hist-sim",
        transport=transport,
        tags=tags,
        processor=TelemetryProcessor(
            processor_config or ProcessorConfig(max_age_s=None), clock=lambda: NOW
        ),
        sink=out.append,
        source=TelemetrySource.SIMULATED,
        sleep=slept.append,
        clock=lambda: NOW,
        registry=registry or MetricsRegistry(),
        **kw,
    )


def truth(tag: str, ticks: int = TICKS) -> list[float]:
    return [
        float(m.value)  # type: ignore[arg-type]
        for m in factory().measurements(ticks)
        if m.equipment_id == "machine-001" and m.tag_id == tag
    ]


# ---- read-only and construction --------------------------------------------------------------


class _Writable:
    def query_page(self, *a: object, **k: object) -> HistorianPage:
        return HistorianPage(())

    def close(self) -> None: ...
    def write_values(self, rows: object) -> None: ...


def test_guard_refuses_writable_clients_and_connector_only_queries() -> None:
    ensure_read_only(SimulatedHistorianTransport(factory(), ticks=1))
    with pytest.raises(ReadOnlyViolationError, match="write"):
        ensure_read_only(_Writable())
    with pytest.raises(ReadOnlyViolationError):
        build(_Writable())

    touched: set[str] = set()
    inner = SimulatedHistorianTransport(factory(), ticks=TICKS)

    class Rec:
        def __getattr__(self, name: str) -> Any:
            if name not in {"query_page", "close"}:
                raise AttributeError(name)
            touched.add(name)
            return getattr(inner, name)

    c = build(Rec())
    c.fetch(WINDOW)
    c.close()
    assert touched == {"query_page", "close"}


def test_validation() -> None:
    t = SimulatedHistorianTransport(factory(), ticks=1)
    with pytest.raises(ValueError, match="at least one"):
        build(t, tags=[])
    with pytest.raises(ValueError, match="duplicate"):
        build(t, tags=[TEMP, TEMP])
    with pytest.raises(ValueError, match="same factory"):
        build(t, tags=[TEMP, ApprovedTag("other", FID, "machine-001", "temperature")])
    with pytest.raises(ValueError, match="out of range"):
        build(t, page_size=0)
    with pytest.raises(ValueError, match="positive"):
        build(t, expected_interval_s=0)
    with pytest.raises(ValueError, match="invalid identifier"):
        ApprovedTag("x", FID, "bad id", "t")
    with pytest.raises(ValueError, match="invalid historian_tag"):
        ApprovedTag("bad\ntag", FID, "m", "t")
    with pytest.raises(ValueError, match="timezone-aware"):
        TimeWindow(datetime(2026, 1, 1), datetime(2026, 1, 2))
    with pytest.raises(ValueError, match="before end"):
        TimeWindow(T0, T0)
    with pytest.raises(ValueError, match="invalid retry"):
        RetryPolicy(base_s=0)


def test_window_span_is_bounded() -> None:
    c = build(SimulatedHistorianTransport(factory(), ticks=1))
    with pytest.raises(ValueError, match="maximum span"):
        c.fetch(TimeWindow(T0, T0 + timedelta(days=400)))


# ---- fetching --------------------------------------------------------------------------------


def test_complete_fetch_pages_through_everything_exactly_once() -> None:
    sink: list[TelemetryRecord] = []
    t = SimulatedHistorianTransport(factory(), ticks=TICKS)
    r = build(t, sink=sink, page_size=25).fetch(WINDOW)
    assert r.status == "complete" and r.pages == 5 and r.points_received == 2 * TICKS
    assert r.accepted == 2 * TICKS and r.duplicates == r.conflicts == r.rejected == 0
    assert r.error_category is None and r.resume_cursor is None
    assert [x.value for x in sink if x.tag_id == "temperature"] == truth("temperature")
    assert [x.value for x in sink if x.tag_id == "vibration"] == truth("vibration")
    assert all(x.quality is DataQuality.GOOD and x.synthetic for x in sink)
    assert all(x.source is TelemetrySource.SIMULATED and x.source_id == "hist-sim" for x in sink)


def test_window_is_half_open_and_empty_windows_are_reported() -> None:
    sink: list[TelemetryRecord] = []
    t = SimulatedHistorianTransport(factory(), ticks=TICKS)
    c = build(t, sink=sink)
    narrow = TimeWindow(T0 + timedelta(seconds=100), T0 + timedelta(seconds=200))
    r = c.fetch(narrow)
    stamps = sorted({x.timestamp for x in sink})
    assert stamps[0] == narrow.start and stamps[-1] == narrow.end - timedelta(seconds=10)
    assert r.accepted == 2 * 10  # ten ticks, two tags
    empty = c.fetch(TimeWindow(T0 + timedelta(days=5), T0 + timedelta(days=6)))
    assert empty.status == "empty" and empty.points_received == 0


def test_duplicates_conflicts_outside_rows_and_unapproved_tags() -> None:
    sink: list[TelemetryRecord] = []
    reg = MetricsRegistry()
    t = SimulatedHistorianTransport(
        factory(),
        ticks=TICKS,
        duplicate_every=10,
        conflict_every=20,
        outside_window_rows=True,
        unapproved_rows=True,
    )
    r = build(t, sink=sink, registry=reg, page_size=40).fetch(WINDOW)
    assert r.duplicates == 12 and r.conflicts == 6  # 120 rows: every 10th / every 20th
    assert r.outside_window == 1 and r.unapproved == 1
    assert r.accepted == 2 * TICKS  # nothing double counted, nothing extra delivered
    assert {x.tag_id for x in sink} == {"temperature", "vibration"}
    assert [x.value for x in sink if x.tag_id == "temperature"] == truth(
        "temperature"
    )  # first wins
    text = reg.render()
    assert 'outcome="unapproved_tag"} 1' in text and 'outcome="outside_window"} 1' in text


def test_missing_and_bad_quality_are_flagged_not_filled() -> None:
    sink: list[TelemetryRecord] = []
    f = factory(faults=FaultProfile(missing_value_rate=0.2, bad_quality_rate=0.2))
    build(SimulatedHistorianTransport(f, ticks=TICKS), sink=sink).fetch(WINDOW)
    missing = [x for x in sink if x.quality is DataQuality.MISSING]
    bad = [x for x in sink if x.quality is DataQuality.BAD]
    assert missing and bad
    assert all(x.value is None and "VALUE_MISSING" in x.quality_reasons for x in missing)


def test_gaps_are_reported_never_filled() -> None:
    sink: list[TelemetryRecord] = []
    t = SimulatedHistorianTransport(factory(), ticks=TICKS, drop_ticks={20, 21, 22, 23, 24})
    r = build(t, sink=sink, expected_interval_s=10).fetch(WINDOW)
    key = (FID, "machine-001", "temperature")
    gaps = r.gaps[key]
    assert (gaps.gap_count, gaps.missing_samples, gaps.largest_gap_s) == (1, 5, 60.0)
    assert r.accepted == 2 * (TICKS - 5)  # the five missing ticks stay missing
    assert build(t).fetch(WINDOW).gaps == {}  # gap analysis is opt-in


def test_naive_timestamps_need_a_configured_zone() -> None:
    t = SimulatedHistorianTransport(factory(), ticks=TICKS, naive_timestamps=True)
    sink: list[TelemetryRecord] = []
    ok = build(
        t, sink=sink, processor_config=ProcessorConfig(max_age_s=None, naive_timezone=UTC)
    ).fetch(WINDOW)
    assert ok.accepted == 2 * TICKS and {x.quality for x in sink} == {DataQuality.GOOD}
    assert sink[0].timestamp == T0

    refused: list[TelemetryRecord] = []
    build(t, sink=refused).fetch(WINDOW)  # no zone configured: never guessed
    assert refused and {x.quality for x in refused} == {DataQuality.INVALID}
    assert all("TIMESTAMP_NAIVE" in x.quality_reasons and x.timestamp is None for x in refused)


def test_unit_conversion_is_recorded() -> None:
    sink: list[TelemetryRecord] = []
    t = SimulatedHistorianTransport(factory(), ticks=TICKS, fahrenheit=True)
    cfg = ProcessorConfig(max_age_s=None, tag_specs={"temperature": TagSpec("degC")})
    build(t, sink=sink, processor_config=cfg).fetch(WINDOW)
    temps = [x for x in sink if x.tag_id == "temperature"]
    assert [x.value for x in temps] == pytest.approx(truth("temperature"), abs=1e-6)
    assert all(x.unit == "degC" and x.raw_unit == "degF" for x in temps)
    assert all(x.conversion_rule and "degF->degC" in x.conversion_rule for x in temps)


def test_out_of_order_rows_are_flagged() -> None:
    sink: list[TelemetryRecord] = []
    t = SimulatedHistorianTransport(factory(), ticks=TICKS, reverse_pages=True)
    r = build(t, sink=sink, page_size=30).fetch(WINDOW)
    assert r.accepted == 2 * TICKS and any(x.out_of_order for x in sink)


# ---- failures --------------------------------------------------------------------------------


def test_retriable_failures_are_retried_with_backoff() -> None:
    sleeps: list[float] = []
    t = SimulatedHistorianTransport(factory(), ticks=TICKS, fail_on_page=1, fail_times=2)
    r = build(t, sleeps=sleeps, page_size=25).fetch(WINDOW)
    assert r.status == "complete" and r.retries == 2 and r.accepted == 2 * TICKS
    assert sleeps == [0.5, 1.0]


def test_unrecoverable_failure_returns_partial_and_can_be_resumed() -> None:
    sink: list[TelemetryRecord] = []
    sleeps: list[float] = []
    t = SimulatedHistorianTransport(factory(), ticks=TICKS, fail_on_page=2, fail_times=None)
    c = build(t, sink=sink, sleeps=sleeps, page_size=25)
    r = c.fetch(WINDOW)
    assert r.status == "partial" and r.error_category == "server_unavailable"
    assert r.pages == 2 and r.accepted == 50 and r.retries == 3 and len(sleeps) == 3
    assert r.resume_cursor == "off:50"
    assert c.health.state is ConnectorState.DISCONNECTED
    assert c.health.last_error_category == "server_unavailable"

    t.fail_times = 0  # the outage is over
    again = c.fetch(WINDOW, resume_cursor=r.resume_cursor)
    assert again.status == "complete" and again.accepted == 2 * TICKS - 50
    assert len(sink) == 2 * TICKS  # no row lost, none delivered twice
    assert c.health.state is ConnectorState.CONNECTED and c.health.consecutive_failures == 0


def test_non_retriable_failure_is_not_retried() -> None:
    sleeps: list[float] = []
    t = SimulatedHistorianTransport(
        factory(),
        ticks=TICKS,
        fail_on_page=0,
        fail_times=None,
        fail_category="auth_failed",
        fail_retriable=False,
    )
    r = build(t, sleeps=sleeps).fetch(WINDOW)
    assert r.status == "partial" and r.error_category == "auth_failed"
    assert r.retries == 0 and sleeps == [] and t.calls == 1


def test_bad_cursor_is_a_non_retriable_error() -> None:
    t = SimulatedHistorianTransport(factory(), ticks=TICKS)
    r = build(t).fetch(WINDOW, resume_cursor="DROP TABLE")
    assert r.status == "partial" and r.error_category == "bad_cursor" and r.retries == 0


def test_a_cursor_that_never_advances_cannot_loop_forever() -> None:
    t = SimulatedHistorianTransport(factory(), ticks=TICKS, loop_cursor=True)
    r = build(t, page_size=25).fetch(WINDOW)
    assert r.status == "partial" and r.error_category == "cursor_loop"
    assert r.pages == 2 and t.calls == 2


def test_page_and_point_limits_truncate_with_a_resume_cursor() -> None:
    t = SimulatedHistorianTransport(factory(), ticks=TICKS)
    by_pages = build(t, page_size=10, max_pages=3).fetch(WINDOW)
    assert by_pages.status == "truncated" and by_pages.pages == 3
    assert by_pages.resume_cursor == "off:30"
    by_points = build(t, page_size=10, max_points=25).fetch(WINDOW)
    assert by_points.status == "truncated" and by_points.points_received == 30


# ---- health / metrics ------------------------------------------------------------------------


def test_health_and_metrics() -> None:
    reg = MetricsRegistry()
    ok = build(SimulatedHistorianTransport(factory(), ticks=TICKS), registry=reg)
    assert ok.health.state is ConnectorState.INIT and ok.health.synthetic
    ok.fetch(WINDOW)
    assert ok.health.state is ConnectorState.CONNECTED
    assert ok.health.records_accepted == 2 * TICKS and ok.health.last_message_at == NOW
    ok.close()
    assert ok.health.state is ConnectorState.DISCONNECTED

    bad = build(
        SimulatedHistorianTransport(factory(), ticks=TICKS, fail_on_page=0, fail_times=None),
        registry=reg,
    )
    bad.fetch(WINDOW)
    text = reg.render()
    assert 'qorvexa_historian_fetches_total{connector="hist-sim",status="complete"} 1' in text
    assert 'qorvexa_historian_fetches_total{connector="hist-sim",status="partial"} 1' in text


def test_report_is_a_plain_value() -> None:
    r = FetchReport(status="empty")
    assert r.pages == 0 and r.gaps == {} and r.resume_cursor is None
