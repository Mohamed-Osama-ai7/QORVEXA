"""Read-only historian transport protocol.

One query operation and ``close``. There is no write, annotate, delete or tag-management operation.
Different historians expose different APIs, so a real adapter (REST, OPC UA HA, vendor SDK) is
written per product against an approved endpoint and implements only this protocol. Until such an
endpoint exists the connector is exercised against a simulated historian.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from qorvexa.connectors.historian.models import HistorianPage


class HistorianTransportError(Exception):
    """Query failure. ``category`` is short and secret-free; ``retriable`` guides the retry loop."""

    def __init__(self, category: str, *, retriable: bool = True) -> None:
        super().__init__(category)
        self.category = category
        self.retriable = retriable


class HistorianTransport(Protocol):
    def query_page(
        self,
        historian_tags: Sequence[str],
        start: datetime,
        end: datetime,
        cursor: str | None,
        page_size: int,
    ) -> HistorianPage: ...

    def close(self) -> None: ...
