"""Observed reliability of a machine from its state history, and a *proposed* twin failure model.

Input: ``MachineStateSnapshot`` records (telemetry -> observed state). Output: honest summary
statistics and, only when the evidence is sufficient, a ``FailureProposal`` the engineer may
adopt. Nothing here is applied to a model automatically (the twin never fits itself from data).

Rules:
* ``UNKNOWN`` time is never DOWN. It is reported as unknown and excluded from the statistics.
* A DOWN episode counts only if it is fully observed (known state before and after it).
* Time-to-failure is WALL time from the end of one complete DOWN episode to the start of the next,
  because the twin's failure model runs on calendar time. A span that contains UNKNOWN time,
  planned MAINTENANCE or an incomplete DOWN episode is discarded, not guessed.
* Data from a synthetic source yields a proposal flagged ``synthetic``.
"""

from __future__ import annotations

import itertools
import statistics
from collections.abc import Sequence
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from pydantic import BaseModel, ConfigDict

from qorvexa.connectors.telemetry.machine_state import MachineState, MachineStateSnapshot
from qorvexa.industrial.digital_twin.contracts import Dist, DistKind, FailureModel

F = ConfigDict(frozen=True, extra="forbid")
MIN_SAMPLES: Final = 10
MIN_COVERAGE: Final = 0.8


class ObservedError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


class StateInterval(BaseModel):
    model_config = F
    state: MachineState
    start: datetime
    end: datetime

    @property
    def seconds(self) -> float:
        return (self.end - self.start).total_seconds()


class ObservedReliability(BaseModel):
    model_config = F
    equipment_id: str
    window_s: float
    seconds_by_state: dict[str, float]
    unknown_s: float
    coverage: float  # known time / window
    complete_down_episodes: int
    incomplete_down_episodes: int
    repair_s: tuple[float, ...]
    time_to_failure_s: tuple[float, ...]
    discarded_ttf_spans: int
    unplaceable_snapshots: int
    synthetic: bool
    availability: float | None  # known up time / (known up + known DOWN); None without known time


class FailureProposal(BaseModel):
    model_config = F
    equipment_id: str
    failure_model: FailureModel
    n_repairs: int
    n_ttf_samples: int
    coverage: float
    synthetic: bool
    requires_human_confirmation: bool = True
    assumptions: tuple[str, ...]


def build_intervals(
    snapshots: Sequence[MachineStateSnapshot], until: datetime
) -> tuple[tuple[StateInterval, ...], int]:
    """Consecutive same-state snapshots are merged. Returns (intervals, unplaceable_count)."""
    placed = [s for s in snapshots if s.state_timestamp is not None]
    unplaceable = len(snapshots) - len(placed)
    if len({s.equipment_id for s in placed}) > 1:
        raise ObservedError("MIXED_EQUIPMENT", "snapshots belong to more than one machine")
    times = [s.state_timestamp for s in placed if s.state_timestamp is not None]
    if any(b < a for a, b in itertools.pairwise(times)):
        raise ObservedError("UNSORTED", "snapshots must be ordered by state_timestamp")
    if times and until < times[-1]:
        raise ObservedError("UNTIL_BEFORE_DATA", "`until` is earlier than the last observation")
    out: list[StateInterval] = []
    for i, snap in enumerate(placed):
        start = times[i]
        end = times[i + 1] if i + 1 < len(placed) else until
        if end <= start:
            continue
        if out and out[-1].state is snap.state and out[-1].end == start:
            out[-1] = out[-1].model_copy(update={"end": end})
        else:
            out.append(StateInterval(state=snap.state, start=start, end=end))
    return tuple(out), unplaceable


def analyze_reliability(
    snapshots: Sequence[MachineStateSnapshot], until: datetime
) -> ObservedReliability:
    if not snapshots:
        raise ObservedError("NO_DATA", "no state snapshots")
    intervals, unplaceable = build_intervals(snapshots, until)
    if not intervals:
        raise ObservedError("NO_DATA", "no observation covers any time span")
    by_state: dict[str, float] = {}
    for iv in intervals:
        by_state[iv.state.value] = by_state.get(iv.state.value, 0.0) + iv.seconds
    window = (intervals[-1].end - intervals[0].start).total_seconds()
    unknown = by_state.get(MachineState.UNKNOWN.value, 0.0)
    repairs: list[float] = []
    ttfs: list[float] = []
    incomplete = discarded = 0
    last_end: datetime | None = None
    clean = True
    last = len(intervals) - 1
    for idx, iv in enumerate(intervals):
        if iv.state is not MachineState.DOWN:
            if iv.state in (MachineState.UNKNOWN, MachineState.MAINTENANCE):
                clean = False
            continue
        complete = (
            0 < idx < last
            and intervals[idx - 1].state is not MachineState.UNKNOWN
            and intervals[idx + 1].state is not MachineState.UNKNOWN
        )
        if not complete:
            incomplete += 1
            last_end, clean = None, True
            continue
        repairs.append(iv.seconds)
        if last_end is not None:
            if clean:
                ttfs.append((iv.start - last_end).total_seconds())
            else:
                discarded += 1
        last_end, clean = iv.end, True
    down = by_state.get(MachineState.DOWN.value, 0.0)
    up = sum(
        v
        for k, v in by_state.items()
        if k not in (MachineState.DOWN.value, MachineState.UNKNOWN.value, "MAINTENANCE")
    )
    return ObservedReliability(
        equipment_id=snapshots[0].equipment_id,
        window_s=window,
        seconds_by_state=by_state,
        unknown_s=unknown,
        coverage=(window - unknown) / window if window > 0 else 0.0,
        complete_down_episodes=len(repairs),
        incomplete_down_episodes=incomplete,
        repair_s=tuple(repairs),
        time_to_failure_s=tuple(ttfs),
        discarded_ttf_spans=discarded,
        unplaceable_snapshots=unplaceable,
        synthetic=any(s.synthetic for s in snapshots),
        availability=up / (up + down) if up + down > 0 else None,
    )


def _txt(x: float) -> str:
    d = Decimal(str(x)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    return format(d.normalize(), "f")


def propose_failure_model(
    obs: ObservedReliability, *, min_samples: int = MIN_SAMPLES, min_coverage: float = MIN_COVERAGE
) -> FailureProposal:
    """Exponential time-to-failure (mean of the observed samples) and a triangular repair time
    (min, median, max). Refuses when there is too little or too patchy evidence."""
    if min_samples < 2 or not 0 < min_coverage <= 1:
        raise ObservedError("INVALID_THRESHOLD", "min_samples >= 2 and 0 < min_coverage <= 1")
    if obs.coverage < min_coverage:
        raise ObservedError(
            "LOW_COVERAGE", f"only {obs.coverage:.0%} of the window has a known state"
        )
    if len(obs.repair_s) < min_samples or len(obs.time_to_failure_s) < min_samples:
        raise ObservedError(
            "INSUFFICIENT_DATA",
            f"{len(obs.repair_s)} repairs and {len(obs.time_to_failure_s)} time-to-failure "
            f"samples; need at least {min_samples} of each",
        )
    lo, hi = min(obs.repair_s), max(obs.repair_s)
    if lo <= 0:
        raise ObservedError("INVALID_DATA", "non-positive repair duration")
    repair = (
        Dist(kind=DistKind.DETERMINISTIC, unit="s", value=_txt(lo))
        if lo == hi
        else Dist(
            kind=DistKind.TRIANGULAR,
            unit="s",
            low=_txt(lo),
            mode=_txt(statistics.median(obs.repair_s)),
            high=_txt(hi),
        )
    )
    ttf = Dist(
        kind=DistKind.EXPONENTIAL, unit="s", mean=_txt(statistics.fmean(obs.time_to_failure_s))
    )
    assumptions = [
        "PROPOSAL derived from observed machine-state telemetry; not applied automatically",
        "time to failure is exponential (memoryless) with the observed wall-time mean",
        "repair is triangular from the observed min, median and max (a heuristic shape)",
        "UNKNOWN time was excluded, never treated as DOWN",
    ]
    if obs.synthetic:
        assumptions.append("SYNTHETIC source: reflects a simulator, not a real machine")
    return FailureProposal(
        equipment_id=obs.equipment_id,
        failure_model=FailureModel(time_to_failure=ttf, repair=repair),
        n_repairs=len(obs.repair_s),
        n_ttf_samples=len(obs.time_to_failure_s),
        coverage=obs.coverage,
        synthetic=obs.synthetic,
        assumptions=tuple(assumptions),
    )
