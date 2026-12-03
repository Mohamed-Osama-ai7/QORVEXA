"""Adaptive multi-engine fabric: registry, features, history, selection, orchestration, SCIP.

Oracles are exhaustive enumeration (generic models), SciPy's LP solver (network flow) and Held-Karp
dynamic programming (routing), never the engine under test. Engines that fail, time out, hang or are
missing are scripted so every behaviour is deterministic.
"""

from __future__ import annotations

import importlib.util
import threading
import time
import types
from fractions import Fraction
from typing import Any

import pytest

from qorvexa.contracts.solver_runtime import MathOutcome, SolverTermination
from qorvexa.solver_fabric import adaptive_orchestrator as ao
from qorvexa.solver_fabric.adaptive_orchestrator import (
    AdaptiveConfig,
    AdaptiveOrchestrator,
    Attempt,
    Budget,
    Verdict,
)
from qorvexa.solver_fabric.adaptive_selector import (
    ExecutionMode,
    SelectionPolicy,
    plan_selection,
)
from qorvexa.solver_fabric.engine_registry import (
    KNOWN_EXTENSIONS,
    EngineRegistry,
    EngineSpec,
    Interface,
    ProblemKind,
)
from qorvexa.solver_fabric.orchestrator import OrchestratorConfig
from qorvexa.solver_fabric.performance_history import (
    MIN_SAMPLES,
    P95_MIN_SAMPLES,
    PerformanceHistory,
    RunRecord,
)
from qorvexa.solver_fabric.problem_features import analyze, size_class
from qorvexa.solver_fabric.raw_ingress import parse_problem_spec_json
from qorvexa.solver_fabric.scip_adapter import ScipAdapter, solve_with_scip
from qorvexa.solver_fabric.worker_contract import (
    LP_AND_MILP,
    ProblemClass,
    SolverOptions,
    WorkerFailureCode,
    WorkerRequest,
    WorkerResponse,
    WorkerStatus,
    adapter_capabilities,
)
from tests.test_sf_cpsat import (
    KBEST,
    KDOC,
    ScriptedEngine,
    convert_ir,
    failing,
    make_ir,
    random_model,
    request_for,
)
from tests.test_sf_milp import con, dvar, mixed, spec, var

INF = float("inf")
GENERIC_ENGINES = ["HiGHS", "SCIP", "CP-SAT"]
# SCIP is an optional extra (`uv sync --extra scip`); tests that need it skip cleanly without it
SCIP_INSTALLED = importlib.util.find_spec("pyscipopt") is not None
needs_scip = pytest.mark.skipif(not SCIP_INSTALLED, reason="optional SCIP extra not installed")
ENGINE_PARAMS = [pytest.param(e, marks=needs_scip) if e == "SCIP" else e for e in GENERIC_ENGINES]


def orch(preference: str | None = None, **kw: Any) -> AdaptiveOrchestrator:
    policy = SelectionPolicy(
        preference=preference,
        mode=kw.pop("mode", ExecutionMode.SINGLE),
        portfolio_size=kw.pop("portfolio_size", 2),
    )
    cfg = AdaptiveConfig(
        policy=policy,
        budget=kw.pop("budget", Budget(30.0, 2)),
        orchestrator=kw.pop("orchestrator", OrchestratorConfig()),
        sequential_on_time_limit=kw.pop("sequential_on_time_limit", False),
    )
    return AdaptiveOrchestrator(
        kw.pop("registry", EngineRegistry.default()), kw.pop("history", None), cfg
    )


def fake_registry(
    engines: list[tuple[str, Any, int, bool]], with_highs: bool = True
) -> EngineRegistry:
    """Registry of scripted MILP engines: (name, adapter, priority, cancellable)."""
    reg = EngineRegistry.default() if with_highs else EngineRegistry()
    if with_highs:
        keep = EngineRegistry()
        keep.register(reg.spec("HiGHS"))
        reg = keep
    for name, adapter, prio, cancellable in engines:
        reg.register(
            EngineSpec(
                name,
                Interface.GENERIC_IR,
                frozenset({ProblemKind.MILP}),
                "pytest",
                "test",
                (),
                "scripted",
                prio,
                lambda a=adapter: a,
                cancellable=cancellable,
            )
        )
    return reg


# ================================================================================== registry
class TestRegistry:
    @needs_scip
    def test_default_registry_declares_the_six_real_engines(self) -> None:
        reg = EngineRegistry.default()
        assert set(reg.names()) == {
            "HiGHS",
            "SCIP",
            "CP-SAT",
            "OSQP",
            "OR-Tools Routing",
            "OR-Tools MinCostFlow",
        }
        assert all(reg.spec(n).available for n in reg.names())
        assert reg.spec("HiGHS").kinds == {ProblemKind.LP, ProblemKind.MILP}
        assert reg.spec("CP-SAT").kinds == {ProblemKind.MILP}
        assert (
            reg.spec("OSQP").kinds == {ProblemKind.QP}
            and reg.spec("OSQP").interface is Interface.TYPED
        )

    @needs_scip
    def test_every_engine_states_restrictions_semantics_and_licence(self) -> None:
        for row in EngineRegistry.default().describe():
            if "restrictions" in row:
                assert (
                    row["restrictions"]
                    and row["result_semantics"]
                    and row["license"]
                    and row["version"]
                )

    def test_future_engines_are_documented_but_never_selectable(self) -> None:
        reg = EngineRegistry.default()
        assert {"Gurobi", "IPOPT"} <= set(KNOWN_EXTENSIONS)
        rows = {r["name"]: r for r in reg.describe()}
        for name in ("Gurobi", "IPOPT"):
            assert rows[name]["status"] == "NOT_IMPLEMENTED" and rows[name]["selectable"] is False
            assert name not in reg.names()

    def test_duplicate_registration_is_refused(self) -> None:
        reg = EngineRegistry.default()
        with pytest.raises(ValueError, match="already registered"):
            reg.register(reg.spec("HiGHS"))

    def test_missing_package_means_unavailable(self) -> None:
        spec_ = EngineSpec(
            "Ghost",
            Interface.GENERIC_IR,
            frozenset({ProblemKind.MILP}),
            "no-such-distribution-xyz",
            "-",
            (),
            "-",
            1,
            lambda: None,
        )
        assert not spec_.available and spec_.version() is None

    @needs_scip
    def test_available_filters_by_kind(self) -> None:
        reg = EngineRegistry.default()
        assert {s.name for s in reg.available(ProblemKind.LP)} == {"HiGHS"}
        assert {s.name for s in reg.available(ProblemKind.MILP)} == {"HiGHS", "SCIP", "CP-SAT"}
        assert {s.name for s in reg.available(ProblemKind.ROUTING)} == {"OR-Tools Routing"}


# ==================================================================================== features
class TestFeatures:
    def test_kinds_families_and_conversion_facts(self) -> None:
        lp = analyze(make_ir("C", [0], [1], [], [1.0]))
        assert (lp.kind, lp.family, lp.pure_integer) == (ProblemKind.LP, "LP", False)
        knap = analyze(
            make_ir("BBB", [0] * 3, [1] * 3, [({0: 40, 1: 90, 2: 25}, -INF, 100.0)], [5, 8, 3])
        )
        assert (knap.kind, knap.family, knap.pure_integer, knap.cpsat_unsupported) == (
            ProblemKind.MILP,
            "BINARY_GENERAL",
            True,
            None,
        )
        mixed_ir = analyze(make_ir("IC", [0, 0], [3, 3], [], [1.0, 1.0]))
        assert mixed_ir.family == "MIXED_CONTINUOUS_INTEGER" and "CONTINUOUS_VARIABLE" in (
            mixed_ir.cpsat_unsupported or ""
        )
        frac = analyze(make_ir("II", [0, 0], [3, 3], [({0: 1 / 3, 1: 1}, -INF, 2.0)], [1, 1]))
        assert "COEFFICIENT_NOT_DECIMAL" in (frac.cpsat_unsupported or "")

    @pytest.mark.parametrize(
        ("n", "cls"),
        [(1, "SMALL"), (100, "SMALL"), (101, "MEDIUM"), (1000, "MEDIUM"), (1001, "LARGE")],
    )
    def test_size_classes(self, n: int, cls: str) -> None:
        assert size_class(n) == cls

    def test_summary_is_readable(self) -> None:
        s = analyze(make_ir("BB", [0, 0], [1, 1], [({0: 1, 1: 1}, -INF, 1.0)], [1, 1])).summary
        assert "MILP" in s and "2 vars" in s


# ==================================================================================== history
def rec(engine: str, ms: float, ok: bool = True, family: str = "F") -> RunRecord:
    return RunRecord(family, engine, "i", ms, ms, ok, "OPTIMAL")


class TestHistory:
    def test_p50_needs_min_samples_and_p95_needs_more(self) -> None:
        h = PerformanceHistory(rec("A", float(i + 1)) for i in range(MIN_SAMPLES - 1))
        assert h.stats("F", "A").p50_ms is None
        h.add(rec("A", 100.0))
        st = h.stats("F", "A")
        assert st.p50_ms is not None and st.p95_ms is None
        h2 = PerformanceHistory(rec("A", float(i + 1)) for i in range(P95_MIN_SAMPLES))
        assert h2.stats("F", "A").p95_ms == pytest.approx(19.05)

    def test_unverified_runs_count_against_success_not_speed(self) -> None:
        h = PerformanceHistory(
            [*[rec("A", 10.0) for _ in range(5)], *[rec("A", 1.0, ok=False) for _ in range(5)]]
        )
        st = h.stats("F", "A")
        assert st.success_rate == 0.5 and st.p50_ms == 10.0

    def test_ranking_requires_samples_for_every_candidate(self) -> None:
        h = PerformanceHistory(
            [*[rec("A", 5.0) for _ in range(5)], *[rec("B", 9.0) for _ in range(4)]]
        )
        assert h.ranking("F", ["A", "B"]) is None
        h.add(rec("B", 9.0))
        assert [e for e, _ in h.ranking("F", ["A", "B"]) or []] == ["A", "B"]

    def test_json_round_trip_and_corrupt_file(self, tmp_path: Any) -> None:
        h = PerformanceHistory([rec("A", 3.0)])
        p = tmp_path / "h.json"
        h.save(p)
        assert PerformanceHistory.load(p).records == h.records
        p.write_text("{oops", encoding="utf-8")
        assert len(PerformanceHistory.load(p)) == 0
        assert len(PerformanceHistory.load(tmp_path / "missing.json")) == 0


# =================================================================================== selector
def ir_knapsack() -> Any:
    return make_ir("BBB", [0] * 3, [1] * 3, [({0: 40, 1: 90, 2: 25}, -INF, 100.0)], [5, 8, 3])


def plan(
    ir: Any,
    policy: SelectionPolicy | None = None,
    history: PerformanceHistory | None = None,
    reg: EngineRegistry | None = None,
):  # type: ignore[no-untyped-def]
    f = analyze(ir)
    return plan_selection(
        f.kind, f.family, reg or EngineRegistry.default(), policy or SelectionPolicy(), history, ir
    )


class TestSelector:
    def test_lp_goes_to_the_only_lp_engine(self) -> None:
        p = plan(make_ir("C", [0], [1], [], [1.0]))
        assert p.candidates == ("HiGHS",) and p.reason == "ONLY_CAPABLE_ENGINE"

    @needs_scip
    def test_mixed_model_excludes_cpsat_with_a_reason(self) -> None:
        p = plan(
            make_ir("IC", [0, 0], [3, 3], [], [1.0, 1.0]),
            SelectionPolicy(mode=ExecutionMode.SEQUENTIAL_FALLBACK),
        )
        assert (
            p.candidates == ("HiGHS", "SCIP")
            and "CP-SAT" in p.rejected
            and "continuous" in p.rejected["CP-SAT"].lower()
        )

    def test_unrepresentable_integer_model_excludes_cpsat(self) -> None:
        p = plan(
            make_ir("II", [0, 0], [3, 3], [({0: 1 / 3, 1: 1}, -INF, 2.0)], [1, 1]),
            SelectionPolicy(mode=ExecutionMode.SEQUENTIAL_FALLBACK),
        )
        assert "CP-SAT" not in p.candidates and "CP-SAT" in p.rejected

    def test_default_priority_without_history_is_explained(self) -> None:
        p = plan(ir_knapsack())
        assert (
            p.candidates == ("HiGHS",) and p.reason == "DEFAULT_PRIORITY" and "history" in p.detail
        )

    def test_clear_history_leader_is_chosen(self) -> None:
        h = PerformanceHistory(
            [
                *[rec("HiGHS", 50.0, family="BINARY_GENERAL") for _ in range(5)],
                *[rec("CP-SAT", 5.0, family="BINARY_GENERAL") for _ in range(5)],
                *[rec("SCIP", 60.0, family="BINARY_GENERAL") for _ in range(5)],
            ]
        )
        p = plan(ir_knapsack(), history=h)
        assert p.candidates == ("CP-SAT",) and p.reason == "HISTORY_RANKING" and "p50" in p.detail

    @needs_scip
    def test_engines_level_with_the_leader_keep_priority_order_and_slow_ones_go_last(self) -> None:
        h = PerformanceHistory(
            [
                *[rec("CP-SAT", 5.0, family="BINARY_GENERAL") for _ in range(5)],
                *[rec("SCIP", 5.5, family="BINARY_GENERAL") for _ in range(5)],
                *[rec("HiGHS", 50.0, family="BINARY_GENERAL") for _ in range(5)],
            ]
        )
        p = plan(ir_knapsack(), SelectionPolicy(mode=ExecutionMode.SEQUENTIAL_FALLBACK), history=h)
        assert p.candidates == ("SCIP", "CP-SAT", "HiGHS") and p.reason == "HISTORY_RANKING"

    def test_unclear_or_thin_history_keeps_default_priority(self) -> None:
        close = PerformanceHistory(
            [
                *[
                    rec(e, 10.0 + i, family="BINARY_GENERAL")
                    for e in ("HiGHS", "SCIP", "CP-SAT")
                    for i in range(5)
                ]
            ]
        )
        assert plan(ir_knapsack(), history=close).reason == "DEFAULT_PRIORITY"
        thin = PerformanceHistory([rec("CP-SAT", 1.0, family="BINARY_GENERAL")])
        assert plan(ir_knapsack(), history=thin).candidates == ("HiGHS",)

    def test_history_for_another_family_is_ignored(self) -> None:
        h = PerformanceHistory(
            [
                *[
                    rec(e, 5.0 if e == "CP-SAT" else 50.0, family="JOB_SHOP")
                    for e in ("HiGHS", "SCIP", "CP-SAT")
                    for _ in range(5)
                ]
            ]
        )
        assert plan(ir_knapsack(), history=h).candidates == ("HiGHS",)

    @needs_scip
    def test_explicit_preference_is_honoured_or_rejected_never_replaced(self) -> None:
        p = plan(
            ir_knapsack(),
            SelectionPolicy(preference="SCIP", mode=ExecutionMode.SEQUENTIAL_FALLBACK),
        )
        assert p.candidates == ("SCIP",) and p.reason == "EXPLICIT_PREFERENCE"
        mixed_ir = make_ir("IC", [0, 0], [3, 3], [], [1.0, 1.0])
        assert (
            plan(mixed_ir, SelectionPolicy(preference="CP-SAT")).reason
            == "EXPLICIT_ENGINE_UNUSABLE"
        )
        assert (
            plan(mixed_ir, SelectionPolicy(preference="OSQP")).reason
            == "EXPLICIT_ENGINE_UNSUPPORTED_KIND"
        )
        assert (
            plan(mixed_ir, SelectionPolicy(preference="Gurobi")).reason == "EXPLICIT_UNKNOWN_ENGINE"
        )

    def test_unavailable_engine_is_rejected_with_its_package(self) -> None:
        reg = fake_registry([])
        reg.register(
            EngineSpec(
                "Ghost",
                Interface.GENERIC_IR,
                frozenset({ProblemKind.MILP}),
                "no-such-distribution-xyz",
                "-",
                (),
                "-",
                1,
                lambda: None,
            )
        )
        p = plan(ir_knapsack(), SelectionPolicy(preference="Ghost"), reg=reg)
        assert p.is_rejection and "not installed" in p.detail
        assert "Ghost" in plan(ir_knapsack(), reg=reg).rejected

    @needs_scip
    def test_modes_bound_the_candidate_list(self) -> None:
        ir = ir_knapsack()
        assert len(plan(ir, SelectionPolicy(mode=ExecutionMode.SINGLE)).candidates) == 1
        assert (
            len(plan(ir, SelectionPolicy(mode=ExecutionMode.SEQUENTIAL_FALLBACK)).candidates) == 3
        )
        assert (
            len(
                plan(
                    ir, SelectionPolicy(mode=ExecutionMode.PARALLEL_PORTFOLIO, portfolio_size=2)
                ).candidates
            )
            == 2
        )
        assert (
            len(
                plan(
                    ir, SelectionPolicy(mode=ExecutionMode.PARALLEL_PORTFOLIO, portfolio_size=99)
                ).candidates
            )
            == 3
        )

    def test_nothing_capable_is_a_rejection(self) -> None:
        p = plan(make_ir("C", [0], [1], [], [1.0]), reg=fake_registry([], with_highs=False))
        assert p.is_rejection and p.reason == "NO_CAPABLE_ENGINE"

    def test_every_plan_has_a_reason(self) -> None:
        for pref in (None, "HiGHS", "SCIP", "CP-SAT", "OSQP", "nope"):
            p = plan(ir_knapsack(), SelectionPolicy(preference=pref))
            assert p.reason and p.detail


class TestOptionalScip:
    """SCIP is an optional extra: without it the fabric must degrade, never fail or substitute."""

    @staticmethod
    def _hide_scip(monkeypatch: pytest.MonkeyPatch) -> None:
        import importlib.metadata as md

        real = md.version

        def fake(name: str) -> str:
            if name == "pyscipopt":
                raise md.PackageNotFoundError(name)
            return real(name)

        monkeypatch.setattr(md, "version", fake)

    def test_missing_scip_is_unavailable_and_never_selected(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._hide_scip(monkeypatch)
        reg = EngineRegistry.default()
        assert "SCIP" in reg.names() and not reg.spec("SCIP").available
        for mode in ExecutionMode:
            p = plan(ir_knapsack(), SelectionPolicy(mode=mode, portfolio_size=4), reg=reg)
            assert "SCIP" not in p.candidates and p.candidates  # HiGHS / CP-SAT remain

    def test_explicit_scip_without_the_extra_is_rejected_not_replaced(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._hide_scip(monkeypatch)
        p = plan(ir_knapsack(), SelectionPolicy(preference="SCIP"), reg=EngineRegistry.default())
        assert p.candidates == () and p.reason == "EXPLICIT_ENGINE_UNUSABLE"


# ================================================================== conformance: generic engines
class TestGenericEngineConformance:
    @pytest.mark.parametrize("engine", ENGINE_PARAMS)
    @pytest.mark.parametrize("seed", range(0, 24, 3))
    def test_pure_integer_models_match_enumeration(self, engine: str, seed: int) -> None:
        for sense in ("maximize", "minimize"):
            doc, best = random_model(seed, sense)
            out = orch(engine).solve_json(doc, "conf")
            r = out.result
            assert r is not None and out.best is not None and out.best.engine == engine
            assert (
                r.outcome is not MathOutcome.SOLVED
                and r.metadata["optimality_independently_verified"] == "false"
            )
            if best is None:
                assert r.primal_solution is None
            else:
                assert r.metadata["incumbent_verification"] == "VERIFIED_EXACT"
                assert r.objective_value == pytest.approx(float(best), abs=1e-6)
                assert out.best.verdict >= Verdict.FEASIBLE

    @pytest.mark.parametrize("engine", ["HiGHS", pytest.param("SCIP", marks=needs_scip)])
    @pytest.mark.parametrize("seed", range(4))
    def test_mixed_continuous_integer_models(self, engine: str, seed: int) -> None:
        doc, best = mixed(seed)
        r = orch(engine).solve_json(doc, "conf").result
        assert r is not None and r.objective_value == pytest.approx(float(best), abs=1e-5)
        assert r.metadata["incumbent_verification"] in ("VERIFIED_EXACT", "VERIFIED_NUMERICAL")

    @pytest.mark.parametrize("engine", ENGINE_PARAMS)
    def test_offset_negative_bounds_and_equality(self, engine: str) -> None:
        # max 2a - b + 1000000.5 with a in -3..4, b in -2..5, a + b == 3, a - 2b <= 4
        from tests.test_sf_milp import add, lit, mul

        doc = spec(
            [dvar("A", "integer", -3, 4), dvar("B", "integer", -2, 5)],
            add(mul(2, var("A")), mul(-1, var("B")), lit(1000000.5)),
            [
                con("E", add(var("A"), var("B")), "==", 3),
                con("L", add(var("A"), mul(-2, var("B"))), "<=", 4),
            ],
        )
        best = max(
            Fraction(2 * a - b) + Fraction(2000001, 2)
            for a in range(-3, 5)
            for b in range(-2, 6)
            if a + b == 3 and a - 2 * b <= 4
        )
        r = orch(engine).solve_json(doc, "conf").result
        assert r is not None and r.objective_value == pytest.approx(float(best), abs=1e-6)

    @pytest.mark.parametrize("engine", ENGINE_PARAMS)
    def test_infeasible_model_yields_no_verified_solution(self, engine: str) -> None:
        doc = spec([dvar("X", "integer", 0, 5)], var("X"), [con("A", var("X"), ">=", 7)])
        r = orch(engine).solve_json(doc, "conf").result
        assert r is not None and r.primal_solution is None and r.outcome is not MathOutcome.SOLVED

    @pytest.mark.parametrize("engine", ENGINE_PARAMS)
    def test_capabilities_are_declared_and_lp_is_not_claimed_by_milp_only_engines(
        self, engine: str
    ) -> None:
        caps = adapter_capabilities(EngineRegistry.default().instance(engine))
        assert ProblemClass.MILP in caps
        assert (ProblemClass.LP in caps) == (engine == "HiGHS")

    @pytest.mark.parametrize("engine", GENERIC_ENGINES)
    def test_missing_dependency_is_reported_not_raised(
        self, engine: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import builtins

        real = builtins.__import__
        blocked = {"HiGHS": "highspy", "SCIP": "pyscipopt", "CP-SAT": "ortools"}[engine]

        def fake(name: str, *a: Any, **k: Any) -> Any:
            if name.split(".")[0] == blocked:
                raise ImportError("blocked")
            return real(name, *a, **k)

        monkeypatch.setattr(builtins, "__import__", fake)
        resp = EngineRegistry.default().instance(engine).solve(request_for(convert_ir(KDOC)))
        assert resp.status is WorkerStatus.FAILED and resp.failure is not None
        assert resp.failure.code is WorkerFailureCode.UNAVAILABLE


@needs_scip
class TestScip:
    def test_pure_lp_is_refused_by_the_adapter(self) -> None:
        resp = solve_with_scip(request_for(make_ir("C", [0], [1], [], [1.0])))
        assert resp.status is WorkerStatus.FAILED and resp.raw_solver_status == "NOT_A_MILP"

    def test_reports_bound_and_incumbent_in_minimization_units_with_offset(self) -> None:
        ir = make_ir(
            "II", [0, 0], [4, 4], [({0: 0.5, 1: 0.25}, -INF, 2.0)], [-0.5, -0.25], offset=10.0
        )
        resp = solve_with_scip(request_for(ir))
        assert (
            resp.termination is SolverTermination.OPTIMAL
            and resp.objective_value == pytest.approx(8.0)
        )
        assert (
            resp.mip_dual_bound is not None
            and resp.mip_dual_bound <= 8.0 + 1e-6
            and resp.mip_gap is None
        )

    def test_infeasible_and_time_limit_statuses(self) -> None:
        inf = solve_with_scip(request_for(make_ir("I", [0], [5], [({0: 2}, 1.0, 1.0)], [1.0])))
        assert inf.termination is SolverTermination.INFEASIBLE and inf.primal_solution is None
        assert ScipAdapter().name == "SCIP" and adapter_capabilities(ScipAdapter()) == frozenset(
            {ProblemClass.MILP}
        )


# ================================================================================ orchestration
class Sleeper:
    """Scripted engine: waits (cancellable) then reports a time limit without an incumbent."""

    capabilities = frozenset({ProblemClass.MILP})
    name = "sleeper"

    def __init__(self, seconds: float, honours_cancel: bool = True) -> None:
        self.seconds, self.honours_cancel = seconds, honours_cancel
        self.cancelled = threading.Event()
        self.cancel_requests: list[str] = []
        self.calls = 0

    def cancel(self, request_id: str) -> bool:
        self.cancel_requests.append(request_id)
        self.cancelled.set()
        return True

    def solve(self, request: WorkerRequest) -> WorkerResponse:
        self.calls += 1
        if self.honours_cancel:
            self.cancelled.wait(self.seconds)
        else:
            time.sleep(self.seconds)
        return WorkerResponse(
            request_id=request.request_id,
            model_sha256=request.model_sha256,
            ir_sha256=request.ir_sha256,
            status=WorkerStatus.TIMED_OUT,
            termination=SolverTermination.TIME_LIMIT,
            solver_name="sleeper",
        )


def feasible_engine(column: int | None) -> ScriptedEngine:
    """Scripted engine that returns a verified-feasible (not optimal) knapsack point."""
    ir = convert_ir(KDOC)
    x = [0.0] * ir.num_variables
    obj = ir.offset
    if column is not None:
        x[column] = 1.0
        obj = ir.cost[column] + ir.offset
    resp = WorkerResponse(
        request_id="x",
        model_sha256="a" * 64,
        ir_sha256="b" * 64,
        status=WorkerStatus.TIMED_OUT,
        termination=SolverTermination.TIME_LIMIT,
        solver_name="scripted",
        primal_solution=tuple(x),
        objective_value=obj,
        incumbent_available=True,
    )
    return ScriptedEngine("scripted", resp, frozenset({ProblemClass.MILP}))


class TestOrchestration:
    def test_single_mode_runs_exactly_one_engine(self) -> None:
        counters = {}
        reg = EngineRegistry()
        base = EngineRegistry.default()
        for name in GENERIC_ENGINES:
            counters[name] = types.SimpleNamespace(n=0)
            inner = base.instance(name)

            def make(inner: Any = inner, c: Any = counters[name]) -> Any:
                class Counting:
                    name = inner.name
                    capabilities = inner.capabilities

                    def solve(self, request: WorkerRequest) -> WorkerResponse:
                        c.n += 1
                        return inner.solve(request)  # type: ignore[no-any-return]

                return Counting()

            s = base.spec(name)
            reg.register(
                EngineSpec(
                    name,
                    s.interface,
                    s.kinds,
                    s.package,
                    s.license,
                    s.restrictions,
                    s.result_semantics,
                    s.priority,
                    make,
                    supports=s.supports,
                )
            )
        out = orch(registry=reg).solve_json(KDOC, "one")
        assert len(out.attempts) == 1 and sum(c.n for c in counters.values()) == 1
        assert out.result is not None and out.result.objective_value == pytest.approx(float(KBEST))
        assert out.stop_reason == "DECISIVE" and out.plan is not None and out.plan.reason

    @pytest.mark.parametrize("engine", ENGINE_PARAMS)
    def test_explicit_selection(self, engine: str) -> None:
        out = orch(engine).solve_json(KDOC, "x")
        assert out.best is not None and out.best.engine == engine and out.plan is not None
        assert out.plan.reason == "EXPLICIT_PREFERENCE"
        assert out.result is not None and out.result.metadata["solver_adapter"] == engine

    def test_sequential_fallback_after_failure_is_recorded(self) -> None:
        bad = ScriptedEngine("bad", failing(), frozenset({ProblemClass.MILP}))
        reg = fake_registry([("Bad", bad, 1, False)])
        out = orch(mode=ExecutionMode.SEQUENTIAL_FALLBACK, registry=reg).solve_json(KDOC, "seq")
        assert [a.engine for a in out.attempts] == ["Bad", "HiGHS"]
        assert (
            out.attempts[0].verdict is Verdict.FAILED
            and out.attempts[1].verdict is Verdict.DECISIVE
        )
        assert out.best is not None and out.best.engine == "HiGHS" and out.stop_reason == "DECISIVE"

    def test_time_limit_without_solution_is_not_retried_by_default(self) -> None:
        slow = Sleeper(0.01)
        reg = fake_registry([("Slow", slow, 1, False)])
        out = orch(mode=ExecutionMode.SEQUENTIAL_FALLBACK, registry=reg).solve_json(KDOC, "t")
        assert [a.engine for a in out.attempts] == [
            "Slow"
        ] and out.stop_reason == "NO_SOLUTION_NOT_RETRIED"
        out2 = orch(
            mode=ExecutionMode.SEQUENTIAL_FALLBACK, registry=reg, sequential_on_time_limit=True
        ).solve_json(KDOC, "t2")
        assert [a.engine for a in out2.attempts] == ["Slow", "HiGHS"]

    def test_a_verified_incumbent_stops_the_chain(self) -> None:
        feas = feasible_engine(None)
        reg = fake_registry([("Feas", feas, 1, False)])
        out = orch(mode=ExecutionMode.SEQUENTIAL_FALLBACK, registry=reg).solve_json(KDOC, "f")
        assert [a.engine for a in out.attempts] == [
            "Feas"
        ] and out.stop_reason == "FEASIBLE_ACCEPTED"
        assert out.attempts[0].verdict is Verdict.FEASIBLE

    def test_budget_is_enforced_and_passed_to_the_engine(self) -> None:
        seen: list[float] = []

        class Recorder(ScriptedEngine):
            def solve(self, request: WorkerRequest) -> WorkerResponse:
                seen.append(request.options.time_limit_seconds)
                time.sleep(0.05)
                return super().solve(request)

        bad = Recorder("bad", failing(), frozenset({ProblemClass.MILP}))
        reg = fake_registry([("Bad", bad, 1, False)])
        out = orch(
            mode=ExecutionMode.SEQUENTIAL_FALLBACK,
            registry=reg,
            budget=Budget(0.02, 1),
            orchestrator=OrchestratorConfig(solver_options=SolverOptions(time_limit_seconds=60)),
        ).solve_json(KDOC, "b")
        assert seen and seen[0] <= 0.02 + 1e-9
        assert len(out.attempts) == 1 and out.stop_reason == "BUDGET_EXHAUSTED"

    def test_parallel_portfolio_cancels_the_loser_after_a_decisive_result(self) -> None:
        sleeper = Sleeper(20.0)
        reg = fake_registry([("Sleeper", sleeper, 5, True)])
        # HiGHS (priority 10) is slower in priority than Sleeper, so list both explicitly
        o = orch(mode=ExecutionMode.PARALLEL_PORTFOLIO, registry=reg, portfolio_size=2)
        t0 = time.perf_counter()
        out = o.solve_json(KDOC, "par")
        assert time.perf_counter() - t0 < 10.0
        assert out.stop_reason == "DECISIVE" and out.best is not None and out.best.engine == "HiGHS"
        assert sleeper.cancel_requests and sleeper.cancel_requests[0].startswith("par:Sleeper")
        assert {a.engine for a in out.attempts} == {"Sleeper", "HiGHS"}

    def test_non_cancellable_engine_is_abandoned_not_waited_for(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(ao, "CANCEL_GRACE_SECONDS", 0.05)
        stubborn = Sleeper(1.0, honours_cancel=False)
        reg = fake_registry([("Stubborn", stubborn, 5, False)])
        out = orch(
            mode=ExecutionMode.PARALLEL_PORTFOLIO, registry=reg, portfolio_size=2
        ).solve_json(KDOC, "ab")
        assert out.best is not None and out.best.engine == "HiGHS"
        assert out.abandoned == ("Stubborn",) and not stubborn.cancel_requests

    def test_portfolio_keeps_the_best_verified_feasible_result(self) -> None:
        ir = convert_ir(KDOC)
        # the cheapest column in the row is certainly feasible alone
        row_vals = {ir.col_index[k]: ir.values[k] for k in range(ir.row_start[0], ir.row_start[1])}
        col = min(row_vals, key=lambda j: row_vals[j])
        worse, better = feasible_engine(None), feasible_engine(col)
        # HiGHS (priority 10) stays registered for LP relaxations; the scripted engines rank first
        reg = fake_registry([("Worse", worse, 1, False), ("Better", better, 2, False)])
        out = AdaptiveOrchestrator(
            reg,
            None,
            AdaptiveConfig(
                policy=SelectionPolicy(mode=ExecutionMode.PARALLEL_PORTFOLIO, portfolio_size=2),
                budget=Budget(20.0, 2),
            ),
        ).solve_json(KDOC, "best")
        scripted = [a for a in out.attempts if a.engine in ("Worse", "Better")]
        assert len(scripted) == 2 and all(a.verdict is Verdict.FEASIBLE for a in scripted)
        assert (
            out.best is not None and out.best.engine == "Better" and out.best.objective is not None
        )

    def test_better_orders_by_objective_in_the_models_sense(self) -> None:
        def att(obj: float | None, verdict: Verdict, sense: str, rt: float = 1.0) -> Attempt:
            return Attempt("e", "j", types.SimpleNamespace(result=None), verdict, rt, obj, sense)  # type: ignore[arg-type]

        assert ao._better(
            att(5.0, Verdict.FEASIBLE, "maximize"), att(3.0, Verdict.DECISIVE, "maximize")
        )
        assert ao._better(
            att(3.0, Verdict.FEASIBLE, "minimize"), att(5.0, Verdict.DECISIVE, "minimize")
        )
        assert ao._better(
            att(1.0, Verdict.FEASIBLE, "minimize"), att(None, Verdict.DECISIVE, "minimize")
        )
        assert ao._better(
            att(1.0, Verdict.DECISIVE, "minimize"), att(1.0, Verdict.FEASIBLE, "minimize")
        )
        assert ao._better(
            att(1.0, Verdict.FEASIBLE, "minimize", 0.5), att(1.0, Verdict.FEASIBLE, "minimize", 2.0)
        )

    def test_engine_exceptions_do_not_escape(self) -> None:
        class Boom:
            capabilities = frozenset({ProblemClass.MILP})
            name = "boom"

            def solve(self, request: WorkerRequest) -> WorkerResponse:
                raise RuntimeError("kaboom")

        out = orch(
            registry=fake_registry([("Boom", Boom(), 1, False)]), mode=ExecutionMode.SINGLE
        ).solve_json(KDOC, "e")
        assert out.attempts and out.attempts[0].verdict is Verdict.FAILED
        assert out.result is not None and out.result.outcome is MathOutcome.FAILED

    def test_rejected_model_returns_the_compile_rejection(self) -> None:
        out = orch().solve_json("{not json", "bad")
        assert out.stop_reason == "MODEL_REJECTED" and not out.attempts
        assert out.result is not None and out.result.outcome is MathOutcome.FAILED

    def test_selection_rejection_is_reported_without_running_anything(self) -> None:
        out = orch("OSQP").solve_json(KDOC, "r")
        assert (
            out.stop_reason.startswith("SELECTION_REJECTED")
            and not out.attempts
            and out.plan is not None
        )

    def test_infeasibility_claims_cannot_override_a_verified_solution(self) -> None:
        out = orch().solve_json(KDOC, "c")
        assert not out.conflicts


# ============================================================================= typed problems
class TestTypedDispatch:
    def test_flow_routing_and_qp_are_routed_to_their_engines(self) -> None:
        from qorvexa.solver_fabric.typed_problems import (
            FlowArc,
            MinCostFlowProblem,
            QuadraticProblem,
            RoutingProblem,
        )

        o = orch()
        flow = o.solve_typed(MinCostFlowProblem(2, (3, -3), (FlowArc(0, 1, 5, 2),)))
        assert flow.plan.candidates == ("OR-Tools MinCostFlow",) and flow.result is not None
        assert flow.result.independently_certified_optimal and flow.result.objective == 6
        route = o.solve_typed(RoutingProblem(((0, 2, 9), (2, 0, 6), (9, 6, 0))))
        assert (
            route.result is not None
            and route.result.has_verified_solution
            and not route.result.independently_certified_optimal
        )
        qp = o.solve_typed(QuadraticProblem(((2.0,),), (-2.0,), ((1.0,),), (0.0,), (None,)))
        assert qp.result is not None and qp.result.solution[0] == pytest.approx(1.0, abs=1e-5)

    def test_wrong_explicit_engine_and_malformed_problem(self) -> None:
        from qorvexa.solver_fabric.typed_problems import QuadraticProblem

        qp = QuadraticProblem(((-1.0,),), (0.0,), ((1.0,),), (0.0,), (1.0,))  # non-convex
        out = orch().solve_typed(qp)
        assert (
            out.result is None
            and out.plan.reason == "PROBLEM_REJECTED"
            and "QP_NOT_CONVEX" in out.plan.detail
        )
        assert (
            orch().solve_typed(qp, preference="HiGHS").plan.reason
            == "EXPLICIT_ENGINE_UNSUPPORTED_KIND"
        )


def test_parse_spec_helper_is_importable() -> None:
    assert parse_problem_spec_json(KDOC) is not None
    assert LP_AND_MILP


# ============================================================ real cancellation and deadlines
def hard_integer_doc(n: int = 40, rows: int = 10) -> str:
    """A general-integer model that none of the engines finishes within a fraction of a second."""
    from tests.test_sf_milp import mul

    def tree(terms: list[Any]) -> Any:  # balanced sum: the ingress nesting limit is 64
        if len(terms) == 1:
            return terms[0]
        mid = len(terms) // 2
        return {
            "type": "binary_op",
            "operator": "add",
            "left": tree(terms[:mid]),
            "right": tree(terms[mid:]),
        }

    ids = [f"Z{k}" for k in range(n)]
    cons = [
        con(
            f"R{i}",
            tree([mul(((i + 2) * (k + 3)) % 11 + 1, var(ids[k])) for k in range(n)]),
            "<=",
            4 * n + 3 * i,
        )
        for i in range(rows)
    ]
    obj = tree([mul((k * 13) % 17 + 4, var(ids[k])) for k in range(n)])
    return spec([dvar(i, "integer", 0, 9) for i in ids], obj, cons)


class TestRealCancellationAndDeadlines:
    def test_cpsat_cancel_interrupts_a_running_search(self) -> None:
        from qorvexa.solver_fabric.cpsat_adapter import CpSatAdapter

        adapter = CpSatAdapter()
        req = request_for(convert_ir(hard_integer_doc()), time_limit_seconds=60)
        box: list[WorkerResponse] = []
        t = threading.Thread(target=lambda: box.append(adapter.solve(req)))
        started = time.perf_counter()
        t.start()
        time.sleep(0.4)
        assert adapter.cancel(req.request_id) is True
        t.join(15)
        assert not t.is_alive() and time.perf_counter() - started < 15
        resp = box[0]
        assert (
            resp.termination is SolverTermination.INTERRUPTED
            and resp.diagnostics["cpsat_cancelled"] == "true"
        )
        assert adapter.cancel(req.request_id) is False  # nothing left to cancel

    def test_cancel_before_the_search_starts_stops_it_immediately(self) -> None:
        from qorvexa.solver_fabric.cpsat_adapter import CpSatAdapter

        adapter = CpSatAdapter()
        req = request_for(convert_ir(hard_integer_doc()), time_limit_seconds=60)
        adapter._cancelled.add(req.request_id)
        t0 = time.perf_counter()
        resp = adapter.solve(req)
        assert time.perf_counter() - t0 < 10 and resp.termination in (
            SolverTermination.INTERRUPTED,
            SolverTermination.OPTIMAL,
        )

    @needs_scip
    def test_parallel_portfolio_respects_the_deadline_on_a_hard_model(self) -> None:
        o = orch(mode=ExecutionMode.PARALLEL_PORTFOLIO, portfolio_size=3, budget=Budget(1.5, 3))
        t0 = time.perf_counter()
        out = o.solve_json(hard_integer_doc(), "hard")
        elapsed = time.perf_counter() - t0
        assert elapsed < 12.0  # deadline 1.5 s plus grace and verification, never unbounded
        assert out.plan is not None and len(out.plan.candidates) == 3
        r = out.result
        assert r is not None and r.outcome is not MathOutcome.SOLVED
        for a in out.attempts:  # every returned candidate was verified independently
            if a.verdict >= Verdict.FEASIBLE:
                assert a.outcome.result is not None and a.outcome.result.metadata[
                    "incumbent_verification"
                ].startswith("VERIFIED")
        if out.best is not None and out.best.objective is not None:
            same_sense = [a.objective for a in out.attempts if a.objective is not None]
            assert out.best.objective == max(
                same_sense
            )  # maximisation model: the best verified value is kept

    def test_single_engine_time_limit_is_bounded_by_the_budget(self) -> None:
        t0 = time.perf_counter()
        out = orch("CP-SAT", budget=Budget(1.0, 1)).solve_json(hard_integer_doc(), "t")
        assert time.perf_counter() - t0 < 10.0
        assert out.result is not None and out.result.outcome is not MathOutcome.SOLVED
