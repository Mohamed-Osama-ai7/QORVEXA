"""Scenario presets A-E and Monte Carlo analysis, checked against hand-computed values."""

# ruff: noqa: E501
from __future__ import annotations

import pytest

from qorvexa.industrial.digital_twin import (
    Buffer,
    Calendar,
    Dist,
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
    simulate_scenario,
)
from qorvexa.industrial.digital_twin.contracts import (
    AddBreakdown,
    AddMachine,
    AddPlannedDowntime,
    FailureModel,
    SetOrderQuantity,
    SetProcessingTime,
)
from qorvexa.industrial.digital_twin.monte_carlo import (
    MonteCarloError,
    analyze,
    compare_runs,
    newcombe_difference,
    wilson,
)
from qorvexa.industrial.digital_twin.presets import (
    PresetError,
    add_machine,
    demand_increase,
    machine_downtime,
    maintenance_alternatives,
    maintenance_window,
    processing_variability,
)

CONT = Calendar(calendar_id="cont", continuous=True)


def clock() -> str:
    return "2026-01-01T00:00:00+00:00"


def q(v: object, u: str = "s") -> Qty:
    return Qty(value=str(v), unit=u)


def tandem(n: int = 10, horizon: Qty | None = None, due: int = 1200) -> FactoryModel:
    return FactoryModel(
        model_id="tandem",
        factory_id="F1",
        horizon=horizon or q(1, "day"),
        machines=(
            Machine(machine_id="M1", calendar_id="cont"),
            Machine(machine_id="M2", calendar_id="cont"),
        ),
        buffers=(
            Buffer(buffer_id="B0", capacity="UNBOUNDED"),
            Buffer(buffer_id="B1", capacity=1),
        ),
        calendars=(CONT,),
        routings=(
            Routing(
                routing_id="R",
                operations=(
                    Operation(op_id="CUT", input_buffer="B0", machines=("M1",), processing=fixed("60", "s")),
                    Operation(op_id="WELD", input_buffer="B1", machines=("M2",), processing=fixed("100", "s")),
                ),
            ),
        ),
        products=(Product(product_id="A", routing_id="R"),),
        orders=(Order(order_id="O1", product_id="A", quantity=n, release_at=q(0), due_at=q(due)),),
    )  # fmt: skip


def stochastic(n: int = 20) -> FactoryModel:
    base = tandem(n)
    fail = FailureModel(
        time_to_failure=Dist(kind=DistKind.EXPONENTIAL, mean="10", unit="min"),
        repair=Dist(kind=DistKind.TRIANGULAR, low="2", mode="4", high="8", unit="min"),
    )
    tri = Dist(kind=DistKind.TRIANGULAR, low="48", mode="60", high="72", unit="s")
    ops = (
        base.routings[0].operations[0].model_copy(update={"processing": tri}),
        base.routings[0].operations[1],
    )
    return base.model_copy(
        update={
            "machines": (
                Machine(machine_id="M1", calendar_id="cont"),
                Machine(machine_id="M2", calendar_id="cont", failures=fail),
            ),
            "routings": (Routing(routing_id="R", operations=ops),),
        }
    )


def makespan(model: FactoryModel, scenario=None) -> int:  # type: ignore[no-untyped-def]
    rep = (
        simulate(model, clock=clock)
        if scenario is None
        else simulate_scenario(model, scenario, clock=clock)
    )
    finished = rep.metrics.orders[0].finished_at
    assert finished is not None
    return finished


# ------------------------------------------------------------------------------ presets
class TestPresets:
    def test_baseline_reference(self) -> None:
        assert makespan(tandem()) == 60 + 10 * 100  # M2 is the bottleneck

    def test_a_downtime_delays_bottleneck(self) -> None:
        base = tandem()
        s = machine_downtime(base, "M2", start_s=0, duration_s=500)
        assert isinstance(s.changes[0], AddBreakdown)
        assert makespan(base, s) == 500 + 10 * 100

    def test_b_demand_rounds_up_exactly(self) -> None:
        base = tandem(10)
        up = demand_increase(base, 25)
        assert isinstance(up.changes[0], SetOrderQuantity)
        assert up.changes[0].quantity == 13  # ceil(12.5)
        assert demand_increase(base, -10).changes[0].quantity == 9  # type: ignore[union-attr]
        assert demand_increase(tandem(1), 1).changes[0].quantity == 2  # type: ignore[union-attr]
        assert makespan(base, up) == 60 + 13 * 100

    def test_c_maintenance_pauses_and_resumes(self) -> None:
        base = tandem()
        s = maintenance_window(base, "M2", start_s=200, duration_s=100)
        assert isinstance(s.changes[0], AddPlannedDowntime)
        assert makespan(base, s) == 60 + 10 * 100 + 100  # RESUME_REMAINING default

    def test_c_alternatives_are_distinct_and_ordered(self) -> None:
        base = tandem()
        alts = maintenance_alternatives(base, "M2", duration_s=100, starts_s=[0, 200, 5000])
        assert len({a.scenario_id for a in alts}) == 3
        # t=5000 is after the work ends: no effect; t=0 overlaps idle start only partly
        assert makespan(base, alts[2]) == 1060
        with pytest.raises(PresetError):
            maintenance_alternatives(base, "M2", duration_s=100, starts_s=[1, 1])

    def test_d_added_machine_relieves_bottleneck(self) -> None:
        base = tandem()
        s = add_machine(base, "M3", like="M2", operations=["WELD"])
        assert isinstance(s.changes[0], AddMachine)
        assert makespan(base, s) < makespan(base)
        with pytest.raises(PresetError):
            add_machine(base, "M2", like="M2", operations=["WELD"])  # duplicate id
        with pytest.raises(PresetError):
            add_machine(base, "M3", like="M2", operations=["NOPE"])

    def test_e_variability_preserves_mean(self) -> None:
        base = tandem()
        s = processing_variability(base, "WELD", spread_percent=20)
        d = s.changes[0]
        assert isinstance(d, SetProcessingTime)
        assert (d.processing.low, d.processing.mode, d.processing.high) == ("80", "100", "120")
        assert d.processing.unit == "s"
        e = processing_variability(base, "WELD", kind=DistKind.EXPONENTIAL).changes[0]
        assert isinstance(e, SetProcessingTime) and e.processing.mean == "100"

    def test_e_rejects_non_deterministic_source(self) -> None:
        base = stochastic()
        with pytest.raises(PresetError) as e:
            processing_variability(base, "CUT")
        assert e.value.code == "NOT_DETERMINISTIC"

    def test_input_validation(self) -> None:
        base = tandem()
        for bad in (
            lambda: machine_downtime(base, "ZZ", start_s=0, duration_s=1),
            lambda: machine_downtime(base, "M1", start_s=-1, duration_s=1),
            lambda: machine_downtime(base, "M1", start_s=0, duration_s=0),
            lambda: demand_increase(base, 0),
            lambda: demand_increase(base, -95),
            lambda: processing_variability(base, "NOPE"),
            lambda: processing_variability(base, "WELD", spread_percent=0),
        ):
            with pytest.raises(PresetError):
                bad()

    def test_presets_do_not_mutate_baseline(self) -> None:
        base = tandem()
        before = base.model_dump_json()
        machine_downtime(base, "M2", start_s=0, duration_s=10)
        assert base.model_dump_json() == before


# ------------------------------------------------------------------------------ statistics
class TestStatistics:
    def test_wilson_known_values(self) -> None:
        w = wilson(5, 10)
        assert w.estimate == 0.5
        assert w.ci95[0] == pytest.approx(0.2366, abs=1e-3)
        assert w.ci95[1] == pytest.approx(0.7634, abs=1e-3)
        z2 = 1.959963984540054**2
        assert wilson(0, 10).ci95 == (0.0, pytest.approx(z2 / (10 + z2)))
        assert wilson(10, 10).ci95[1] == pytest.approx(1.0)

    def test_wilson_rejects_bad_counts(self) -> None:
        for s, n in ((1, 0), (-1, 5), (6, 5)):
            with pytest.raises(MonteCarloError):
                wilson(s, n)

    def test_newcombe_difference_brackets_estimate(self) -> None:
        a, b = wilson(20, 100), wilson(60, 100)
        d, lo, hi = newcombe_difference(a, b)
        assert d == pytest.approx(0.4) and lo < d < hi and lo > 0


# ------------------------------------------------------------------------------ monte carlo
class TestMonteCarlo:
    def test_deterministic_run_is_flagged(self) -> None:
        s = analyze(simulate(tandem(), clock=clock, replications=1))
        assert s.p_deadline is not None and s.p_deadline.estimate == 1.0  # 1060 <= 1200
        assert s.deadline_s == 1200 and s.deadline_source == "latest order due date"
        assert s.makespan_s.p50 == s.makespan_s.p95 == 1060
        assert any("deterministic" in n for n in s.notes)

    def test_percentiles_match_manual_nearest_rank(self) -> None:
        rep = simulate(stochastic(), seed=5, replications=40, clock=clock)
        s = analyze(rep, deadline_s=2000)
        spans = sorted(
            max(o.finished_at for o in r.metrics.orders if o.finished_at is not None)
            for r in rep.replications
        )
        assert s.finished == 40 and s.censored == 0
        assert s.makespan_s.p50 == spans[19] and s.makespan_s.p90 == spans[35]
        assert s.makespan_s.p95 == spans[37]
        assert s.p_deadline is not None
        assert s.p_deadline.successes == sum(1 for x in spans if x <= 2000)
        assert s.makespan_s.p50 <= s.makespan_s.p90 <= s.makespan_s.p95  # type: ignore[operator]
        assert s.mean_down_s_total > 0 and s.downtime_by_machine[1].machine_id == "M2"

    def test_censored_replications_count_as_misses(self) -> None:
        short = tandem(n=40, horizon=q(1000, "s"))  # cannot finish 40 x 100 s
        s = analyze(simulate(short, clock=clock, replications=1), deadline_s=10_000)
        assert s.censored == 1 and s.finished == 0
        assert s.p_deadline is not None and s.p_deadline.estimate == 0.0
        assert s.makespan_s.p50 is None and s.makespan_mean_s is None
        assert s.mean_unfinished_pieces > 0

    def test_reproducible(self) -> None:
        a = analyze(simulate(stochastic(), seed=1, replications=30, clock=clock), deadline_s=2000)
        b = analyze(simulate(stochastic(), seed=1, replications=30, clock=clock), deadline_s=2000)
        assert a == b

    def test_low_replication_note_and_bad_deadline(self) -> None:
        rep = simulate(stochastic(), seed=1, replications=5, clock=clock)
        assert any("wide" in n for n in analyze(rep, deadline_s=2000).notes)
        with pytest.raises(MonteCarloError):
            analyze(rep, deadline_s=-1)

    def test_no_deadline_when_orders_lack_due(self) -> None:
        base = tandem()
        no_due = base.model_copy(
            update={"orders": (base.orders[0].model_copy(update={"due_at": None}),)}
        )
        s = analyze(simulate(no_due, clock=clock))
        assert s.p_deadline is None and s.deadline_s is None


class TestComparison:
    def test_extra_machine_improves_deadline_probability(self) -> None:
        base = stochastic()
        sc = add_machine(base, "M3", like="M2", operations=["WELD"])
        kw = {"seed": 9, "replications": 60, "clock": clock}
        a = simulate(base, **kw)  # type: ignore[arg-type]
        b = simulate_scenario(base, sc, **kw)  # type: ignore[arg-type]
        deadline = analyze(a).makespan_s.p50
        assert deadline is not None
        c = compare_runs(a, b, deadline_s=deadline)
        assert c.deadline_s == deadline
        assert c.delta_p_deadline is not None and c.delta_p_deadline > 0
        assert c.delta_p50_s is not None and c.delta_p50_s < 0
        assert "MORE likely" in c.verdict

    def test_guards(self) -> None:
        base = stochastic()
        sc = machine_downtime(base, "M1", start_s=0, duration_s=60)
        a = simulate(base, seed=1, replications=12, clock=clock)
        with pytest.raises(MonteCarloError) as e:
            compare_runs(a, simulate_scenario(base, sc, seed=2, replications=12, clock=clock))
        assert e.value.code == "PARAMETER_MISMATCH"
        with pytest.raises(MonteCarloError) as e2:
            compare_runs(a, simulate(tandem(5), seed=1, replications=12, clock=clock))
        assert e2.value.code == "LINEAGE_MISMATCH"
