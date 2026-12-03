# ruff: noqa: E501, S311
"""CP-SAT integration: exact integer conversion, adapter, independent verification, routing.

Expected optima come from exhaustive enumeration with exact fractions, never from either solver.
Statuses a real solve cannot produce on demand (time limit, unknown, model invalid, lying values)
are produced with a scripted stand-in for ``ortools``' ``CpSolver`` so every test is deterministic.
"""

from __future__ import annotations

import itertools
import math
import random
from fractions import Fraction
from typing import Any

import pytest
from ortools.sat.python import cp_model

from qorvexa.contracts.solver_runtime import MathOutcome, SolverTermination
from qorvexa.solver_fabric import LPOrchestrator
from qorvexa.solver_fabric.canonical_lp import LoweredLP
from qorvexa.solver_fabric.cpsat_adapter import CpSatAdapter, solve_with_cpsat
from qorvexa.solver_fabric.cpsat_conversion import (
    COEFFICIENT_NOT_DECIMAL,
    CONTINUOUS_VARIABLE,
    DOMAIN_TOO_LARGE,
    EMPTY_INTEGER_DOMAIN,
    EMPTY_ROW_INFEASIBLE,
    INT64_OVERFLOW_RISK,
    INT_SAFE_LIMIT,
    NOT_AN_INTEGER_MODEL,
    UNBOUNDED_INTEGER_DOMAIN,
    CpSatModel,
    CpSatUnsupported,
    convert_to_cpsat,
    decimal_fraction,
)
from qorvexa.solver_fabric.highs_adapter import HighsAdapter
from qorvexa.solver_fabric.orchestrator import OrchestratorConfig
from qorvexa.solver_fabric.solver_router import (
    CPSAT,
    HIGHS,
    MIN_EVIDENCE_SAMPLES,
    FamilyEvidence,
    ModelStructure,
    RoutingAdapter,
    RoutingPolicy,
    SolverPreference,
    evidence_verdict,
    load_evidence,
    profile_model,
    select_engine,
)
from qorvexa.solver_fabric.worker_contract import (
    LP_AND_MILP,
    LoweredLPPayload,
    ProblemClass,
    SolverOptions,
    WorkerFailure,
    WorkerFailureCode,
    WorkerRequest,
    WorkerResponse,
    WorkerStatus,
    adapter_capabilities,
)
from tests.test_sf_milp import add, con, dvar, knapsack, lit, mul, pure_integer, spec, var

INF = math.inf
BOTH = {HIGHS: LP_AND_MILP, CPSAT: frozenset({ProblemClass.MILP})}


# ================================================================================== helpers
def make_ir(
    types: str,
    lo: list[float],
    hi: list[float],
    rows: list[tuple[dict[int, float], float, float]],
    cost: list[float],
    offset: float = 0.0,
) -> LoweredLP:
    start, cols, vals, rlo, rhi = [0], [], [], [], []
    for coefs, lower, upper in rows:
        for j, a in sorted(coefs.items()):
            cols.append(j)
            vals.append(a)
        start.append(len(cols))
        rlo.append(lower)
        rhi.append(upper)
    return LoweredLP(
        num_variables=len(types),
        num_rows=len(rows),
        cost=tuple(cost),
        col_lower=tuple(lo),
        col_upper=tuple(hi),
        row_lower=tuple(rlo),
        row_upper=tuple(rhi),
        row_start=tuple(start),
        col_index=tuple(cols),
        values=tuple(vals),
        offset=offset,
        var_types=tuple(types) if set(types) != {"C"} else (),  # type: ignore[arg-type]
    )


def request_for(ir: LoweredLP, **opts: Any) -> WorkerRequest:
    return WorkerRequest(
        request_id="r1",
        model_sha256="a" * 64,
        ir_sha256=ir.ir_sha256,
        compiler_version="t",
        problem=LoweredLPPayload.from_lowered(ir),
        options=SolverOptions(**opts),
    )


def highs() -> HighsAdapter:
    return HighsAdapter(in_process=True)


def router(**kw: Any) -> RoutingAdapter:
    policy = RoutingPolicy(
        **{k: kw.pop(k) for k in ("preference", "fallback_on_failure") if k in kw}
    )
    return RoutingAdapter(
        highs=kw.pop("highs", highs()),
        cpsat=kw.pop("cpsat", CpSatAdapter()),
        policy=policy,
        evidence=kw.pop("evidence", CP_WINS),
    )


def run(doc: str, adapter: Any, **cfg: Any):  # type: ignore[no-untyped-def]
    return LPOrchestrator(adapter, OrchestratorConfig(**cfg) if cfg else None).solve_json(
        doc, job_id="job"
    )


def meta(outcome: Any) -> dict[str, str]:
    return dict(outcome.result.metadata)


# ============================================================================ decimal safety
class TestDecimalSafety:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (0.1, Fraction(1, 10)),
            (-2.5, Fraction(-5, 2)),
            (100.0, Fraction(100)),
            (1e-9, Fraction(1, 10**9)),
            (0.0, Fraction(0)),
            (1e20, Fraction(10**20)),
        ],
    )
    def test_short_decimals_are_exact(self, value: float, expected: Fraction) -> None:
        assert decimal_fraction(value) == expected

    @pytest.mark.parametrize("value", [1 / 3, 0.1 + 0.2, 1e-10, math.pi, math.inf, math.nan])
    def test_long_or_non_decimal_values_are_rejected_not_rounded(self, value: float) -> None:
        assert decimal_fraction(value) is None


# ================================================================================ conversion
class TestConversion:
    def test_row_scaling_is_per_row_and_exact(self) -> None:
        ir = make_ir(
            "II",
            [0, 0],
            [5, 5],
            [({0: 0.5, 1: 0.25}, -INF, 3.0), ({0: 1, 1: 2}, 1.0, 9.0)],
            [1.5, -0.25],
        )
        m = convert_to_cpsat(ir)
        assert isinstance(m, CpSatModel)
        r0, r1 = m.rows
        assert (r0.coefficients, r0.upper, r0.lower) == ((2, 1), 12, None)  # x4 scale
        assert (r1.coefficients, r1.lower, r1.upper) == ((1, 2), 1, 9)  # untouched
        assert m.objective == (6, -1) and m.objective_scale == 4

    def test_gcd_reduction_and_exact_bound_tightening(self) -> None:
        # 4x + 6y <= 19  <=>  2x + 3y <= 9 (floor(19/2)) on integers: an equivalence, counted
        ir = make_ir("II", [0, 0], [9, 9], [({0: 4, 1: 6}, -INF, 19.0)], [1, 1])
        m = convert_to_cpsat(ir)
        assert isinstance(m, CpSatModel)
        assert m.rows[0].coefficients == (2, 3) and m.rows[0].upper == 9
        assert m.tightened_row_bounds == 1
        # every integer point agrees with the original row
        for x, y in itertools.product(range(10), repeat=2):
            assert (4 * x + 6 * y <= 19) == (2 * x + 3 * y <= 9)

    def test_equality_and_range_rows(self) -> None:
        ir = make_ir(
            "IIB",
            [0, 0, 0],
            [5, 5, 1],
            [({0: 1, 1: 1}, 4.0, 4.0), ({0: 1, 2: 2}, 1.0, 3.0)],
            [1, 1, 1],
        )
        m = convert_to_cpsat(ir)
        assert isinstance(m, CpSatModel)
        assert m.rows[0].lower == m.rows[0].upper == 4
        assert (m.rows[1].lower, m.rows[1].upper) == (1, 3)

    def test_fractional_variable_bounds_use_exact_integer_domain(self) -> None:
        m = convert_to_cpsat(make_ir("I", [-2.5], [3.7], [], [1.0]))
        assert isinstance(m, CpSatModel) and (m.lower, m.upper) == ((-2,), (3,))

    def test_offset_never_enters_the_solver(self) -> None:
        m = convert_to_cpsat(make_ir("II", [0, 0], [3, 3], [], [0.5, 0.25], offset=-7.5))
        assert isinstance(m, CpSatModel)
        assert m.objective == (2, 1) and m.objective_scale == 4
        assert m.objective_value((2, 4)) == Fraction(-11, 2)  # 0.5*2 + 0.25*4 - 7.5

    @pytest.mark.parametrize(
        ("ir", "code"),
        [
            (make_ir("C", [0], [1], [], [1.0]), NOT_AN_INTEGER_MODEL),
            (make_ir("IC", [0, 0], [3, 3], [], [1.0, 1.0]), CONTINUOUS_VARIABLE),
            (make_ir("I", [0], [INF], [], [1.0]), UNBOUNDED_INTEGER_DOMAIN),
            (make_ir("I", [-INF], [3], [], [1.0]), UNBOUNDED_INTEGER_DOMAIN),
            (make_ir("I", [0.3], [0.6], [], [1.0]), EMPTY_INTEGER_DOMAIN),
            (make_ir("I", [0], [1e16], [], [1.0]), DOMAIN_TOO_LARGE),
            (
                make_ir("II", [0, 0], [3, 3], [({0: 1 / 3, 1: 1}, -INF, 2.0)], [1, 1]),
                COEFFICIENT_NOT_DECIMAL,
            ),
            (
                make_ir("II", [0, 0], [3, 3], [({0: 1, 1: 1}, -INF, 0.1 + 0.2)], [1, 1]),
                COEFFICIENT_NOT_DECIMAL,
            ),
            (make_ir("II", [0, 0], [3, 3], [], [0.1 + 0.2, 1.0]), COEFFICIENT_NOT_DECIMAL),
            (
                make_ir("II", [0, 0], [1e6, 1e6], [({0: 1e15, 1: 1}, -INF, 1e30)], [1.0, 1.0]),
                INT64_OVERFLOW_RISK,
            ),
            (make_ir("I", [0], [1e15], [], [2.0**30]), INT64_OVERFLOW_RISK),
            (make_ir("I", [0], [3], [({}, 1.0, 2.0)], [1.0]), EMPTY_ROW_INFEASIBLE),
        ],
    )
    def test_unsafe_or_unsupported_models_are_rejected_with_a_code(
        self, ir: LoweredLP, code: str
    ) -> None:
        out = convert_to_cpsat(ir)
        assert isinstance(out, CpSatUnsupported) and out.code == code

    def test_every_accepted_scaled_value_is_within_the_safety_limit(self) -> None:
        m = convert_to_cpsat(
            make_ir("II", [0, 0], [2**20, 2**20], [({0: 2**20, 1: 1}, -INF, 2**41)], [1, 1])
        )
        assert isinstance(m, CpSatModel)
        assert all(abs(c) <= INT_SAFE_LIMIT for r in m.rows for c in r.coefficients)


# ====================================================== adapter against independent oracles
def random_model(seed: int, sense: str) -> tuple[str, Fraction | None]:
    """Four small integer columns, decimal coefficients, mixed row types, an objective offset."""
    rng = random.Random(seed)
    kinds = [rng.choice(["binary", "integer", "integer"]) for _ in range(4)]
    doms = [(0, 1) if k == "binary" else (rng.randint(-2, 0), rng.randint(1, 4)) for k in kinds]
    pool = [-2, -1, 0.5, 1, 1.5, 2.25, 3]
    rows = []
    for _ in range(3):
        coefs = [rng.choice(pool) for _ in range(4)]
        rel = rng.choice(["<=", ">=", "==", "range", "<="])
        base = rng.randint(-2, 6)
        rows.append((coefs, rel, base, base + rng.randint(0, 3)))
    cost = [rng.choice(pool) for _ in range(4)]
    offset = rng.choice([-3.5, 0, 2.25])

    def ok(x: tuple[int, ...]) -> bool:
        for coefs, rel, lo, hi in rows:
            v = sum(Fraction(str(c)) * xi for c, xi in zip(coefs, x, strict=True))
            if (
                (rel == "<=" and v > Fraction(str(lo)))
                or (rel == ">=" and v < Fraction(str(lo)))
                or (rel == "==" and v != Fraction(str(lo)))
                or (rel == "range" and not Fraction(str(lo)) <= v <= Fraction(str(hi)))
            ):
                return False
        return True

    best: Fraction | None = None
    for x in itertools.product(*[range(lo, hi + 1) for lo, hi in doms]):
        if ok(x):
            val = sum(Fraction(str(c)) * xi for c, xi in zip(cost, x, strict=True)) + Fraction(
                str(offset)
            )
            if best is None or (val > best if sense == "maximize" else val < best):
                best = val
    ids = [f"X{k}" for k in range(4)]
    constraints = []
    for k, (coefs, rel, lo, hi) in enumerate(rows):
        c = con(f"R{k}", add(*[mul(coefs[j], var(ids[j])) for j in range(4)]), rel, lo)
        if rel == "range":
            c["upperBoundValue"] = hi
        constraints.append(c)
    variables = [
        dvar(
            ids[k],
            kinds[k],
            None if kinds[k] == "binary" else doms[k][0],
            None if kinds[k] == "binary" else doms[k][1],
        )
        for k in range(4)
    ]
    doc = spec(
        variables,
        add(*[mul(cost[j], var(ids[j])) for j in range(4)], lit(offset)),
        constraints,
        sense,
    )
    return doc, best


class TestCpSatAgainstOracle:
    @pytest.mark.parametrize("sense", ["maximize", "minimize"])
    @pytest.mark.parametrize("seed", range(24))
    def test_random_integer_models_match_enumeration(self, seed: int, sense: str) -> None:
        doc, best = random_model(seed, sense)
        o = run(doc, router(preference=SolverPreference.CPSAT))
        r, m = o.result, meta(o)
        assert r is not None and m["solver_name"] == CPSAT
        # never SOLVED: an MILP optimum is at most solver-reported
        assert r.outcome is not MathOutcome.SOLVED
        if best is None:
            assert r.primal_solution is None and m["incumbent_verification"] == "NONE"
        else:
            assert r.outcome is MathOutcome.UNKNOWN
            assert m["incumbent_verification"] == "VERIFIED_EXACT"
            assert m["milp_status"] == "SOLVER_REPORTED_WITHIN_GAP"
            assert m["optimality_independently_verified"] == "false"
            assert r.objective_value == pytest.approx(float(best), abs=1e-9)
            assert m["solver_metadata_consistency"] == "CONSISTENT"

    @pytest.mark.parametrize("seed", range(6))
    def test_cpsat_and_highs_agree(self, seed: int) -> None:
        doc, best = random_model(seed, "maximize")
        a = run(doc, router(preference=SolverPreference.CPSAT)).result
        b = run(doc, router(preference=SolverPreference.HIGHS)).result
        assert a is not None and b is not None
        if best is not None:
            assert a.objective_value == pytest.approx(b.objective_value, abs=1e-6)

    @pytest.mark.parametrize("seed", range(6))
    def test_binary_and_general_integer_fixtures(self, seed: int) -> None:
        for doc, best in (knapsack(seed), pure_integer(seed)):
            o = run(doc, router(preference=SolverPreference.CPSAT))
            assert o.result is not None
            if best is None:
                assert o.result.primal_solution is None
            else:
                assert o.result.objective_value == pytest.approx(float(best), abs=1e-9)
                assert meta(o)["solver_name"] == CPSAT

    def test_offset_and_fractional_scaling_end_to_end(self) -> None:
        # max 0.5 a + 0.25 b - 7.5 s.t. 0.5 a + 0.25 b <= 3.25 over 0..9: 3.25 is reachable (a=6, b=1) -> -4.25
        doc = spec(
            [dvar("A", "integer", 0, 9), dvar("B", "integer", 0, 9)],
            add(mul(0.5, var("A")), mul(0.25, var("B")), lit(-7.5)),
            [con("C", add(mul(0.5, var("A")), mul(0.25, var("B"))), "<=", 3.25)],
        )
        o = run(doc, router(preference=SolverPreference.CPSAT))
        assert o.result is not None and o.result.objective_value == pytest.approx(-4.25)
        assert meta(o)["diag_cpsat_objective_scale"] == "4"

    def test_deterministic_with_one_thread(self) -> None:
        doc, _ = knapsack(5, 12)
        a = run(doc, router(preference=SolverPreference.CPSAT)).result
        b = run(doc, router(preference=SolverPreference.CPSAT)).result
        assert a is not None and b is not None and a.primal_solution == b.primal_solution


# ======================================================== scripted solver for impossible cases
class Script:
    """Replaces ortools' CpSolver for one test: returns a chosen status, values and numbers."""

    def __init__(
        self, status: int, values: list[int] | None, objective: float = 0.0, bound: float = 0.0
    ) -> None:
        self.status, self.values, self.objective, self.bound = status, values, objective, bound

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        script = self
        real = cp_model.CpSolver()

        class Fake:
            def __init__(self) -> None:
                import types

                self.parameters = types.SimpleNamespace()

            def solve(self, model: Any) -> int:
                return script.status

            def status_name(self, s: int) -> str:
                return str(real.status_name(s))

            def value(self, var: Any) -> int:
                assert script.values is not None
                return script.values[var.index]

            @property
            def objective_value(self) -> float:
                return script.objective

            @property
            def best_objective_bound(self) -> float:
                return script.bound

            @property
            def num_conflicts(self) -> int:
                return 0

            @property
            def num_branches(self) -> int:
                return 0

        monkeypatch.setattr(cp_model, "CpSolver", Fake)


KDOC, KBEST = knapsack(3)  # 10 binaries, maximize; exact optimum 93 (min form -93)


class TestStatusMappingAndVerification:
    def test_feasible_status_is_time_limit_with_verified_incumbent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        Script(cp_model.FEASIBLE, [0] * 10, objective=0.0, bound=-93.0).install(monkeypatch)
        o = run(KDOC, CpSatAdapter())
        r, m = o.result, meta(o)
        assert r is not None and r.outcome is MathOutcome.UNKNOWN
        assert r.solver_termination is SolverTermination.TIME_LIMIT
        assert m["milp_status"] == "FEASIBLE" and m["optimality_status"] == "NOT_PROVEN"
        assert m["incumbent_verification"] == "VERIFIED_EXACT" and r.objective_value == 0.0

    def test_unknown_without_incumbent_is_no_verified_solution(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        Script(cp_model.UNKNOWN, None).install(monkeypatch)
        o = run(KDOC, CpSatAdapter(), solver_options=SolverOptions(time_limit_seconds=0.001))
        r, m = o.result, meta(o)
        assert r is not None and r.outcome is MathOutcome.UNKNOWN
        assert r.primal_solution is None and r.objective_value is None
        assert m["incumbent_verification"] == "NONE" and m["optimality_status"] == "NOT_APPLICABLE"

    def test_unknown_when_stopped_early_is_not_a_time_limit(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        Script(cp_model.UNKNOWN, None).install(monkeypatch)
        resp = solve_with_cpsat(request_for(convert_ir(KDOC), time_limit_seconds=600))
        assert resp.status is WorkerStatus.FINISHED and resp.termination is SolverTermination.OTHER

    def test_model_invalid_is_a_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        Script(cp_model.MODEL_INVALID, None).install(monkeypatch)
        o = run(KDOC, CpSatAdapter())
        assert o.rejection is not None and o.rejection.code == "WORKER_FAILURE"
        assert o.result is not None and o.result.outcome is MathOutcome.FAILED

    def test_infeasible_claim_without_certificate_is_not_infeasible(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        Script(cp_model.INFEASIBLE, None).install(monkeypatch)
        o = run(
            KDOC, router(preference=SolverPreference.CPSAT)
        )  # relaxation solved by HiGHS: feasible
        assert o.result is not None and o.result.outcome is MathOutcome.UNKNOWN
        assert meta(o)["milp_status"] in ("INFEASIBLE", "UNKNOWN")
        assert o.result.primal_solution is None

    def test_lying_optimal_with_infeasible_values_is_refuted(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        Script(cp_model.OPTIMAL, [1] * 10, objective=-999.0, bound=-999.0).install(monkeypatch)
        o = run(KDOC, CpSatAdapter())
        m = meta(o)
        assert m["incumbent_verification"] == "REFUTED"
        assert m["milp_status"] == "UNKNOWN" and m["optimality_status"] == "NOT_APPLICABLE"

    def test_wrong_objective_claim_is_inconsistent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        Script(cp_model.OPTIMAL, [0] * 10, objective=-50.0, bound=-93.0).install(
            monkeypatch
        )  # zeros are worth 0
        o = run(KDOC, CpSatAdapter())
        m = meta(o)
        assert m["incumbent_verification"] == "OBJECTIVE_INCONSISTENT"
        assert m["optimality_status"] == "NOT_APPLICABLE" and m["milp_status"] == "UNKNOWN"

    def test_bound_on_the_wrong_side_blocks_the_optimality_label(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # minimization form: a valid bound is <= the incumbent value (0); +20 is on the wrong side
        Script(cp_model.OPTIMAL, [0] * 10, objective=0.0, bound=20.0).install(monkeypatch)
        o = run(KDOC, CpSatAdapter())
        m = meta(o)
        assert m["solver_metadata_consistency"] == "INCONSISTENT"
        assert m["milp_status"] == "FEASIBLE" and m["optimality_status"] == "NOT_PROVEN"

    def test_non_integral_raw_values_cannot_be_verified(self) -> None:
        # CP-SAT values are ints, but the verifier must still hold a response to account
        resp = WorkerResponse(
            request_id="r1", model_sha256="a" * 64, ir_sha256="b" * 64, status=WorkerStatus.FINISHED,
            termination=SolverTermination.OPTIMAL, primal_solution=(0.5,) * 10, objective_value=-46.0,
        )  # fmt: skip

        class Liar(CpSatAdapter):
            def solve(self, request: WorkerRequest) -> WorkerResponse:
                return resp.model_copy(
                    update={
                        "request_id": request.request_id,
                        "model_sha256": request.model_sha256,
                        "ir_sha256": request.ir_sha256,
                    }
                )

        m = meta(run(KDOC, Liar()))
        assert m["incumbent_verification"] == "REFUTED"

    def test_real_short_time_limit_never_overclaims(self) -> None:
        # a correlated 3-row knapsack that a 1 ms budget cannot finish: assert invariants only
        rng = random.Random(7)
        n = 45
        ids = [f"X{k}" for k in range(n)]
        w = [rng.randint(50, 99) for _ in range(n)]
        doc = spec(
            [dvar(i, "binary", None, None) for i in ids],
            add(*[mul(w[k] + rng.randint(0, 3), var(ids[k])) for k in range(n)]),
            [
                con(
                    f"C{r}",
                    add(*[mul(rng.randint(40, 99), var(ids[k])) for k in range(n)]),
                    "<=",
                    900,
                )
                for r in range(3)
            ],
        )
        o = run(doc, CpSatAdapter(), solver_options=SolverOptions(time_limit_seconds=0.001))
        r, m = o.result, meta(o)
        assert r is not None and r.outcome is not MathOutcome.SOLVED
        if r.solver_termination is SolverTermination.TIME_LIMIT:
            assert m["milp_status"] in ("FEASIBLE", "TIME_LIMIT", "UNKNOWN")
            assert m["optimality_status"] != "SOLVER_REPORTED_WITHIN_GAP"


def convert_ir(doc: str) -> LoweredLP:
    """The IR the orchestrator would build for a spec (via the real pipeline)."""
    from qorvexa.solver_fabric.canonical_lp import lower_ranged_lp
    from qorvexa.solver_fabric.encoding_a import build_model_from_derived
    from qorvexa.solver_fabric.lp_intake import derive_problem_forms
    from qorvexa.solver_fabric.raw_ingress import parse_problem_spec_json

    ir, _ = lower_ranged_lp(
        build_model_from_derived(derive_problem_forms(parse_problem_spec_json(doc)))
    )
    return ir


# ====================================================================== adapter-level behaviour
class TestAdapter:
    def test_declares_milp_only(self) -> None:
        assert adapter_capabilities(CpSatAdapter()) == frozenset({ProblemClass.MILP})
        assert CpSatAdapter().name == CPSAT

    def test_unsupported_model_returns_explicit_conversion_failure(self) -> None:
        resp = solve_with_cpsat(request_for(make_ir("IC", [0, 0], [3, 3], [], [1.0, 1.0])))
        assert (
            resp.status is WorkerStatus.FAILED
            and resp.raw_solver_status == "CONVERSION_UNSUPPORTED"
        )
        assert resp.failure is not None and resp.failure.code is WorkerFailureCode.INVALID_REQUEST
        assert resp.diagnostics["conversion_code"] == CONTINUOUS_VARIABLE
        assert resp.primal_solution is None and resp.objective_value is None

    def test_lp_is_never_solved_by_cpsat(self) -> None:
        resp = solve_with_cpsat(request_for(make_ir("C", [0], [1], [], [1.0])))
        assert resp.diagnostics["conversion_code"] == NOT_AN_INTEGER_MODEL

    def test_reported_numbers_are_in_original_units_with_offset(self) -> None:
        ir = make_ir(
            "II", [0, 0], [4, 4], [({0: 0.5, 1: 0.25}, -INF, 2.0)], [-0.5, -0.25], offset=10.0
        )
        resp = solve_with_cpsat(request_for(ir))
        assert resp.termination is SolverTermination.OPTIMAL and resp.primal_solution is not None
        assert resp.objective_value == pytest.approx(
            10.0 - 2.0
        )  # best uses the whole 2.0 of capacity
        assert (
            resp.mip_dual_bound is not None and resp.mip_dual_bound <= resp.objective_value + 1e-9
        )
        assert resp.mip_gap is None and resp.incumbent_available is True

    def test_infeasible_model_reports_no_incumbent(self) -> None:
        ir = make_ir("I", [0], [5], [({0: 2}, 1.0, 1.0)], [1.0])  # 2x = 1 has no integer solution
        resp = solve_with_cpsat(request_for(ir))
        assert resp.termination is SolverTermination.INFEASIBLE
        assert resp.primal_solution is None and resp.incumbent_available is False

    def test_missing_ortools_is_reported_as_unavailable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import builtins

        real_import = builtins.__import__

        def fake(name: str, *a: Any, **k: Any) -> Any:
            if name.startswith("ortools"):
                raise ImportError("no ortools")
            return real_import(name, *a, **k)

        monkeypatch.setattr(builtins, "__import__", fake)
        resp = solve_with_cpsat(request_for(make_ir("I", [0], [1], [], [1.0])))
        assert resp.failure is not None and resp.failure.code is WorkerFailureCode.UNAVAILABLE


# ============================================================================ routing decisions
def ev(family: str, samples: int = 6, cp: int = 6, hi: int = 0, med: float = 3.0) -> FamilyEvidence:
    return FamilyEvidence(family, samples, cp, hi, med)


PURE_INT = (
    ModelStructure.BINARY_ASSIGNMENT,
    ModelStructure.BINARY_GENERAL,
    ModelStructure.INTEGER_BIG_M,
    ModelStructure.INTEGER_GENERAL,
)
CP_WINS = {f.value: ev(f.value) for f in PURE_INT}


def assignment_ir() -> LoweredLP:
    return make_ir(
        "BBBB", [0] * 4, [1] * 4,
        [({0: 1, 1: 1}, 1.0, 1.0), ({2: 1, 3: 1}, 1.0, 1.0)], [3, 1, 2, 5],
    )  # fmt: skip


def big_m_ir() -> LoweredLP:
    # s1 - s0 + 40*(1-y) >= 4 style disjunction: binary y with M=40 next to integer starts
    return make_ir(
        "IIB", [0, 0, 0], [50, 50, 1],
        [({1: 1, 0: -1, 2: -40}, 4.0 - 40, INF), ({0: 1, 1: -1, 2: 40}, 3.0, INF)], [1, 1, 0],
    )  # fmt: skip


def precedence_ir() -> LoweredLP:
    return make_ir(
        "III", [0] * 3, [50] * 3,
        [({1: 1, 0: -1}, 4.0, INF), ({2: 1, 1: -1}, 3.0, INF)], [0, 0, 1],
    )  # fmt: skip


def knapsack_ir() -> LoweredLP:
    return make_ir("BBB", [0] * 3, [1] * 3, [({0: 40, 1: 90, 2: 25}, -INF, 100.0)], [5, 8, 3])


def decide(
    ir: LoweredLP,
    pref: SolverPreference = SolverPreference.AUTO,
    avail: Any = BOTH,
    evidence: Any = None,
):  # type: ignore[no-untyped-def]
    return select_engine(
        ir, RoutingPolicy(preference=pref), avail, {} if evidence is None else evidence
    )


class TestSelection:
    def test_continuous_lp_goes_to_highs(self) -> None:
        d = decide(make_ir("C", [0], [1], [], [1.0]), evidence=CP_WINS)
        assert (d.engine, d.reason) == (HIGHS, "CONTINUOUS_LP")

    def test_one_integer_variable_does_not_pick_cpsat(self) -> None:
        d = decide(
            make_ir("IC", [0, 0], [3, 3], [({0: 1, 1: 1}, -INF, 4.0)], [1.0, 1.0]), evidence=CP_WINS
        )
        assert (d.engine, d.reason) == (HIGHS, "MIXED_CONTINUOUS_INTEGER")

    def test_compatibility_beats_evidence(self) -> None:
        bad = make_ir("II", [0, 0], [3, 3], [({0: 1 / 3, 1: 1}, -INF, 2.0)], [1, 1])
        d = decide(bad, evidence=CP_WINS)
        assert (d.engine, d.reason) == (HIGHS, "CPSAT_UNSUPPORTED_FALLBACK")
        assert COEFFICIENT_NOT_DECIMAL in d.detail and d.considered[CPSAT].startswith("unsupported")
        d = decide(make_ir("I", [0], [INF], [({0: 1}, -INF, 9.0)], [-1.0]), evidence=CP_WINS)
        assert d.engine == HIGHS and UNBOUNDED_INTEGER_DOMAIN in d.detail

    def test_structure_alone_never_selects_cpsat(self) -> None:
        for ir in (assignment_ir(), big_m_ir(), precedence_ir(), knapsack_ir()):
            d = decide(ir, evidence={})
            assert (d.engine, d.reason) == (HIGHS, "NO_CONCLUSIVE_EVIDENCE"), profile_model(ir)

    def test_evidence_selects_cpsat_for_a_family_it_supports(self) -> None:
        d = decide(knapsack_ir(), evidence=CP_WINS)
        assert (d.engine, d.reason) == (CPSAT, "BENCHMARK_EVIDENCE")
        assert "BINARY_GENERAL" in d.detail and "6 instances" in d.detail

    def test_big_m_scheduling_follows_its_own_evidence(self) -> None:
        prof = profile_model(big_m_ir())
        assert prof.structure is ModelStructure.INTEGER_BIG_M and prof.has_big_m
        hi = {**CP_WINS, "INTEGER_BIG_M": ev("INTEGER_BIG_M", 6, 0, 6, 0.2)}
        d = decide(big_m_ir(), evidence=hi)
        assert (d.engine, d.reason) == (HIGHS, "BENCHMARK_EVIDENCE") and "big-M" in d.detail
        # other families' evidence is irrelevant to this family
        assert decide(big_m_ir(), evidence={"BINARY_GENERAL": ev("BINARY_GENERAL")}).engine == HIGHS

    def test_scheduling_like_rows_are_a_feature_not_a_verdict(self) -> None:
        prof = profile_model(precedence_ir())
        assert prof.structure is ModelStructure.INTEGER_GENERAL and prof.has_difference_rows
        d = decide(precedence_ir(), evidence={})
        assert d.engine == HIGHS and "scheduling-like" in d.detail
        assert decide(precedence_ir(), evidence=CP_WINS).engine == CPSAT  # only when measured

    def test_knapsack_is_not_mistaken_for_big_m(self) -> None:
        assert not profile_model(knapsack_ir()).has_big_m

    @pytest.mark.parametrize(
        ("e", "engine"),
        [
            (ev("F", 4, 4, 0, 5.0), None),  # too few samples
            (ev("F", 6, 4, 1, 3.0), None),  # win rate 4/6 < 0.8
            (ev("F", 6, 6, 0, 1.3), None),  # speedup below 1.5
            (ev("F", 5, 4, 0, 1.5), CPSAT),  # exactly at every threshold
            (ev("F", 5, 0, 4, 1 / 1.5), HIGHS),
            (ev("F", 6, 0, 6, 1.0), None),  # HiGHS wins but no real speedup
            (None, None),
        ],
    )
    def test_evidence_thresholds(self, e: FamilyEvidence | None, engine: str | None) -> None:
        got, why = evidence_verdict(e)
        assert got == engine and why

    def test_explicit_preferences_ignore_evidence_and_are_honoured_or_rejected(self) -> None:
        ok = make_ir("II", [0, 0], [3, 3], [({0: 1, 1: 1}, -INF, 4.0)], [1, 1])
        hi = {f.value: ev(f.value, 6, 0, 6, 0.1) for f in PURE_INT}
        assert decide(ok, SolverPreference.CPSAT, evidence=hi).engine == CPSAT
        assert decide(ok, SolverPreference.HIGHS, evidence=CP_WINS).engine == HIGHS
        for bad in (
            make_ir("C", [0], [1], [], [1.0]),
            make_ir("IC", [0, 0], [3, 3], [], [1.0, 1.0]),
        ):
            d = decide(bad, SolverPreference.CPSAT)
            assert d.rejected and d.reason == "EXPLICIT_ENGINE_UNSUPPORTED"

    def test_nothing_available_is_an_explicit_rejection(self) -> None:
        lp = make_ir("C", [0], [1], [], [1.0])
        assert decide(lp, avail={CPSAT: BOTH[CPSAT]}).reason == "NO_CAPABLE_ENGINE"
        assert decide(lp, avail={}).rejected
        d = decide(
            make_ir("I", [0], [3], [], [1.0]), SolverPreference.HIGHS, avail={CPSAT: BOTH[CPSAT]}
        )
        assert d.reason == "EXPLICIT_ENGINE_UNAVAILABLE"

    def test_only_cpsat_available_for_an_integer_model(self) -> None:
        d = decide(knapsack_ir(), avail={CPSAT: BOTH[CPSAT]})
        assert (d.engine, d.reason) == (CPSAT, "ONLY_CAPABLE_ENGINE")

    def test_highs_without_milp_capability_is_not_chosen_for_an_integer_model(self) -> None:
        d = decide(knapsack_ir(), avail={HIGHS: frozenset({ProblemClass.LP}), CPSAT: BOTH[CPSAT]})
        assert d.engine == CPSAT

    @pytest.mark.parametrize("pref", list(SolverPreference))
    @pytest.mark.parametrize("ir_fn", [assignment_ir, big_m_ir, precedence_ir, knapsack_ir])
    def test_every_decision_is_explained(self, pref: SolverPreference, ir_fn: Any) -> None:
        for evidence in ({}, CP_WINS):
            d = decide(ir_fn(), pref, evidence=evidence)
            assert d.reason and d.detail and d.considered and d.preference is pref

    def test_shipped_evidence_is_well_formed_and_reproduces_the_measured_findings(self) -> None:
        shipped = load_evidence()
        assert set(shipped) == {f.value for f in PURE_INT}
        assert all(e.samples >= MIN_EVIDENCE_SAMPLES for e in shipped.values())
        assert evidence_verdict(shipped["INTEGER_BIG_M"])[0] == HIGHS  # big-M scheduling: HiGHS
        assert evidence_verdict(shipped["BINARY_GENERAL"])[0] == CPSAT

    def test_missing_or_corrupt_evidence_defaults_to_highs(self, tmp_path: Any) -> None:
        assert load_evidence(tmp_path / "absent.json") == {}
        bad = tmp_path / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        assert load_evidence(bad) == {}
        assert decide(knapsack_ir(), evidence=load_evidence(bad)).engine == HIGHS


# ======================================================================= routing end to end
class ScriptedEngine:
    """Engine stand-in that fails (or times out) the way the test needs."""

    def __init__(
        self,
        name: str,
        response: WorkerResponse | None = None,
        caps: frozenset[ProblemClass] = LP_AND_MILP,
    ) -> None:
        self._name, self._response, self.capabilities, self.calls = name, response, caps, 0

    @property
    def name(self) -> str:
        return self._name

    def solve(self, request: WorkerRequest) -> WorkerResponse:
        self.calls += 1
        assert self._response is not None
        return self._response.model_copy(
            update={
                "request_id": request.request_id,
                "model_sha256": request.model_sha256,
                "ir_sha256": request.ir_sha256,
            }
        )


def failing(code: WorkerFailureCode = WorkerFailureCode.SOLVER_ERROR) -> WorkerResponse:
    return WorkerResponse(
        request_id="x", model_sha256="a" * 64, ir_sha256="b" * 64, status=WorkerStatus.FAILED,
        termination=SolverTermination.NUMERICAL_ERROR, solver_name=CPSAT,
        failure=WorkerFailure(code=code, message="boom"),
    )  # fmt: skip


class TestRoutingEndToEnd:
    def test_selection_reason_is_visible_in_the_result_metadata(self) -> None:
        o = run(KDOC, router())
        m = meta(o)
        assert m["diag_router_engine"] == CPSAT and m["diag_router_reason"] == "BENCHMARK_EVIDENCE"
        assert m["diag_router_preference"] == "AUTO" and "diag_router_considered" in m

    def test_mixed_model_is_routed_to_highs_and_solved(self) -> None:
        from tests.test_sf_milp import mixed

        doc, best = mixed(2)
        o = run(doc, router())
        assert meta(o)["solver_name"] == HIGHS and o.result is not None
        assert o.result.objective_value == pytest.approx(float(best))

    def test_lp_goes_to_highs(self) -> None:
        doc = spec(
            [dvar("X", "continuous", 0, 4)],
            mul(2, var("X")),
            [con("C", var("X"), "<=", 3)],
            problem_type="linear_programming",
        )
        o = run(doc, router())
        assert o.result is not None and o.result.outcome is MathOutcome.SOLVED
        assert meta(o)["solver_name"] == HIGHS

    def test_integer_infeasibility_is_certified_through_the_highs_relaxation(self) -> None:
        # x >= 3 and x <= 2 on an integer: the LP relaxation (HiGHS via the router) is infeasible
        doc = spec(
            [dvar("X", "integer", 0, 5), dvar("Y", "integer", 0, 5)],
            add(var("X"), var("Y")),
            [con("A", add(var("X"), var("Y")), ">=", 12), con("B", var("X"), "<=", 3)],
        )
        o = run(doc, router(preference=SolverPreference.CPSAT))
        assert o.result is not None and o.result.outcome is MathOutcome.INFEASIBLE

    def test_explicit_cpsat_on_unsupported_model_is_rejected_with_reason(self) -> None:
        from tests.test_sf_milp import mixed

        o = run(mixed(1)[0], router(preference=SolverPreference.CPSAT))
        assert o.rejection is not None and o.rejection.code == "WORKER_FAILURE"
        assert "EXPLICIT_ENGINE_UNSUPPORTED" in (o.result.failure_details or "")  # type: ignore[union-attr]
        assert meta(o)["diag_router_engine"] == "NONE"

    def test_router_with_no_engine_rejects(self) -> None:
        o = run(KDOC, RoutingAdapter(policy=RoutingPolicy()))
        assert o.result is not None and o.result.outcome is MathOutcome.FAILED

    def test_no_silent_fallback_after_failure_by_default(self) -> None:
        cp, hs = (
            ScriptedEngine(CPSAT, failing(), frozenset({ProblemClass.MILP})),
            ScriptedEngine(HIGHS),
        )
        o = run(KDOC, RoutingAdapter(highs=hs, cpsat=cp))
        assert o.result is not None and o.result.outcome is MathOutcome.FAILED
        assert (cp.calls, hs.calls) == (1, 0)

    def test_fallback_only_when_policy_allows_and_reason_is_recorded(self) -> None:
        cp = ScriptedEngine(CPSAT, failing(), frozenset({ProblemClass.MILP}))
        o = run(
            KDOC,
            RoutingAdapter(highs=highs(), cpsat=cp, policy=RoutingPolicy(fallback_on_failure=True)),
        )
        m = meta(o)
        assert m["solver_name"] == HIGHS and m["diag_router_fallback_from"] == CPSAT
        assert "SOLVER_ERROR" in m["diag_router_fallback_reason"]
        assert o.result is not None and o.result.objective_value == pytest.approx(float(KBEST))

    def test_explicit_cpsat_never_falls_back(self) -> None:
        cp = ScriptedEngine(CPSAT, failing(), frozenset({ProblemClass.MILP}))
        pol = RoutingPolicy(preference=SolverPreference.CPSAT, fallback_on_failure=True)
        hs = ScriptedEngine(HIGHS)
        o = run(KDOC, RoutingAdapter(highs=hs, cpsat=cp, policy=pol))
        assert o.result is not None and o.result.outcome is MathOutcome.FAILED and hs.calls == 0

    def test_a_time_limit_is_not_a_failure_and_is_never_resolved_elsewhere(self) -> None:
        timed = WorkerResponse(
            request_id="x", model_sha256="a" * 64, ir_sha256="b" * 64, status=WorkerStatus.TIMED_OUT,
            termination=SolverTermination.TIME_LIMIT, solver_name=CPSAT,
        )  # fmt: skip
        cp, hs = ScriptedEngine(CPSAT, timed, frozenset({ProblemClass.MILP})), ScriptedEngine(HIGHS)
        o = run(
            KDOC, RoutingAdapter(highs=hs, cpsat=cp, policy=RoutingPolicy(fallback_on_failure=True))
        )
        assert hs.calls == 0 and o.result is not None and o.result.primal_solution is None

    def test_router_capabilities_are_the_union(self) -> None:
        assert adapter_capabilities(router()) == LP_AND_MILP
        assert adapter_capabilities(RoutingAdapter(cpsat=CpSatAdapter())) == frozenset(
            {ProblemClass.MILP}
        )
