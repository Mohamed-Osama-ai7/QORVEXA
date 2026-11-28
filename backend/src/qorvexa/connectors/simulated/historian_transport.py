"""In-memory SYNTHETIC historian over a ``SimulatedFactory`` (no sockets, no files, no library).

History is the factory's output for ``ticks`` steps, keyed ``<equipment_id>.<tag>``. The server
filters by approved tag and by the half-open window, sorts by time and pages with ``off:<n>``
cursors. Optional misbehaviour: page failures, exact duplicates, conflicting duplicates, rows
outside the window, unapproved tags, naive timestamps, deleted ranges (gaps), a degF temperature
history, reversed pages, and a cursor that never advances.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from qorvexa.connectors.historian.models import HistorianPage, HistorianPoint
from qorvexa.connectors.historian.transport import HistorianTransportError
from qorvexa.connectors.simulated.factory import SimulatedFactory


@dataclass(frozen=True)
class _Row:
    tag: str
    ts: datetime
    value: object
    quality: object
    unit: str | None


def history_tag(equipment_id: str, tag: str) -> str:
    return f"{equipment_id}.{tag}"


class SimulatedHistorianTransport:
    def __init__(
        self,
        factory: SimulatedFactory,
        *,
        ticks: int,
        fail_on_page: int | None = None,
        fail_times: int | None = 1,
        fail_category: str = "server_unavailable",
        fail_retriable: bool = True,
        duplicate_every: int | None = None,
        conflict_every: int | None = None,
        outside_window_rows: bool = False,
        unapproved_rows: bool = False,
        naive_timestamps: bool = False,
        drop_ticks: Collection[int] = (),
        fahrenheit: bool = False,
        reverse_pages: bool = False,
        loop_cursor: bool = False,
    ) -> None:
        self._fail_on_page = fail_on_page
        self.fail_times = fail_times  # None = fail forever; mutable so tests can "repair" it
        self._fail_category = fail_category
        self._fail_retriable = fail_retriable
        self._dup = duplicate_every
        self._conflict = conflict_every
        self._outside = outside_window_rows
        self._unapproved = unapproved_rows
        self._naive = naive_timestamps
        self._reverse = reverse_pages
        self._loop = loop_cursor
        self.calls = 0
        self.closed = False
        dropped = frozenset(drop_ticks)
        self._rows: list[_Row] = []
        start = factory.start
        step = factory.step
        for m in factory.measurements(ticks):
            assert isinstance(m.timestamp, str)  # noqa: S101 - the factory always emits ISO strings
            ts = datetime.fromisoformat(m.timestamp.replace("Z", "+00:00"))
            if round((ts - start) / step) in dropped:
                continue
            value, unit = m.value, m.unit
            if fahrenheit and m.tag_id == "temperature" and isinstance(value, int | float):
                value, unit = value * 9.0 / 5.0 + 32.0, "degF"
            self._rows.append(
                _Row(history_tag(m.equipment_id, m.tag_id), ts, value, m.source_quality, unit)
            )
        self._rows.sort(key=lambda r: (r.ts, r.tag))

    # -- helpers -----------------------------------------------------------------------------

    def _point(self, row: _Row) -> HistorianPoint:
        ts: object = row.ts.isoformat().replace("+00:00", "Z")
        if self._naive:
            ts = row.ts.replace(tzinfo=None).isoformat()
        return HistorianPoint(row.tag, ts, row.value, row.quality, row.unit)

    def _result_rows(self, tags: Collection[str], start: datetime, end: datetime) -> list[_Row]:
        base = [r for r in self._rows if r.tag in tags and start <= r.ts < end]
        out: list[_Row] = []
        if self._outside and base:
            first = base[0]
            out.append(_Row(first.tag, start - timedelta(seconds=10), 1.0, "GOOD", first.unit))
        for i, row in enumerate(base, start=1):
            out.append(row)
            if self._dup and i % self._dup == 0:
                out.append(row)
            if self._conflict and i % self._conflict == 0 and isinstance(row.value, int | float):
                out.append(_Row(row.tag, row.ts, row.value + 1000.0, row.quality, row.unit))
        if self._unapproved and base:
            last = base[-1]
            out.append(_Row("secret.unapproved_tag", last.ts, 42.0, "GOOD", None))
        return out

    # -- HistorianTransport ------------------------------------------------------------------

    def query_page(
        self,
        historian_tags: Sequence[str],
        start: datetime,
        end: datetime,
        cursor: str | None,
        page_size: int,
    ) -> HistorianPage:
        self.calls += 1
        if cursor is None or (self._loop and cursor == "loop"):
            offset = 0  # a buggy server that ignores its own cursor re-serves the first page
        elif cursor.startswith("off:") and cursor[4:].isdigit():
            offset = int(cursor[4:])
        else:
            raise HistorianTransportError("bad_cursor", retriable=False)
        failing_page = self._fail_on_page is not None and offset // page_size == self._fail_on_page
        if failing_page and (self.fail_times is None or self.fail_times > 0):
            if self.fail_times is not None:
                self.fail_times -= 1
            raise HistorianTransportError(self._fail_category, retriable=self._fail_retriable)
        rows = self._result_rows(set(historian_tags), start, end)
        chunk = rows[offset : offset + page_size]
        if self._reverse:
            chunk = chunk[::-1]
        more = offset + page_size < len(rows)
        next_cursor = None
        if more:
            next_cursor = "loop" if self._loop else f"off:{offset + page_size}"
        return HistorianPage(tuple(self._point(r) for r in chunk), next_cursor)

    def close(self) -> None:
        self.closed = True
