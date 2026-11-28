"""Observed reliability from machine-state history and the proposed failure model."""

# ruff: noqa: E501

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from qorvexa.connectors.telemetry.machine_state import MachineState, MachineStateSnapshot
from qorvexa.connectors.telemetry.models import DataQuality
from qorvexa.industrial.digital_twin import (
    Buffer,
    Calendar,
    DistKind,
    FactoryModel,
    Machine,
    Operation,
    Order,
    Product,
    Qty,
    Routing,
    fixed,
    simulate,
)
from qorvexa.industrial.digital_twin.observed import (
    ObservedError,
    analyze_reliability,
    build_intervals,
    propose_failure_model,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)
R, D, U, M, I_ = (
    MachineState.RUNNING,
    MachineState.DOWN,
    MachineState.UNKNOWN,
    MachineState.MAINTENANCE,
    MachineState.IDLE,
)


def snap(
    offset_s: float | None,
    state: MachineState,
    *,
    eq: str = "M1",
    synthetic: bool = False,
) -> MachineStateSnapshot:
    ts = None if offset_s is None else T0 + timedelta(seconds=offset_s)
    return MachineStateSnapshot(
        factory_id="F1",
        equipment_id=eq,
        state=state,
        state_timestamp=ts,
        last_update=ts,
        source=None,
        quality=DataQuality.GOOD,
        synthetic=synthetic,
    )


def at(s: float) -> datetime:
    return T0 + timedelta(seconds=s)


def timeline(*pairs: tuple[float, MachineState], **kw: bool) -> list[MachineStateSnapshot]:
    return [snap(o, st, **kw) for o, st in pairs]


class TestAnalysis:
    def test_hand_computed_episodes(self) -> None:
        snaps = timeline((0, R), (600, D), (700, R), (1500, D), (1560, R))
        o = analyze_reliability(snaps, at(2000))
        assert o.repair_s == (100.0, 60.0)
        assert o.time_to_failure_s == (800.0,)  # 700 -> 1500
        assert o.complete_down_episodes == 2 and o.incomplete_down_episodes == 0
        assert o.window_s == 2000.0 and o.coverage == 1.0
        assert o.seconds_by_state == {"RUNNING": 1840.0, "DOWN": 160.0}
        assert o.availability == pytest.approx(0.92)

    def test_unknown_is_never_down(self) -> None:
        snaps = timeline((0, R), (500, U), (900, R), (1000, D), (1100, R))
        o = analyze_reliability(snaps, at(1200))
        assert o.unknown_s == 400.0 and o.coverage == pytest.approx(1 - 400 / 1200)
        assert "DOWN" in o.seconds_by_state and o.seconds_by_state["DOWN"] == 100.0
        assert o.repair_s == (100.0,)

    def test_down_next_to_unknown_or_at_edges_is_incomplete(self) -> None:
        # starts DOWN (censored), DOWN followed by UNKNOWN, ends DOWN (censored)
        snaps = timeline((0, D), (100, R), (200, D), (300, U), (400, R), (500, D))
        o = analyze_reliability(snaps, at(600))
        assert o.complete_down_episodes == 0 and o.incomplete_down_episodes == 3
        assert o.repair_s == () and o.time_to_failure_s == ()

    def test_maintenance_or_unknown_between_failures_discards_the_ttf(self) -> None:
        snaps = timeline((0, R), (100, D), (150, R), (400, M), (500, R), (700, D), (760, R))
        o = analyze_reliability(snaps, at(900))
        assert o.repair_s == (50.0, 60.0)
        assert o.time_to_failure_s == () and o.discarded_ttf_spans == 1

    def test_incomplete_episode_between_resets_the_chain(self) -> None:
        snaps = timeline(
            (0, R), (100, D), (150, R), (300, D), (350, U), (400, R), (600, D), (640, R)
        )
        o = analyze_reliability(snaps, at(800))
        assert o.time_to_failure_s == ()  # the broken episode is not bridged

    def test_same_state_snapshots_merge(self) -> None:
        ivs, unplaceable = build_intervals(
            [*timeline((0, R), (60, R), (120, I_), (180, I_)), snap(None, U)], at(240)
        )
        assert [(i.state, i.seconds) for i in ivs] == [(R, 120.0), (I_, 120.0)]
        assert unplaceable == 1

    def test_input_validation(self) -> None:
        with pytest.raises(ObservedError) as e:
            analyze_reliability([], at(1))
        assert e.value.code == "NO_DATA"
        with pytest.raises(ObservedError) as e2:
            analyze_reliability(timeline((100, R), (50, D)), at(200))
        assert e2.value.code == "UNSORTED"
        with pytest.raises(ObservedError) as e3:
            analyze_reliability([snap(0, R), snap(10, R, eq="M2")], at(20))
        assert e3.value.code == "MIXED_EQUIPMENT"
        with pytest.raises(ObservedError) as e4:
            analyze_reliability(timeline((0, R), (100, D)), at(50))
        assert e4.value.code == "UNTIL_BEFORE_DATA"


def cycles(n: int, *, synthetic: bool = False) -> tuple[list[MachineStateSnapshot], datetime]:
    """n failures: RUNNING 1000 s then DOWN (100 + 10*i) s, finally RUNNING 1000 s."""
    out: list[MachineStateSnapshot] = [snap(0, R, synthetic=synthetic)]
    t = 0.0
    for i in range(n):
        t += 1000
        out.append(snap(t, D, synthetic=synthetic))
        t += 100 + 10 * i
        out.append(snap(t, R, synthetic=synthetic))
    return out, at(t + 1000)


class TestProposal:
    def test_proposal_matches_observed_statistics(self) -> None:
        snaps, until = cycles(12)
        obs = analyze_reliability(snaps, until)
        assert len(obs.repair_s) == 12 and len(obs.time_to_failure_s) == 11
        p = propose_failure_model(obs)
        assert p.requires_human_confirmation and not p.synthetic
        ttf, rep = p.failure_model.time_to_failure, p.failure_model.repair
        assert ttf.kind is DistKind.EXPONENTIAL and ttf.mean == "1000" and ttf.unit == "s"
        assert rep.kind is DistKind.TRIANGULAR
        assert (rep.low, rep.mode, rep.high) == ("100", "155", "210")  # 100..210, median 155
        assert any("not applied automatically" in a for a in p.assumptions)

    def test_constant_repair_becomes_deterministic(self) -> None:
        snaps: list[MachineStateSnapshot] = [snap(0, R)]
        t = 0.0
        for _ in range(11):
            t += 500
            snaps.append(snap(t, D))
            t += 50
            snaps.append(snap(t, R))
        p = propose_failure_model(analyze_reliability(snaps, at(t + 500)))
        assert p.failure_model.repair.kind is DistKind.DETERMINISTIC
        assert p.failure_model.repair.value == "50"

    def test_synthetic_flag_propagates(self) -> None:
        snaps, until = cycles(12, synthetic=True)
        p = propose_failure_model(analyze_reliability(snaps, until))
        assert p.synthetic and any("SYNTHETIC" in a for a in p.assumptions)

    def test_refuses_insufficient_or_patchy_evidence(self) -> None:
        snaps, until = cycles(5)
        with pytest.raises(ObservedError) as e:
            propose_failure_model(analyze_reliability(snaps, until))
        assert e.value.code == "INSUFFICIENT_DATA"
        snaps2, until2 = cycles(12)
        shift = 40_000.0  # a long UNKNOWN gap before the history starts
        patchy = [snap(0, U)] + [
            snap(shift + (x.state_timestamp - T0).total_seconds(), x.state)  # type: ignore[operator]
            for x in snaps2
        ]
        with pytest.raises(ObservedError) as e2:
            propose_failure_model(analyze_reliability(patchy, until2 + timedelta(seconds=shift)))
        assert e2.value.code == "LOW_COVERAGE"
        with pytest.raises(ObservedError) as e3:
            propose_failure_model(analyze_reliability(snaps2, until2), min_samples=1)
        assert e3.value.code == "INVALID_THRESHOLD"

    def test_proposal_runs_in_the_twin(self) -> None:
        snaps, until = cycles(12)
        fm = propose_failure_model(analyze_reliability(snaps, until)).failure_model
        cont = Calendar(calendar_id="c", continuous=True)
        model = FactoryModel(
            model_id="m",
            factory_id="F1",
            horizon=Qty(value="1", unit="day"),
            machines=(Machine(machine_id="M1", calendar_id="c", failures=fm),),
            buffers=(Buffer(buffer_id="B", capacity="UNBOUNDED"),),
            calendars=(cont,),
            routings=(
                Routing(
                    routing_id="R",
                    operations=(
                        Operation(
                            op_id="OP", input_buffer="B", machines=("M1",),
                            processing=fixed("60", "s"),
                        ),
                    ),
                ),
            ),
            products=(Product(product_id="P", routing_id="R"),),
            orders=(Order(order_id="O", product_id="P", quantity=20, release_at=Qty(value="0", unit="s")),),
        )  # fmt: skip
        rep = simulate(model, seed=1, replications=3, clock=lambda: "2026-01-01T00:00:00+00:00")
        assert rep.status.value != "INVALID_INPUT" and not rep.issues
