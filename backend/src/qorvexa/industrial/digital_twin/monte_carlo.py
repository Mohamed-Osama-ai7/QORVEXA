"""Monte Carlo analysis of a stochastic ``SimulationReport`` (brief section 8).

Turns the per-replication results into decision-oriented estimates: makespan percentiles,
probability of meeting a deadline (with a Wilson interval), expected downtime and unfinished
pieces. Everything is a conditional estimate of the MODEL under its stated assumptions, never a
prediction of the factory.

Rules that keep the numbers honest:

* A replication whose orders are not all finished inside the horizon is CENSORED. It counts as a
  deadline miss and sorts after every finished makespan, so a percentile is reported as ``None``
  ("beyond the horizon") when it falls inside the censored tail; it is never invented.
* Replications are independent given the seed; the intervals describe sampling error of the
  estimate only, not model error. With few replications the interval is wide and says so.
"""

from __future__ import annotations

import math
import statistics
from typing import Final

from pydantic import BaseModel, ConfigDict

from qorvexa.industrial.digital_twin.metrics import Metrics
from qorvexa.industrial.digital_twin.report import (
    ReportStatus,
    RunKind,
    SimulationReport,
)

F = ConfigDict(frozen=True, extra="forbid")
Z95: Final = 1.959963984540054
LOW_N: Final = 30  # below this the interval is flagged as wide
ESTIMATE_DISCLAIMER: Final = (
    "Conditional estimate from a model with stated assumptions; not a prediction of the factory."
)


class MonteCarloError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


class Proportion(BaseModel):
    model_config = F
    successes: int
    n: int
    estimate: float
    ci95: tuple[float, float]


def wilson(successes: int, n: int) -> Proportion:
    """Wilson score interval; behaves well at 0 and n successes and for small n."""
    if n <= 0 or not 0 <= successes <= n:
        raise MonteCarloError("INVALID_COUNTS", f"successes={successes}, n={n}")
    p = successes / n
    z2 = Z95 * Z95
    denom = 1 + z2 / n
    centre = (p + z2 / (2 * n)) / denom
    half = Z95 * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / denom
    return Proportion(
        successes=successes,
        n=n,
        estimate=p,
        ci95=(max(0.0, centre - half), min(1.0, centre + half)),
    )


def newcombe_difference(a: Proportion, b: Proportion) -> tuple[float, float, float]:
    """Newcombe hybrid-score interval for ``b - a`` (independent samples)."""
    la, ua = a.ci95
    lb, ub = b.ci95
    d = b.estimate - a.estimate
    lo = d - math.sqrt((b.estimate - lb) ** 2 + (ua - a.estimate) ** 2)
    hi = d + math.sqrt((ub - b.estimate) ** 2 + (a.estimate - la) ** 2)
    return d, lo, hi


class Percentiles(BaseModel):
    """Nearest-rank percentiles of makespan in seconds; ``None`` = beyond the horizon."""

    model_config = F
    p50: int | None
    p90: int | None
    p95: int | None


class MachineDowntime(BaseModel):
    model_config = F
    machine_id: str
    mean_down_s: float
    mean_failures: float


class MonteCarloSummary(BaseModel):
    model_config = F
    simulation_id: str
    model_sha256: str
    scenario_id: str | None
    replications: int
    finished: int  # replications where every order finished inside the horizon
    censored: int
    deadline_s: int | None
    deadline_source: str | None  # "explicit" | "latest order due date" | None
    p_deadline: Proportion | None
    makespan_s: Percentiles
    makespan_mean_s: float | None  # over finished replications only
    mean_down_s_total: float
    downtime_by_machine: tuple[MachineDowntime, ...]
    mean_unfinished_pieces: float
    p_any_late_order: Proportion | None
    p_order_late: dict[str, Proportion]
    notes: tuple[str, ...]
    disclaimer: str = ESTIMATE_DISCLAIMER


def _makespan(m: Metrics) -> int | None:
    """Completion time of the last order; ``None`` if any order is unfinished (censored)."""
    if m.unfinished_orders > 0 or not m.orders:
        return None
    times = [o.finished_at for o in m.orders]
    if any(t is None for t in times):
        return None
    return max(t for t in times if t is not None)


def _rank(sorted_vals: list[int], n_total: int, p: float) -> int | None:
    k = max(1, math.ceil(p * n_total))
    return sorted_vals[k - 1] if k <= len(sorted_vals) else None


def analyze(report: SimulationReport, *, deadline_s: int | None = None) -> MonteCarloSummary:
    """Summarise a report's replications. ``deadline_s`` defaults to the latest order due date
    when every order has one; otherwise no deadline probability is reported."""
    if report.status is ReportStatus.INVALID_INPUT or not report.replications:
        raise MonteCarloError("NO_RESULTS", "an invalid run has no replications to analyse")
    if deadline_s is not None and (
        isinstance(deadline_s, bool) or not isinstance(deadline_s, int) or deadline_s < 0
    ):
        raise MonteCarloError("INVALID_DEADLINE", "deadline_s must be a non-negative integer")
    reps = report.replications
    n = len(reps)
    notes: list[str] = []
    if report.kind is not RunKind.STOCHASTIC_ESTIMATE:
        notes.append("deterministic model: every replication is identical, so P is 0 or 1")
    elif n < LOW_N:
        notes.append(f"only {n} replications (< {LOW_N}): intervals are wide")
    bad = sorted({r.status.value for r in reps if r.status.value != "COMPLETED"})
    if bad:
        notes.append(f"replication statuses other than COMPLETED: {', '.join(bad)}")

    spans = [_makespan(r.metrics) for r in reps]
    finished_vals = sorted(s for s in spans if s is not None)
    censored = n - len(finished_vals)
    if censored:
        notes.append(f"{censored} replication(s) did not finish all orders: counted as misses")

    source: str | None = None
    if deadline_s is not None:
        source = "explicit"
    else:
        dues = [o.due for o in reps[0].metrics.orders]
        if dues and all(d is not None for d in dues):
            deadline_s = max(d for d in dues if d is not None)
            source = "latest order due date"
        else:
            notes.append("no deadline given and not every order has a due date: no P(deadline)")
    p_deadline = (
        wilson(sum(1 for s in spans if s is not None and s <= deadline_s), n)
        if deadline_s is not None
        else None
    )

    down_total = [sum(mm.down_s for mm in r.metrics.machines) for r in reps]
    mids = sorted({mm.machine_id for r in reps for mm in r.metrics.machines})
    per_rep = [{mm.machine_id: mm for mm in r.metrics.machines} for r in reps]
    by_machine = tuple(
        MachineDowntime(
            machine_id=mid,
            mean_down_s=statistics.fmean(d[mid].down_s if mid in d else 0 for d in per_rep),
            mean_failures=statistics.fmean(d[mid].failures if mid in d else 0 for d in per_rep),
        )
        for mid in mids
    )
    unfinished_pieces = [
        r.metrics.conservation.ordered - r.metrics.completed - r.metrics.scrapped for r in reps
    ]

    order_ids = sorted({o.order_id for r in reps for o in r.metrics.orders})
    p_order: dict[str, Proportion] = {}
    for oid in order_ids:
        flags = [next((o.late for o in r.metrics.orders if o.order_id == oid), None) for r in reps]
        if all(f is not None for f in flags):
            p_order[oid] = wilson(sum(1 for f in flags if f), n)
    any_late: Proportion | None = None
    if p_order and len(p_order) == len(order_ids):
        any_late = wilson(
            sum(1 for r in reps if any(o.late for o in r.metrics.orders)),
            n,
        )

    return MonteCarloSummary(
        simulation_id=report.simulation_id,
        model_sha256=report.model_sha256,
        scenario_id=report.scenario_id,
        replications=n,
        finished=len(finished_vals),
        censored=censored,
        deadline_s=deadline_s,
        deadline_source=source,
        p_deadline=p_deadline,
        makespan_s=Percentiles(
            p50=_rank(finished_vals, n, 0.50),
            p90=_rank(finished_vals, n, 0.90),
            p95=_rank(finished_vals, n, 0.95),
        ),
        makespan_mean_s=statistics.fmean(finished_vals) if finished_vals else None,
        mean_down_s_total=statistics.fmean(down_total),
        downtime_by_machine=by_machine,
        mean_unfinished_pieces=statistics.fmean(unfinished_pieces),
        p_any_late_order=any_late,
        p_order_late=p_order,
        notes=tuple(notes),
    )


class DeadlineComparison(BaseModel):
    model_config = F
    baseline: MonteCarloSummary
    scenario: MonteCarloSummary
    deadline_s: int | None
    delta_p_deadline: float | None  # scenario - baseline
    delta_p_deadline_ci95: tuple[float, float] | None
    delta_p50_s: int | None
    delta_p90_s: int | None
    delta_p95_s: int | None
    delta_mean_down_s: float
    delta_unfinished_pieces: float
    verdict: str  # descriptive, never a recommendation
    notes: tuple[str, ...]


def _diff(a: int | None, b: int | None) -> int | None:
    return None if a is None or b is None else b - a


def compare_runs(
    baseline: SimulationReport, scenario: SimulationReport, *, deadline_s: int | None = None
) -> DeadlineComparison:
    """Baseline vs scenario on the SAME deadline. Lineage and run parameters must match."""
    if scenario.baseline_model_sha256 != baseline.model_sha256:
        raise MonteCarloError("LINEAGE_MISMATCH", "scenario was not derived from this baseline")
    if baseline.kind is not scenario.kind:
        raise MonteCarloError("KIND_MISMATCH", "different run kinds cannot be compared")
    if baseline.parameters.seed != scenario.parameters.seed or (
        baseline.parameters.replications != scenario.parameters.replications
    ):
        raise MonteCarloError("PARAMETER_MISMATCH", "use the same seed and replication count")
    a = analyze(baseline, deadline_s=deadline_s)
    # One deadline for both runs: an explicit value, else the BASELINE's (a scenario that edits
    # due dates must not move the goalposts).
    b = analyze(scenario, deadline_s=a.deadline_s)
    notes = ["independent-sample interval: it ignores any correlation, so it is conservative"]
    d = lo = hi = None
    verdict = "no deadline: probability not compared"
    if a.p_deadline is not None and b.p_deadline is not None:
        d, lo, hi = newcombe_difference(a.p_deadline, b.p_deadline)
        if lo > 0:
            verdict = "scenario is MORE likely to meet the deadline (interval excludes 0)"
        elif hi < 0:
            verdict = "scenario is LESS likely to meet the deadline (interval excludes 0)"
        else:
            verdict = "difference not distinguishable from sampling noise at these replications"
    return DeadlineComparison(
        baseline=a,
        scenario=b,
        deadline_s=a.deadline_s,
        delta_p_deadline=d,
        delta_p_deadline_ci95=(lo, hi) if lo is not None and hi is not None else None,
        delta_p50_s=_diff(a.makespan_s.p50, b.makespan_s.p50),
        delta_p90_s=_diff(a.makespan_s.p90, b.makespan_s.p90),
        delta_p95_s=_diff(a.makespan_s.p95, b.makespan_s.p95),
        delta_mean_down_s=b.mean_down_s_total - a.mean_down_s_total,
        delta_unfinished_pieces=b.mean_unfinished_pieces - a.mean_unfinished_pieces,
        verdict=verdict,
        notes=tuple(notes),
    )
