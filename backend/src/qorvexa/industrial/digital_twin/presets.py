"""Builders for the standard what-if scenarios (brief section 8, A-E).

Each builder returns an ordinary, validated ``Scenario`` bound to the baseline's hash; nothing is
simulated here and the baseline is never modified. All arithmetic is exact (integers/Decimal). A
builder describes a hypothetical change; it does not recommend it.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from qorvexa.industrial.digital_twin.contracts import (
    AddBreakdown,
    AddMachine,
    AddPlannedDowntime,
    Breakdown,
    Change,
    Dist,
    DistKind,
    FactoryModel,
    Interval,
    Qty,
    Scenario,
    SetOrderQuantity,
    SetProcessingTime,
)
from qorvexa.industrial.digital_twin.validation import model_sha256

MAX_CHANGES = 100  # the Scenario contract's limit


class PresetError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


def _seconds(value: int) -> Qty:
    return Qty(value=str(value), unit="s")


def _scenario(
    baseline: FactoryModel, scenario_id: str, description: str, changes: Sequence[Change]
) -> Scenario:
    if not changes:
        raise PresetError("NO_CHANGES", "the preset produced no changes")
    if len(changes) > MAX_CHANGES:
        raise PresetError("TOO_MANY_CHANGES", f"{len(changes)} changes exceed {MAX_CHANGES}")
    return Scenario(
        scenario_id=scenario_id,
        description=description,
        baseline_model_sha256=model_sha256(baseline),
        changes=tuple(changes),
    )


def _require_machine(baseline: FactoryModel, machine_id: str) -> None:
    if machine_id not in {m.machine_id for m in baseline.machines}:
        raise PresetError("UNKNOWN_MACHINE", machine_id)


def _positive(name: str, value: int, *, allow_zero: bool = False) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PresetError("INVALID_VALUE", f"{name} must be an integer number of seconds")
    if value < 0 or (value == 0 and not allow_zero):
        raise PresetError("INVALID_VALUE", f"{name} must be {'>= 0' if allow_zero else '> 0'}")


# ---- A: machine downtime -------------------------------------------------------------------


def machine_downtime(
    baseline: FactoryModel,
    machine_id: str,
    *,
    start_s: int,
    duration_s: int,
    scenario_id: str | None = None,
) -> Scenario:
    """Scenario A: a critical machine is unavailable for ``duration_s`` from ``start_s``."""
    _require_machine(baseline, machine_id)
    _positive("start_s", start_s, allow_zero=True)
    _positive("duration_s", duration_s)
    change = AddBreakdown(
        breakdown=Breakdown(
            machine_id=machine_id, at=_seconds(start_s), duration=_seconds(duration_s)
        )
    )
    return _scenario(
        baseline,
        scenario_id or f"downtime-{machine_id}-{start_s}-{duration_s}",
        f"{machine_id} is unavailable for {duration_s} s starting at t={start_s} s",
        [change],
    )


# ---- B: increased demand -------------------------------------------------------------------


def demand_increase(
    baseline: FactoryModel, percent: int, *, scenario_id: str | None = None
) -> Scenario:
    """Scenario B: every order quantity changes by ``percent`` %, rounded UP to whole pieces.

    Only quantities change; release times and due dates are untouched."""
    if isinstance(percent, bool) or not isinstance(percent, int) or percent == 0:
        raise PresetError("INVALID_VALUE", "percent must be a non-zero integer")
    if not -90 <= percent <= 1000:
        raise PresetError("INVALID_VALUE", "percent must be within [-90, 1000]")
    changes: list[Change] = []
    for order in baseline.orders:
        new_qty = -((-order.quantity * (100 + percent)) // 100)  # exact integer ceiling
        changes.append(SetOrderQuantity(order_id=order.order_id, quantity=max(1, new_qty)))
    return _scenario(
        baseline,
        scenario_id or f"demand-{percent:+d}pct",
        f"order quantities changed by {percent:+d}% (rounded up to whole pieces)",
        changes,
    )


# ---- C: maintenance scheduling -------------------------------------------------------------


def maintenance_window(
    baseline: FactoryModel,
    machine_id: str,
    *,
    start_s: int,
    duration_s: int,
    scenario_id: str | None = None,
) -> Scenario:
    """Scenario C: planned maintenance on ``machine_id`` during [start, start + duration)."""
    _require_machine(baseline, machine_id)
    _positive("start_s", start_s, allow_zero=True)
    _positive("duration_s", duration_s)
    change = AddPlannedDowntime(
        machine_id=machine_id,
        interval=Interval(start=_seconds(start_s), end=_seconds(start_s + duration_s)),
    )
    return _scenario(
        baseline,
        scenario_id or f"maintenance-{machine_id}-{start_s}",
        f"planned maintenance on {machine_id}: {duration_s} s starting at t={start_s} s",
        [change],
    )


def maintenance_alternatives(
    baseline: FactoryModel, machine_id: str, *, duration_s: int, starts_s: Sequence[int]
) -> tuple[Scenario, ...]:
    """One scenario per candidate start time (same machine, same duration)."""
    if not starts_s or len(set(starts_s)) != len(starts_s):
        raise PresetError("INVALID_VALUE", "starts_s must be non-empty and unique")
    return tuple(
        maintenance_window(baseline, machine_id, start_s=s, duration_s=duration_s) for s in starts_s
    )


# ---- D: additional production resource -----------------------------------------------------


def add_machine(
    baseline: FactoryModel,
    new_machine_id: str,
    *,
    like: str,
    operations: Sequence[str],
    scenario_id: str | None = None,
) -> Scenario:
    """Scenario D: add a machine modelled on ``like`` and make it eligible for ``operations``.

    The clone copies the calendar and the failure model of ``like`` (an assumption: the new unit
    is as reliable as the old one). Planned downtime is NOT copied: it belongs to the original.
    """
    _require_machine(baseline, like)
    if new_machine_id in {m.machine_id for m in baseline.machines}:
        raise PresetError("DUPLICATE_MACHINE", new_machine_id)
    known_ops = {op.op_id for r in baseline.routings for op in r.operations}
    missing = [o for o in operations if o not in known_ops]
    if not operations or missing:
        raise PresetError("UNKNOWN_OPERATION", ", ".join(missing) or "no operations given")
    source = next(m for m in baseline.machines if m.machine_id == like)
    clone = source.model_copy(
        update={"machine_id": new_machine_id, "name": f"{new_machine_id} (clone of {like})",
                "planned_downtime": ()}
    )  # fmt: skip
    change = AddMachine(machine=clone, eligible_for=tuple(operations))
    return _scenario(
        baseline,
        scenario_id or f"add-{new_machine_id}",
        f"add {new_machine_id} (clone of {like}) for {', '.join(operations)}",
        [change],
    )


# ---- E: variable processing time -----------------------------------------------------------


def _plain(d: Decimal) -> str:
    text = format(d.normalize(), "f")
    return text if "." not in text else text.rstrip("0").rstrip(".")


def processing_variability(
    baseline: FactoryModel,
    op_id: str,
    *,
    spread_percent: int = 20,
    kind: DistKind = DistKind.TRIANGULAR,
    scenario_id: str | None = None,
) -> Scenario:
    """Scenario E: make the per-piece processing time of ``op_id`` random, keeping its mean.

    TRIANGULAR: low/high = mean -/+ ``spread_percent`` %, mode = mean (symmetric, so the mean is
    unchanged). EXPONENTIAL: same mean, coefficient of variation 1 (very unpredictable). The mean is
    preserved before the engine's CEIL_TO_TICK rounding, which adds about half a tick of bias."""
    op = next((o for r in baseline.routings for o in r.operations if o.op_id == op_id), None)
    if op is None:
        raise PresetError("UNKNOWN_OPERATION", op_id)
    current = op.processing
    if current is None or current.kind is not DistKind.DETERMINISTIC or current.value is None:
        raise PresetError("NOT_DETERMINISTIC", f"{op_id} needs a deterministic processing time")
    mean = Decimal(current.value)
    if mean <= 0:
        raise PresetError("INVALID_VALUE", "processing time must be positive")
    if kind is DistKind.TRIANGULAR:
        if isinstance(spread_percent, bool) or not 1 <= spread_percent <= 90:
            raise PresetError("INVALID_VALUE", "spread_percent must be within [1, 90]")
        s = Decimal(spread_percent) / Decimal(100)
        dist = Dist(
            kind=DistKind.TRIANGULAR,
            unit=current.unit,
            low=_plain(mean * (1 - s)),
            mode=_plain(mean),
            high=_plain(mean * (1 + s)),
        )
        text = f"triangular +/-{spread_percent}% around the same mean"
    elif kind is DistKind.EXPONENTIAL:
        dist = Dist(kind=DistKind.EXPONENTIAL, unit=current.unit, mean=_plain(mean))
        text = "exponential with the same mean"
    else:
        raise PresetError("INVALID_VALUE", "kind must be TRIANGULAR or EXPONENTIAL")
    return _scenario(
        baseline,
        scenario_id or f"variability-{op_id}-{kind.value.lower()}",
        f"processing time of {op_id} becomes {text}",
        [SetProcessingTime(op_id=op_id, processing=dist)],
    )
