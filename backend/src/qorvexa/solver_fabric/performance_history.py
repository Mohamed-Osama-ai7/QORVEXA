"""Benchmark-driven performance history.

A `PerformanceHistory` is a plain, versionable list of measured runs (family, engine, solve time,
whether the run ended with a verified solution, versions and configuration). Selection never
guesses from it: `stats` reports p50 only from `MIN_SAMPLES` runs and p95 only from
`P95_MIN_SAMPLES`; `ranking` returns an order only when EVERY candidate has enough samples.
Unverified runs (time limit without a verified incumbent, failures) count against an engine's
success rate, not as fast runs. No learned model is involved.
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

MIN_SAMPLES = 5
P95_MIN_SAMPLES = 20


@dataclass(frozen=True)
class RunRecord:
    family: str
    engine: str
    instance: str
    solve_ms: float
    total_ms: float
    verified: bool  # ended with a verified feasible (or certified) solution
    status: str
    objective: float | None = None
    versions: dict[str, str] = field(default_factory=dict)
    config: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EngineStats:
    runs: int
    verified_runs: int
    success_rate: float
    p50_ms: float | None  # over verified runs; None below MIN_SAMPLES
    p95_ms: float | None  # None below P95_MIN_SAMPLES


def _percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


class PerformanceHistory:
    def __init__(self, records: Iterable[RunRecord] = ()) -> None:
        self._records: list[RunRecord] = list(records)

    def __len__(self) -> int:
        return len(self._records)

    def add(self, record: RunRecord) -> None:
        self._records.append(record)

    @property
    def records(self) -> tuple[RunRecord, ...]:
        return tuple(self._records)

    def stats(self, family: str, engine: str) -> EngineStats:
        runs = [r for r in self._records if r.family == family and r.engine == engine]
        good = [r.solve_ms for r in runs if r.verified]
        return EngineStats(
            runs=len(runs),
            verified_runs=len(good),
            success_rate=(len(good) / len(runs)) if runs else 0.0,
            p50_ms=statistics.median(good) if len(good) >= MIN_SAMPLES else None,
            p95_ms=_percentile(good, 0.95) if len(good) >= P95_MIN_SAMPLES else None,
        )

    def ranking(self, family: str, engines: Iterable[str]) -> list[tuple[str, EngineStats]] | None:
        """Engines best first (success rate, then p50), or None unless all have enough samples."""
        table = [(e, self.stats(family, e)) for e in engines]
        if not table or any(s.runs < MIN_SAMPLES or s.p50_ms is None for _, s in table):
            return None
        return sorted(table, key=lambda t: (-t[1].success_rate, t[1].p50_ms or 0.0, t[0]))

    # -- persistence
    def to_json(self) -> str:
        return json.dumps({"records": [asdict(r) for r in self._records]}, indent=1)

    def save(self, path: Path) -> None:
        path.write_text(self.to_json() + "\n", encoding="utf-8")

    @classmethod
    def from_json(cls, text: str) -> PerformanceHistory:
        doc = json.loads(text)
        return cls(RunRecord(**r) for r in doc["records"])

    @classmethod
    def load(cls, path: Path) -> PerformanceHistory:
        """Empty history if the file is missing or corrupt (selection then uses its defaults)."""
        try:
            return cls.from_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, KeyError, TypeError):
            return cls()
