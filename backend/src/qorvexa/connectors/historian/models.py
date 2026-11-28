"""Historian query/response models.

Windows are half-open: ``start`` is inclusive and ``end`` is exclusive.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from qorvexa.connectors.telemetry.models import IDENTIFIER_PATTERN

MAX_APPROVED_TAGS: Final = 1000


@dataclass(frozen=True)
class ApprovedTag:
    """Maps one historian tag name to a QORVEXA series. Only approved tags are ever queried."""

    historian_tag: str
    factory_id: str
    equipment_id: str
    tag_id: str
    unit: str | None = None

    def __post_init__(self) -> None:
        if not self.historian_tag or len(self.historian_tag) > 256:
            raise ValueError("invalid historian_tag")
        if any(ord(c) < 32 or ord(c) == 127 for c in self.historian_tag):
            raise ValueError("invalid historian_tag")
        for v in (self.factory_id, self.equipment_id, self.tag_id):
            if not IDENTIFIER_PATTERN.fullmatch(v):
                raise ValueError(f"invalid identifier: {v!r}")


@dataclass(frozen=True)
class HistorianPoint:
    """One row as returned by a historian, untrusted. ``timestamp`` may be an ISO string,
    a datetime (naive or aware) or garbage; the telemetry processor decides what it is worth."""

    historian_tag: str
    timestamp: object
    value: object
    quality: object = None
    unit: str | None = None


@dataclass(frozen=True)
class HistorianPage:
    points: tuple[HistorianPoint, ...]
    next_cursor: str | None = None


@dataclass(frozen=True)
class TimeWindow:
    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        for d in (self.start, self.end):
            if d.tzinfo is None or d.utcoffset() is None:
                raise ValueError("window bounds must be timezone-aware")
        if self.start >= self.end:
            raise ValueError("window start must be before end")

    def contains(self, ts: datetime) -> bool:
        return self.start <= ts < self.end
