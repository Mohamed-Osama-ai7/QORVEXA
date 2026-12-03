"""The stored form of one session's understanding analysis (the ``understanding`` table body)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from qorvexa.industrial.ontology.adapters import UnderstandingLinks
from qorvexa.industrial.understanding import SourceDocument, UnderstandingReport
from qorvexa.industrial.understanding.clarification import ClarificationState


class UnderstandingRecord(BaseModel):
    """What survives a restart: the inputs (to rebuild the dialogue) and what was derived."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    schema_version: Literal[1] = 1
    factory_id: str
    documents: tuple[SourceDocument, ...]
    report: UnderstandingReport
    links: UnderstandingLinks | None
    clarification: ClarificationState


__all__ = ["UnderstandingRecord"]
