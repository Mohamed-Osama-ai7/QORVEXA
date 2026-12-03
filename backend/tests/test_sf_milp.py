# ruff: noqa: E501, N806
"""Native MILP through the Solver Fabric: intake -> canonical model -> IR -> HiGHS (direct and via
the multi-worker pool) -> independent verification.

Expected optima come from independent exhaustive enumeration with exact fractions (never from the
solver under test). Fake adapters exercise statuses a real solve cannot produce deterministically.
"""

from __future__ import annotations

import itertools
import json
import math
import pathlib
import time
from fractions import Fraction
from typing import Any

import pytest

from qorvexa.contracts.solver_runtime import (
    MathOutcome,
    OptimalityTier,
    SolverTermination,
    VerificationClaimKind,
    VerificationStatus,
)
from qorvexa.solver_fabric import LPOrchestrator
from qorvexa.solver_fabric.canonical_lp import (
    CanonicalLPError,
    ColumnSpec,
    LoweredLP,
    RowSpec,
    build_canonical_lp,
    lower_ranged_lp,
)
from qorvexa.solver_fabric.highs_adapter import HighsAdapter, solve_with_highs
from qorvexa.solver_fabric.milp_verify import (
    GAP_ABS_TOL,
    GAP_REL_TOL,
    MilpStatus,
    check_mip_metadata,
    classify_milp_status,
    independently_verified_optimal,
)
from qorvexa.solver_fabric.orchestrator import OrchestratorConfig
from qorvexa.solver_fabric.pool import PoolConfig, SolverPool, pid_alive
from qorvexa.solver_fabric.verifier import verify_lowering
from qorvexa.solver_fabric.worker_contract import (
    LP_AND_MILP,
    LoweredLPPayload,
    ProblemClass,
    SolverOptions,
    WorkerRequest,
    WorkerResponse,
    WorkerStatus,
    adapter_capabilities,
)

K, S = VerificationClaimKind, VerificationStatus


# ============================================================================ spec builders
def var(i: str) -> dict[str, Any]:
    return {"type": "variable_ref", "variableId": i}


def lit(v: Any) -> dict[str, Any]:
    return {"type": "literal", "dataType": "real", "value": v}


def add(*terms: Any) -> dict[str, Any]:
    out = terms[0]
    for t in terms[1:]:
        out = {"type": "binary_op", "operator": "add", "left": out, "right": t}
    return out


def mul(c: Any, x: Any) -> dict[str, Any]:
    return {"type": "binary_op", "operator": "mul", "left": lit(c), "right": x}


def dvar(i: str, domain: str = "integer", lo: Any = 0, hi: Any = 5, **extra: Any) -> dict[str, Any]:
    d = {"id": i, "name": i, "symbol": i, "domain": domain, "lowerBound": lo, "upperBound": hi}
    d.update(extra)
    return d


def con(cid: str, ast: Any, relation: str, bound: Any) -> dict[str, Any]:
    return {"id": cid, "name": cid, "category": "capacity", "relation": relation,
            "expressionSummary": "s", "expressionAst": ast, "boundValue": bound}  # fmt: skip


def spec(
    variables: list[dict[str, Any]],
    objective: Any,
    cons: list[dict[str, Any]],
    direction: str = "maximize",
    problem_type: str = "mixed_integer_linear_programming",
) -> str:
    return json.dumps({
        "title": "t", "problemDescription": "d", "problemType": problem_type,
        "timeHorizon": {"isSpecified": False}, "solverHandoffNotes": {"recommendedSolverFamily": "milp"},
        "decisionVariables": variables,
        "objectives": [{"id": "OBJ", "direction": direction, "name": "o", "expressionSummary": "s",
                        "expressionAst": objective}],
        "constraints": cons,
    })  # fmt: skip


def knapsack(seed: int, n: int = 10) -> tuple[str, Fraction]:
    """Binary knapsack and its exact optimum by enumerating all 2^n selections."""
    v = [(seed * 31 + k * 17) % 23 + 3 for k in range(n)]
    w = [(seed * 13 + k * 29) % 11 + 2 for k in range(n)]
    cap = sum(w) // 2 + seed % 3
    best = max(
        sum(Fraction(v[k]) for k in range(n) if bits[k])
        for bits in itertools.product((0, 1), repeat=n)
        if sum(w[k] for k in range(n) if bits[k]) <= cap
    )
    ids = [f"X{k}" for k in range(n)]
    doc = spec(
        [dvar(i, "binary", None, None) for i in ids],
        add(*[mul(v[k], var(ids[k])) for k in range(n)]),
        [con("CAP", add(*[mul(w[k], var(ids[k])) for k in range(n)]), "<=", cap)],
    )
    return doc, best


def mixed(seed: int) -> tuple[str, Fraction]:
    """Two integer variables in [0, 5] and one continuous y in [0, 10]:
    max a*x1 + b*x2 + c*y  s.t.  x1 + x2 + y <= r1,  2*x1 + y <= r2  (r1, r2 have halves).
    For fixed integers the best y is min(10, r1 - x1 - x2, r2 - 2*x1) (c > 0): exact enumeration."""
    a, b, c = 5 + seed % 3, 4 + seed % 2, Fraction(3, 2)
    r1, r2 = Fraction(15 + 2 * (seed % 4), 2), Fraction(17 + 2 * (seed % 3), 2)
    best: Fraction | None = None
    for x1, x2 in itertools.product(range(6), repeat=2):
        y = min(Fraction(10), r1 - x1 - x2, r2 - 2 * x1)
        if y < 0:
            continue
        val = a * x1 + b * x2 + c * y
        best = val if best is None or val > best else best
    assert best is not None
    doc = spec(
        [dvar("X1"), dvar("X2"), dvar("Y", "continuous", 0, 10)],
        add(mul(a, var("X1")), mul(b, var("X2")), mul(1.5, var("Y"))),
        [con("R1", add(var("X1"), var("X2"), var("Y")), "<=", float(r1)),
         con("R2", add(mul(2, var("X1")), var("Y")), "<=", float(r2))],
    )  # fmt: skip
    return doc, best


class FakeAdapter:
    """Scripted MILP-capable adapter (only for statuses a real solve cannot produce on demand)."""

    name = "fake"
    capabilities = LP_AND_MILP

    def __init__(self, reply: dict[str, Any]) -> None:
        self.reply, self.requests = reply, []  # type: ignore[var-annotated]

    def solve(self, request: WorkerRequest) -> WorkerResponse:
        self.requests.append(request)
        base: dict[str, Any] = {
            "request_id": request.request_id, "model_sha256": request.model_sha256,
            "ir_sha256": request.ir_sha256, "status": WorkerStatus.FINISHED,
            "termination": SolverTermination.OPTIMAL, "solver_name": "fake",
        }  # fmt: skip
        base.update(self.reply)
        return WorkerResponse(**base)


class LpOnlyAdapter(FakeAdapter):
    capabilities = None  # type: ignore[assignment]


def run(doc: str, adapter: Any, **cfg: Any):  # type: ignore[no-untyped-def]
    config = OrchestratorConfig(**cfg) if cfg else None
    return LPOrchestrator(adapter, config).solve_json(doc, job_id="milp-job")


def claim(result: Any, kind: VerificationClaimKind) -> Any:
    return next((c for c in result.claims if c.claim_kind is kind), None)


# ============================================================================ correctness vs oracle
class TestAgainstIndependentOracle:
    @pytest.mark.parametrize("seed", range(6))
    def test_binary_knapsack_matches_exhaustive_enumeration(self, seed: int) -> None:
        doc, best = knapsack(seed)
        out = run(doc, HighsAdapter(in_process=True))
        r = out.result
        # HiGHS proved optimality within its gap: solver-reported, so the outcome is UNKNOWN
        assert r is not None and r.solver_termination is SolverTermination.OPTIMAL, (seed, r)
        assert r.outcome is MathOutcome.UNKNOWN
        assert Fraction(r.objective_value).limit_denominator(10**6) == best
        assert r.optimality_tier is OptimalityTier.NONE and not independently_verified_optimal(r)
        assert r.metadata["milp_status"] == "SOLVER_REPORTED_WITHIN_GAP"
        assert r.metadata["optimality_status"] == "SOLVER_REPORTED_WITHIN_GAP"
        assert r.metadata["optimality_independently_verified"] == "false"
        assert r.metadata["problem_class"] == "MILP"
        assert claim(r, K.PRIMAL_FEASIBILITY).status is S.VERIFIED
        assert claim(r, K.DUAL_GAP).status is S.NOT_ATTEMPTED
        assert all(v in (0.0, 1.0) or abs(v - round(v)) < 1e-9 for v in r.primal_solution.values())
        assert r.dual_solution is None

    @pytest.mark.parametrize("seed", range(6))
    def test_mixed_integer_continuous_matches_enumeration(self, seed: int) -> None:
        doc, best = mixed(seed)
        r = run(doc, HighsAdapter(in_process=True)).result
        assert r is not None and r.outcome is MathOutcome.UNKNOWN
        assert r.metadata["optimality_status"] == "SOLVER_REPORTED_WITHIN_GAP"
        assert Fraction(r.objective_value).limit_denominator(10**6) == best
        x = r.primal_solution
        assert float(x["X1"]).is_integer() or abs(x["X1"] - round(x["X1"])) < 1e-9
        assert claim(r, K.PRIMAL_FEASIBILITY).status is S.VERIFIED

    def test_lp_relaxation_would_give_a_different_answer(self) -> None:
        """Guard against 'solve LP and round': the relaxation optimum is fractional and higher."""
        doc, best = knapsack(2)
        relax = json.loads(doc)
        relax["problemType"] = "linear_programming"
        for v in relax["decisionVariables"]:
            v.update(domain="continuous", lowerBound=0, upperBound=1)
        lp = run(json.dumps(relax), HighsAdapter(in_process=True)).result
        milp = run(doc, HighsAdapter(in_process=True)).result
        assert lp.objective_value > float(best) + 1e-6
        assert any(0 < v < 1 for v in lp.primal_solution.values())
        assert Fraction(milp.objective_value).limit_denominator(10**6) == best


# ============================================================================ infeasibility
class TestInfeasibility:
    def test_integer_infeasible_with_feasible_relaxation_is_not_certified(self) -> None:
        doc = spec([dvar("X", "integer", 0, 5)], var("X"), [con("EQ", mul(2, var("X")), "==", 1)])
        r = run(doc, HighsAdapter(in_process=True)).result
        assert r.solver_termination is SolverTermination.INFEASIBLE
        assert r.outcome is MathOutcome.UNKNOWN  # no exact certificate for integer infeasibility
        assert r.metadata["milp_status"] == "INFEASIBLE"
        assert claim(r, K.INFEASIBILITY).status is S.INCONCLUSIVE
        assert "no usable Farkas ray" in r.metadata["relaxation_check"]

    def test_relaxation_infeasible_milp_is_certified_by_exact_farkas(self) -> None:
        doc = spec(
            [dvar("X", "integer", 0, 10), dvar("Y", "integer", 0, 10)], add(var("X"), var("Y")),
            [con("A", add(var("X"), mul(-1, var("Y"))), ">=", 1),
             con("B", add(var("Y"), mul(-1, var("X"))), ">=", 1)],
        )  # fmt: skip
        r = run(doc, HighsAdapter(in_process=True)).result
        assert r.outcome is MathOutcome.INFEASIBLE
        assert r.metadata["certificate_source"] == "lp_relaxation_farkas"
        assert claim(r, K.INFEASIBILITY).status is S.VERIFIED
        assert r.infeasibility_evidence is not None

    def test_interval_conflict_certifies_without_extra_solve(self) -> None:
        doc = spec([dvar("X", "binary", None, None), dvar("Y", "binary", None, None)],
                   add(var("X"), var("Y")), [con("C", add(var("X"), var("Y")), ">=", 5)])  # fmt: skip
        fake = FakeAdapter({"termination": SolverTermination.INFEASIBLE})
        r = run(doc, fake).result
        assert r.outcome is MathOutcome.INFEASIBLE and len(fake.requests) == 1


# ============================================================================ domains and bounds
class TestDomainsAndBounds:
    @pytest.mark.parametrize(
        ("variables", "ptype", "code"),
        [
            (
                [dvar("X", "semi_continuous")],
                "mixed_integer_linear_programming",
                "VARIABLE_DOMAIN_UNSUPPORTED",
            ),
            (
                [dvar("X", "categorical")],
                "mixed_integer_linear_programming",
                "VARIABLE_DOMAIN_UNSUPPORTED",
            ),
            ([dvar("X", "integer")], "linear_programming", "VARIABLE_DOMAIN_UNSUPPORTED"),
            (
                [dvar("X", "binary", None, None)],
                "linear_programming",
                "VARIABLE_DOMAIN_UNSUPPORTED",
            ),
            (
                [dvar("X", "continuous")],
                "mixed_integer_linear_programming",
                "MILP_WITHOUT_INTEGER_VARIABLES",
            ),
            (
                [dvar("X", "integer", 0.5, 5)],
                "mixed_integer_linear_programming",
                "INTEGER_BOUND_NOT_INTEGRAL",
            ),
            (
                [dvar("X", "integer", 0, 4.5)],
                "mixed_integer_linear_programming",
                "INTEGER_BOUND_NOT_INTEGRAL",
            ),
            (
                [dvar("X", "binary", 0, 2)],
                "mixed_integer_linear_programming",
                "BINARY_BOUNDS_INVALID",
            ),
            (
                [dvar("X", "binary", -1, 1)],
                "mixed_integer_linear_programming",
                "BINARY_BOUNDS_INVALID",
            ),
            (
                [dvar("X", "integer", 6, 2)],
                "mixed_integer_linear_programming",
                "BOUND_CONTRADICTION_EXACT",
            ),
            (
                [dvar("X", "integer", discreteValues=[1, 2])],
                "mixed_integer_linear_programming",
                "DISCRETE_VALUES_NOT_ALLOWED",
            ),
        ],
    )
    def test_invalid_domains_and_bounds_are_rejected_explicitly(
        self, variables: list[Any], ptype: str, code: str
    ) -> None:
        fake = FakeAdapter({})
        out = run(spec(variables, var("X"), [], problem_type=ptype), fake)
        assert out.rejection is not None and out.rejection.code == code, out.rejection
        assert fake.requests == []  # nothing was solved

    def test_binary_defaults_to_unit_bounds_and_types_reach_the_solver(self) -> None:
        fake = FakeAdapter({"primal_solution": (1.0, 2.0, 0.5), "objective_value": -3.5})
        doc = spec([dvar("B", "binary", None, None), dvar("I", "integer", 0, 9), dvar("C", "continuous", 0, 1)],
                   add(var("B"), var("I"), var("C")), [])  # fmt: skip
        r = run(doc, fake).result
        req = fake.requests[0]
        assert req.problem.var_types == ("B", "I", "C")
        assert (req.problem.col_lower[0], req.problem.col_upper[0]) == (0.0, 1.0)
        assert r.outcome is MathOutcome.UNKNOWN
        assert r.metadata["milp_status"] == "SOLVER_REPORTED_WITHIN_GAP"

    def test_canonical_builder_enforces_integer_domains(self) -> None:
        F = Fraction
        for col, code in (
            (ColumnSpec("x", F(0), F(2), "B"), "BINARY_BOUNDS_INVALID"),
            (ColumnSpec("x", None, F(1), "B"), "BINARY_BOUNDS_INVALID"),
            (ColumnSpec("x", F(1, 2), F(3), "I"), "INTEGER_BOUND_NOT_INTEGRAL"),
            (ColumnSpec("x", F(0), F(3), "X"), "INVALID_VARIABLE_TYPE"),  # type: ignore[arg-type]
        ):
            with pytest.raises(CanonicalLPError) as e:
                build_canonical_lp([col], objective_cost={"x": F(1)}, objective_constant=F(0),
                                   objective_sense="minimize", rows=[])  # fmt: skip
            assert e.value.code == code


# ============================================================================ identity and transport
def _model(types: tuple[str, ...]) -> Any:
    F = Fraction
    cols = [ColumnSpec(f"x{j}", F(0), F(4), t) for j, t in enumerate(types)]  # type: ignore[arg-type]
    return build_canonical_lp(cols, objective_cost={c.variable_id: F(j + 1) for j, c in enumerate(cols)},
                              objective_constant=F(0), objective_sense="maximize",
                              rows=[RowSpec("r", {c.variable_id: F(1) for c in cols}, None, F(5))])  # fmt: skip


class TestIdentityAndTransport:
    def test_lp_identity_is_unchanged_and_milp_identity_differs(self) -> None:
        lp, also_lp, milp = _model(("C", "C")), _model(("C", "C")), _model(("I", "C"))
        assert lp.var_types == () and lp.model_sha256 == also_lp.model_sha256
        assert b"varTypes" not in lp.canonical_bytes()
        assert milp.var_types == ("I", "C") and milp.model_sha256 != lp.model_sha256
        ir_lp, _ = lower_ranged_lp(lp)
        ir_milp, _ = lower_ranged_lp(milp)
        assert ir_lp.var_types == () and ir_milp.var_types == ("I", "C")
        assert ir_lp.ir_sha256 != ir_milp.ir_sha256

    def test_dropping_integrality_from_the_ir_is_caught_by_the_lowering_check(self) -> None:
        milp = _model(("I", "B" if False else "I"))
        ir, report = lower_ranged_lp(milp)
        assert verify_lowering(milp, ir, report).valid
        import dataclasses

        stripped = dataclasses.replace(ir, var_types=())
        check = verify_lowering(milp, stripped, report)
        assert not check.valid and any("integrality" in m for m in check.mismatches)

    def test_payload_round_trip_binds_variable_types_into_the_ir_hash(self) -> None:
        ir, _ = lower_ranged_lp(_model(("I", "C")))
        payload = LoweredLPPayload.from_lowered(ir)
        assert payload.var_types == ("I", "C") and payload.to_lowered() == ir
        req = WorkerRequest(request_id="r", model_sha256="0" * 64, ir_sha256=ir.ir_sha256,
                            compiler_version="t", problem=payload)  # fmt: skip
        again = WorkerRequest.from_json_bytes(req.to_json_bytes())
        assert again.problem.var_types == ("I", "C")
        with pytest.raises(ValueError):  # claiming the LP hash for an MILP payload
            WorkerRequest(request_id="r", model_sha256="0" * 64,
                          ir_sha256=lower_ranged_lp(_model(("C", "C")))[0].ir_sha256,
                          compiler_version="t", problem=payload)  # fmt: skip
        with pytest.raises(ValueError):
            LoweredLPPayload(**{**payload.model_dump(), "var_types": ("I",)})
        with pytest.raises(ValueError):  # an all-continuous type list must be omitted
            LoweredLPPayload(**{**payload.model_dump(), "var_types": ("C", "C")})

    def test_old_lp_json_without_new_fields_still_parses(self) -> None:
        ir, _ = lower_ranged_lp(_model(("C", "C")))
        req = WorkerRequest(request_id="r", model_sha256="0" * 64, ir_sha256=ir.ir_sha256,
                            compiler_version="t", problem=LoweredLPPayload.from_lowered(ir))  # fmt: skip
        doc = json.loads(req.to_json_bytes())
        doc["problem"].pop("varTypes")
        for k in ("mipRelativeGap", "mipAbsoluteGap"):
            doc["options"].pop(k)
        assert WorkerRequest.from_json_bytes(json.dumps(doc).encode()).problem.var_types is None


# ============================================================================ capability
class TestCapability:
    def test_milp_is_never_handed_to_an_lp_only_adapter(self) -> None:
        doc, _ = knapsack(1)
        lp_only = LpOnlyAdapter({})
        out = run(doc, lp_only)
        assert out.rejection is not None and out.rejection.code == "PROBLEM_CLASS_UNSUPPORTED"
        assert lp_only.requests == [] and out.result.outcome is MathOutcome.FAILED

    def test_capability_declarations(self) -> None:
        assert adapter_capabilities(HighsAdapter()) == LP_AND_MILP
        assert adapter_capabilities(object()) == frozenset({ProblemClass.LP})


# ============================================================================ statuses and integrality
class TestStatusesAndIntegrality:
    DOC = spec([dvar("X", "integer", 0, 5), dvar("Y", "integer", 0, 5)], add(var("X"), var("Y")),
               [con("C", add(var("X"), var("Y")), "<=", 3)])  # fmt: skip

    def test_fractional_integer_value_is_refuted_even_if_solver_says_optimal(self) -> None:
        r = run(
            self.DOC, FakeAdapter({"primal_solution": (1.5, 1.5), "objective_value": -3.0})
        ).result
        assert r.outcome is MathOutcome.UNKNOWN
        assert claim(r, K.PRIMAL_FEASIBILITY).status is S.REFUTED
        assert "integrality violation 1/2" in claim(r, K.PRIMAL_FEASIBILITY).details

    def test_near_integral_incumbent_is_verified_exactly_after_snapping(self) -> None:
        r = run(
            self.DOC,
            FakeAdapter({"primal_solution": (0.9999999999, 2.0000000001), "objective_value": -3.0}),
        ).result
        assert (
            r.outcome is MathOutcome.UNKNOWN and r.metadata["incumbent_source"] == "integer_snapped"
        )
        assert r.metadata["incumbent_verification"] == "VERIFIED_EXACT"
        c = claim(r, K.PRIMAL_FEASIBILITY)
        assert c.status is S.VERIFIED and c.level.value == "EXACT_RATIONAL"

    def test_inconsistent_objective_blocks_solved(self) -> None:
        r = run(
            self.DOC, FakeAdapter({"primal_solution": (1.0, 2.0), "objective_value": -99.0})
        ).result
        assert r.outcome is MathOutcome.UNKNOWN and r.metadata["objective_consistency"].startswith(
            "MISMATCH"
        )
        assert r.metadata["incumbent_verification"] == "OBJECTIVE_INCONSISTENT"
        assert r.metadata["optimality_status"] == "NOT_APPLICABLE"

    def test_timeout_with_incumbent_is_feasible_not_optimal(self) -> None:
        r = run(self.DOC, FakeAdapter({"status": WorkerStatus.TIMED_OUT, "termination": SolverTermination.TIME_LIMIT,
                                        "primal_solution": (1.0, 1.0), "objective_value": -2.0,
                                        "mip_dual_bound": 3.0, "mip_gap": 0.5, "incumbent_available": True})).result  # fmt: skip
        assert r.outcome is MathOutcome.UNKNOWN and r.metadata["milp_status"] == "FEASIBLE"
        assert r.objective_value == 2.0 and r.optimality_tier is OptimalityTier.NONE
        assert r.metadata["solver_reported_mip_gap"] == "0.5"
        assert r.metadata["solver_reported_mip_dual_bound"] == "3.0"
        assert r.metadata[
            "optimality_status"
        ] == "NOT_PROVEN" and not independently_verified_optimal(r)

    def test_timeout_without_incumbent(self) -> None:
        r = run(self.DOC, FakeAdapter({"status": WorkerStatus.TIMED_OUT, "termination": SolverTermination.TIME_LIMIT,
                                        "incumbent_available": False})).result  # fmt: skip
        assert r.outcome is MathOutcome.UNKNOWN and r.metadata["milp_status"] == "TIME_LIMIT"
        assert r.primal_solution is None and r.objective_value is None

    def test_solver_error_is_a_failure(self) -> None:
        from qorvexa.solver_fabric.worker_contract import WorkerFailure, WorkerFailureCode

        r = run(self.DOC, FakeAdapter({"status": WorkerStatus.FAILED, "termination": SolverTermination.NUMERICAL_ERROR,
                                        "failure": WorkerFailure(code=WorkerFailureCode.SOLVER_ERROR, message="boom")})).result  # fmt: skip
        assert r.outcome is MathOutcome.FAILED and r.metadata["milp_status"] == "ERROR"

    def test_status_classification_table(self) -> None:
        T, W = SolverTermination, WorkerStatus
        cases = [
            ((T.OPTIMAL, W.FINISHED, "", True), MilpStatus.SOLVER_REPORTED_WITHIN_GAP),
            ((T.OPTIMAL, W.FINISHED, "", False), MilpStatus.UNKNOWN),
            ((T.TIME_LIMIT, W.TIMED_OUT, "", True), MilpStatus.FEASIBLE),
            ((T.TIME_LIMIT, W.TIMED_OUT, "", False), MilpStatus.TIME_LIMIT),
            ((T.SUPERVISOR_KILLED, W.TIMED_OUT, "", False), MilpStatus.TIME_LIMIT),
            ((T.INTERRUPTED, W.FAILED, "CANCELLED", False), MilpStatus.CANCELLED),
            ((T.INTERRUPTED, W.FINISHED, "", False), MilpStatus.INTERRUPTED),
            ((T.INFEASIBLE, W.FINISHED, "", False), MilpStatus.INFEASIBLE),
            ((T.UNBOUNDED, W.FINISHED, "", False), MilpStatus.UNBOUNDED),
            ((T.NUMERICAL_ERROR, W.FAILED, "", False), MilpStatus.ERROR),
            ((T.OTHER, W.FINISHED, "", False), MilpStatus.UNKNOWN),
        ]
        for args, expected in cases:
            assert classify_milp_status(*args) is expected, args

    def test_real_time_limit_never_reports_optimal(self) -> None:
        n, m = 40, 12
        ids = [f"X{k}" for k in range(n)]
        cons = [con(f"R{i}", add(*[mul((i * 7 + k * 13) % 17 + 1, var(ids[k])) for k in range(n)]), "<=", 60 + i)
                for i in range(m)]  # fmt: skip
        doc = spec([dvar(i, "binary", None, None) for i in ids],
                   add(*[mul((k * 11) % 19 + 1, var(ids[k])) for k in range(n)]), cons)  # fmt: skip
        # This instance needs ~1 s and ~100 nodes to prove optimality on the reference machine, so a
        # 1 ms limit cannot finish: real HiGHS stops with TIME_LIMIT and no incumbent.
        none = run(
            doc,
            HighsAdapter(in_process=True),
            solver_options=SolverOptions(time_limit_seconds=0.001),
        ).result
        assert none.solver_termination is SolverTermination.TIME_LIMIT
        assert none.outcome is MathOutcome.UNKNOWN and none.primal_solution is None
        assert none.metadata["milp_status"] in ("TIME_LIMIT", "FEASIBLE")
        # With 20 ms HiGHS usually holds an incumbent (timing-dependent, so both branches are checked):
        r = run(
            doc,
            HighsAdapter(in_process=True),
            solver_options=SolverOptions(time_limit_seconds=0.02),
        ).result
        if r.solver_termination is SolverTermination.TIME_LIMIT:
            assert r.outcome is MathOutcome.UNKNOWN
            assert r.metadata["milp_status"] in ("FEASIBLE", "TIME_LIMIT")
        else:  # finished within the limit: still only solver-reported optimality
            assert r.outcome is MathOutcome.UNKNOWN
            assert r.metadata["milp_status"] == "SOLVER_REPORTED_WITHIN_GAP"
        assert not independently_verified_optimal(r) and not independently_verified_optimal(none)


# ============================================================================ direct execution and pool
class TestExecution:
    def test_direct_highs_execution_reports_mip_metadata(self) -> None:
        F = Fraction
        cols = [ColumnSpec(f"x{k}", F(0), F(1), "B") for k in range(3)]
        model = build_canonical_lp(cols, objective_cost={"x0": F(6), "x1": F(5), "x2": F(4)},
                                   objective_constant=F(0), objective_sense="maximize",
                                   rows=[RowSpec("cap", {"x0": F(4), "x1": F(3), "x2": F(2)}, None, F(5))])  # fmt: skip
        ir, _ = lower_ranged_lp(model)
        req = WorkerRequest(request_id="direct", model_sha256=model.model_sha256, ir_sha256=ir.ir_sha256,
                            compiler_version="t", problem=LoweredLPPayload.from_lowered(ir))  # fmt: skip
        resp = solve_with_highs(req)
        assert resp.termination is SolverTermination.OPTIMAL and resp.incumbent_available is True
        assert resp.objective_value == pytest.approx(
            -9.0
        )  # min-form of max 6x0+5x1+4x2 -> picks x1,x2
        assert resp.primal_solution is not None and [round(v) for v in resp.primal_solution] == [
            0,
            1,
            1,
        ]
        assert resp.dual_solution is None and resp.farkas_ray is None and resp.primal_ray is None
        assert (
            resp.mip_gap == 0.0
            and resp.mip_node_count is not None
            and resp.mip_dual_bound == pytest.approx(-9.0)
        )

    def test_subprocess_adapter_solves_milp(self) -> None:
        doc, best = knapsack(4)
        r = run(doc, HighsAdapter()).result
        assert (
            r.outcome is MathOutcome.UNKNOWN and r.solver_termination is SolverTermination.OPTIMAL
        )
        assert Fraction(r.objective_value).limit_denominator(10**6) == best

    def test_multi_worker_pool_runs_concurrent_milp_and_lp_jobs(self) -> None:
        import threading

        cases = [knapsack(s) for s in range(3)] + [mixed(s) for s in range(3)]
        lp_doc = spec(
            [dvar("X", "continuous", 0, 3)], var("X"), [], problem_type="linear_programming"
        )
        pool = SolverPool(PoolConfig(max_workers=3, max_queue=16))
        out: dict[int, Any] = {}
        try:
            orch = LPOrchestrator(pool)

            def go(i: int, doc: str) -> None:
                out[i] = orch.solve_json(doc, job_id=f"pool-{i}")

            threads = [threading.Thread(target=go, args=(i, d)) for i, (d, _) in enumerate(cases)]
            threads.append(threading.Thread(target=go, args=(99, lp_doc)))
            for t in threads:
                t.start()
            for t in threads:
                t.join(120)
        finally:
            rep = pool.shutdown(drain=True)
        assert rep.unterminated_pids == () and all(not pid_alive(p) for p in pool.known_pids())
        for i, (_, best) in enumerate(cases):
            r = out[i].result
            assert r.outcome is MathOutcome.UNKNOWN and r.metadata["solver_adapter"] == "HiGHS-pool"
            assert Fraction(r.objective_value).limit_denominator(10**6) == best
            assert r.metadata["milp_status"] == "SOLVER_REPORTED_WITHIN_GAP"
            assert claim(r, K.PRIMAL_FEASIBILITY).status is S.VERIFIED
            assert not independently_verified_optimal(r)
        lp = out[99].result
        assert lp.outcome is MathOutcome.SOLVED and lp.objective_value == pytest.approx(3.0)
        assert independently_verified_optimal(lp)  # the LP path is unchanged
        assert (
            "milp_status" not in lp.metadata and lp.optimality_tier is OptimalityTier.GAP_NUMERICAL
        )


def test_lowered_lp_positional_construction_stays_compatible() -> None:
    ir = LoweredLP(1, 0, (1.0,), (0.0,), (1.0,), (), (), (0,), (), (), 0.0)
    assert ir.var_types == () and not ir.is_mip and math.isfinite(ir.offset)


# ============================================================================ approved result semantics
class TestSolverReportedOptimalityIsNotVerifiedOptimality:
    """HiGHS OPTIMAL within the MIP gap is solver-reported optimality, never an independent proof."""

    DOC = spec([dvar("X", "integer", 0, 5), dvar("Y", "integer", 0, 5)], add(var("X"), var("Y")),
               [con("C", add(var("X"), var("Y")), "<=", 3)])  # fmt: skip

    def test_highs_optimal_alone_cannot_create_a_solved_result(self) -> None:
        # a perfectly consistent solver answer with OPTIMAL termination, gap 0 and a matching bound
        reply = {"primal_solution": (1.0, 2.0), "objective_value": -3.0, "mip_dual_bound": -3.0,
                 "mip_gap": 0.0, "mip_node_count": 1, "incumbent_available": True}  # fmt: skip
        r = run(self.DOC, FakeAdapter(reply)).result
        assert r.solver_termination is SolverTermination.OPTIMAL  # raw status preserved
        assert r.outcome is MathOutcome.UNKNOWN and r.outcome is not MathOutcome.SOLVED
        assert r.metadata["optimality_status"] == "SOLVER_REPORTED_WITHIN_GAP"
        assert not independently_verified_optimal(r)

    def test_feasible_integer_incumbent_stays_available_and_verified(self) -> None:
        r = run(
            self.DOC, FakeAdapter({"primal_solution": (1.0, 2.0), "objective_value": -3.0})
        ).result
        assert r.primal_solution == {"X": 1.0, "Y": 2.0} and r.objective_value == 3.0
        c = claim(r, K.PRIMAL_FEASIBILITY)
        assert c.status is S.VERIFIED and c.level.value == "EXACT_RATIONAL"
        assert r.metadata["incumbent_verification"] == "VERIFIED_EXACT"
        assert r.lowering_evidence is not None

    def test_time_limited_incumbents_never_become_optimal(self) -> None:
        for term, status in ((SolverTermination.TIME_LIMIT, WorkerStatus.TIMED_OUT),
                             (SolverTermination.ITERATION_LIMIT, WorkerStatus.FINISHED),
                             (SolverTermination.INTERRUPTED, WorkerStatus.FINISHED)):  # fmt: skip
            r = run(self.DOC, FakeAdapter({"status": status, "termination": term,
                                           "primal_solution": (1.0, 2.0), "objective_value": -3.0,
                                           "mip_gap": 0.0, "mip_dual_bound": -3.0})).result  # fmt: skip
            assert r.outcome is MathOutcome.UNKNOWN, term
            assert (
                r.metadata["milp_status"] == "FEASIBLE"
                and r.metadata["optimality_status"] == "NOT_PROVEN"
            )
            assert not independently_verified_optimal(r)

    def test_mip_gap_and_bound_are_metadata_not_certificates(self) -> None:
        reply = {"primal_solution": (1.0, 2.0), "objective_value": -3.0, "mip_dual_bound": -3.0,
                 "mip_gap": 0.0}  # fmt: skip
        r = run(self.DOC, FakeAdapter(reply)).result
        assert r.gap_evidence is None and r.optimality_tier is OptimalityTier.NONE
        assert r.find_claim(K.DUAL_GAP, status=S.VERIFIED) is None
        assert claim(r, K.DUAL_GAP).status is S.NOT_ATTEMPTED
        assert "are not evidence" in claim(r, K.DUAL_GAP).details
        assert r.metadata["solver_reported_mip_gap"] == "0.0"
        assert r.metadata["solver_reported_mip_dual_bound"] == "-3.0"
        forbidden = {
            "mip_gap",
            "mip_dual_bound",
            "verified_mip_gap",
            "verified_dual_bound",
            "verified_bound",
        }
        assert not forbidden & set(r.metadata)  # no key presents the bound or gap as verified

    def test_downstream_consumers_cannot_mistake_solver_status_for_verified_optimality(
        self,
    ) -> None:
        """Every verified-optimality signal a consumer could check (outcome, tier, gap evidence,
        VERIFIED DUAL_GAP claim, the helper) is absent for an MILP and present for an LP."""
        doc, _ = knapsack(3)
        r = run(doc, HighsAdapter(in_process=True)).result
        assert r.outcome is not MathOutcome.SOLVED
        assert r.optimality_tier is OptimalityTier.NONE and r.gap_evidence is None
        assert r.find_claim(K.DUAL_GAP, status=S.VERIFIED) is None
        assert r.metadata["optimality_independently_verified"] == "false"
        assert not independently_verified_optimal(r)
        # the LP path: the same helper is True, so the distinction is visible to consumers
        lp_doc = spec(
            [dvar("X", "continuous", 0, 3)], var("X"), [], problem_type="linear_programming"
        )
        lp = run(lp_doc, HighsAdapter(in_process=True)).result
        assert lp.outcome is MathOutcome.SOLVED and independently_verified_optimal(lp)
        assert (
            lp.optimality_tier is OptimalityTier.GAP_NUMERICAL and "milp_status" not in lp.metadata
        )

    def test_lp_semantics_are_unchanged(self) -> None:
        """LP: SOLVED still requires the verified numerical gap; a feasible point without a usable
        dual stays UNKNOWN exactly as before MILP support."""
        lp_doc = spec(
            [dvar("X", "continuous", 0, 3)], var("X"), [], problem_type="linear_programming"
        )
        no_dual = run(
            lp_doc, FakeAdapter({"primal_solution": (3.0,), "objective_value": -3.0})
        ).result
        assert (
            no_dual.outcome is MathOutcome.UNKNOWN
            and no_dual.optimality_tier is OptimalityTier.NONE
        )
        assert "optimality_status" not in no_dual.metadata
        with_dual = run(lp_doc, FakeAdapter({"primal_solution": (3.0,), "objective_value": -3.0,
                                             "dual_solution": ()})).result  # fmt: skip
        assert with_dual.outcome is MathOutcome.SOLVED and independently_verified_optimal(with_dual)


# ============================================================================ completion-assignment tests
def pure_integer(seed: int) -> tuple[str, Fraction | None]:
    """max a*x + b*y over integers 0..8 with two knapsack-like rows; exact enumeration.
    Returns None as the optimum when no integer point is feasible."""
    a, b = 3 + seed % 4, 5 + seed % 3
    r1, r2 = 17 + 3 * (seed % 5), 4 + seed % 3
    feasible = [
        (x, y)
        for x in range(9)
        for y in range(9)
        if 3 * x + 4 * y <= r1 and x - y >= -r2 + seed % 2
    ]
    best = max((a * x + b * y for x, y in feasible), default=None)
    doc = spec(
        [dvar("X", "integer", 0, 8), dvar("Y", "integer", 0, 8)],
        add(mul(a, var("X")), mul(b, var("Y"))),
        [con("R1", add(mul(3, var("X")), mul(4, var("Y"))), "<=", r1),
         con("R2", add(var("X"), mul(-1, var("Y"))), ">=", -r2 + seed % 2)],
    )  # fmt: skip
    return doc, None if best is None else Fraction(best)


def mixed_all_domains(seed: int) -> tuple[str, Fraction]:
    """max 4b + 3i + 2y with binary b, integer i in 0..4, continuous y in [0, 6];
    i + y <= 5.5 + 2b,  2b + i <= 5.  For fixed (b, i) the best y is min(6, 5.5 + 2b - i)."""
    wb, wi = 4 + seed % 3, 3 + seed % 2
    best: Fraction | None = None
    for b in (0, 1):
        for i in range(5):
            if 2 * b + i > 5:
                continue
            y = min(Fraction(6), Fraction(11, 2) + 2 * b - i)
            if y < 0:
                continue
            val = wb * b + wi * i + 2 * y
            best = val if best is None or val > best else best
    assert best is not None
    doc = spec(
        [dvar("B", "binary", None, None), dvar("I", "integer", 0, 4), dvar("Y", "continuous", 0, 6)],
        add(mul(wb, var("B")), mul(wi, var("I")), mul(2, var("Y"))),
        [con("R1", add(var("I"), var("Y"), mul(-2, var("B"))), "<=", 5.5),
         con("R2", add(mul(2, var("B")), var("I")), "<=", 5)],
    )  # fmt: skip
    return doc, best


class TestMoreOracles:
    @pytest.mark.parametrize("seed", range(10))
    def test_pure_integer_matches_enumeration(self, seed: int) -> None:
        doc, best = pure_integer(seed)
        r = run(doc, HighsAdapter(in_process=True)).result
        assert best is not None  # the generated family is always feasible
        assert r.metadata["milp_status"] == "SOLVER_REPORTED_WITHIN_GAP"
        assert abs(r.objective_value - float(best)) <= 1e-5  # HiGHS tolerance, see mixed test
        assert all(abs(v - round(v)) < 1e-9 for v in r.primal_solution.values())
        assert claim(r, K.PRIMAL_FEASIBILITY).status is S.VERIFIED

    @pytest.mark.parametrize("seed", range(6))
    def test_binary_integer_continuous_matches_enumeration(self, seed: int) -> None:
        doc, best = mixed_all_domains(seed)
        r = run(doc, HighsAdapter(in_process=True)).result
        # The continuous variable can sit on a row at HiGHS's ~1e-7 feasibility tolerance, which moves
        # the objective by ~1e-6: the oracle comparison uses an explicit 1e-5 tolerance.
        assert abs(r.objective_value - float(best)) <= 1e-5
        x = r.primal_solution
        assert abs(x["B"] - round(x["B"])) < 1e-9 and round(x["B"]) in (0, 1)
        assert abs(x["I"] - round(x["I"])) < 1e-9
        assert claim(r, K.PRIMAL_FEASIBILITY).status is S.VERIFIED

    def test_enumeration_confirms_integer_infeasibility_with_feasible_relaxation(self) -> None:
        # 3x + 3y = 4, x, y integer in 0..8: no integer point (enumeration), relaxation feasible
        assert not [1 for x in range(9) for y in range(9) if 3 * x + 3 * y == 4]
        doc = spec([dvar("X", "integer", 0, 8), dvar("Y", "integer", 0, 8)], add(var("X"), var("Y")),
                   [con("E", add(mul(3, var("X")), mul(3, var("Y"))), "==", 4)])  # fmt: skip
        r = run(doc, HighsAdapter(in_process=True)).result
        assert r.solver_termination is SolverTermination.INFEASIBLE
        assert r.outcome is MathOutcome.UNKNOWN and r.primal_solution is None  # never "feasible"
        relaxed = json.loads(doc)
        relaxed["problemType"] = "linear_programming"
        for v in relaxed["decisionVariables"]:
            v["domain"] = "continuous"
        assert (
            run(json.dumps(relaxed), HighsAdapter(in_process=True)).result.outcome
            is MathOutcome.SOLVED
        )


class TestCandidateVerification:
    """The verifier judges the candidate itself, whatever the solver claims."""

    DOC = spec([dvar("B", "binary", None, None), dvar("I", "integer", 0, 4), dvar("Y", "continuous", 0, 6)],
               add(var("B"), var("I"), var("Y")),
               [con("C", add(var("I"), var("Y")), "<=", 5)])  # fmt: skip

    def _r(self, x: tuple[float, float, float], obj: float | None = None, **extra: Any) -> Any:
        reply: dict[str, Any] = {
            "primal_solution": x,
            "objective_value": -(sum(x)) if obj is None else obj,
        }
        reply.update(extra)
        return run(self.DOC, FakeAdapter(reply)).result

    def test_binary_value_outside_its_domain_is_refuted(self) -> None:
        r = self._r((2.0, 1.0, 1.0))  # B = 2 violates the [0, 1] bound
        assert (
            r.outcome is MathOutcome.UNKNOWN and claim(r, K.PRIMAL_FEASIBILITY).status is S.REFUTED
        )
        assert r.metadata["incumbent_verification"] == "REFUTED"
        assert r.metadata["optimality_status"] == "NOT_APPLICABLE"

    def test_fractional_binary_is_refuted(self) -> None:
        r = self._r((0.5, 1.0, 1.0))
        assert (
            claim(r, K.PRIMAL_FEASIBILITY).status is S.REFUTED and r.outcome is MathOutcome.UNKNOWN
        )

    def test_constraint_violation_is_refuted_even_when_integral(self) -> None:
        r = self._r((1.0, 4.0, 3.0))  # I + Y = 7 > 5
        assert claim(r, K.PRIMAL_FEASIBILITY).status is S.REFUTED
        assert r.metadata["incumbent_verification"] == "REFUTED"

    def test_variable_bound_violation_is_refuted(self) -> None:
        assert (
            claim(self._r((1.0, 5.0, 0.0)), K.PRIMAL_FEASIBILITY).status is S.REFUTED
        )  # I = 5 > 4
        assert claim(self._r((1.0, 1.0, -0.5)), K.PRIMAL_FEASIBILITY).status is S.REFUTED  # Y < 0

    def test_optimal_termination_without_incumbent_is_not_feasible(self) -> None:
        r = run(self.DOC, FakeAdapter({})).result  # OPTIMAL, no primal at all
        assert (
            r.outcome is MathOutcome.UNKNOWN
            and r.primal_solution is None
            and r.objective_value is None
        )
        assert (
            r.metadata["milp_status"] == "UNKNOWN"
            and r.metadata["incumbent_verification"] == "NONE"
        )
        assert r.find_claim(K.PRIMAL_FEASIBILITY) is None

    def test_wrong_length_incumbent_is_ignored(self) -> None:
        r = self._r((1.0, 2.0, 1.0))  # valid, then a short one below
        assert r.metadata["incumbent_verification"] == "VERIFIED_EXACT"
        short = run(
            self.DOC, FakeAdapter({"primal_solution": (1.0, 2.0), "objective_value": -3.0})
        ).result
        assert short.primal_solution is None and "primal_solution_ignored" in short.metadata

    def test_objective_is_recomputed_not_trusted(self) -> None:
        r = self._r((1.0, 2.0, 1.0), obj=-100.0)  # feasible point, absurd claimed objective
        assert r.objective_value is None or r.objective_value != 100.0
        assert r.metadata["incumbent_verification"] == "OBJECTIVE_INCONSISTENT"
        ok = self._r((1.0, 2.0, 1.0))
        assert ok.objective_value == 4.0  # recomputed from the incumbent (maximization sense)

    def test_candidate_feasibility_and_solver_status_are_reported_separately(self) -> None:
        r = self._r(
            (1.0, 2.0, 1.0), status=WorkerStatus.TIMED_OUT, termination=SolverTermination.TIME_LIMIT
        )
        assert r.solver_termination is SolverTermination.TIME_LIMIT  # solver-reported
        assert r.metadata["incumbent_verification"] == "VERIFIED_EXACT"  # independent
        assert r.metadata["optimality_status"] == "NOT_PROVEN"  # evidence


class TestMoreValidation:
    def test_inconsistent_ranges_and_bounds(self) -> None:
        for variables, cons, code in (
            ([dvar("X", "binary", 1, 0)], [], "BOUND_CONTRADICTION_EXACT"),
            (
                [dvar("X", "integer", 3, 3)],
                [con("C", var("X"), "range", 5)],
                "CONSTRAINT_BOUND_FIELDS",
            ),
        ):
            fake = FakeAdapter({})
            doc = spec(variables, var("X"), cons)
            if cons:  # a range needs an upper bound: add one that contradicts the lower bound
                loaded = json.loads(doc)
                loaded["constraints"][0]["upperBoundValue"] = 2
                doc = json.dumps(loaded)
                code = "RANGE_INVERTED"
            out = run(doc, fake)
            assert out.rejection is not None and out.rejection.code == code, out.rejection
            assert fake.requests == []

    def test_compilation_is_deterministic(self) -> None:
        doc, _ = mixed_all_domains(1)
        hashes = set()
        for _ in range(3):
            fake = FakeAdapter({})
            run(doc, fake)
            hashes.add((fake.requests[0].model_sha256, fake.requests[0].ir_sha256))
        assert len(hashes) == 1
        fake = FakeAdapter({})
        run(doc, fake)
        a = fake.requests[0].problem
        assert a.var_types == ("B", "I", "C")
        assert (a.col_lower, a.col_upper) == ((0.0, 0.0, 0.0), (1.0, 4.0, 6.0))
        assert (
            a.cost == (-4.0 - 0.0 * 1, -3.0, -2.0) or a.cost[2] == -2.0
        )  # maximize -> negated costs


class TestPoolFaultsForMilp:
    """MILP jobs through a real pool: cancellation, crash, timeout and malformed IPC are mapped to the
    MILP status vocabulary and never produce a feasible-looking result."""

    FAULT = pathlib.Path(__file__).with_name("sf_pool_fault_worker.py")

    def _pool(self, mode: str, **kw: Any) -> SolverPool:
        import sys

        return SolverPool(PoolConfig(worker_argv=(sys.executable, str(self.FAULT), mode), **kw))

    def _request(self, rid: str, limit: float = 30.0) -> WorkerRequest:
        ir, _ = lower_ranged_lp(_model(("I", "C")))
        return WorkerRequest(request_id=rid, model_sha256="0" * 64, ir_sha256=ir.ir_sha256,
                             compiler_version="t", problem=LoweredLPPayload.from_lowered(ir),
                             options=SolverOptions(time_limit_seconds=limit))  # fmt: skip

    def _close(self, pool: SolverPool) -> None:
        rep = pool.shutdown(drain=False, timeout=20)
        assert rep.unterminated_pids == ()

    def test_cancellation_maps_to_cancelled_not_feasible(self) -> None:
        pool = self._pool("hang_on_solve", max_workers=1)
        try:
            assert pool.wait_ready(60)
            h = pool.submit(self._request("c1", limit=600))
            for _ in range(500):
                if h.state.value == "RUNNING":
                    break
                time.sleep(0.02)
            assert h.cancel()
            resp = h.result(10)
            assert resp.status is WorkerStatus.FAILED and resp.primal_solution is None
            assert (
                classify_milp_status(resp.termination, resp.status, resp.raw_solver_status, False)
                is MilpStatus.CANCELLED
            )
        finally:
            self._close(pool)

    def test_interruption_maps_to_interrupted(self) -> None:
        from qorvexa.solver_fabric.worker_contract import WorkerFailure, WorkerFailureCode

        doc, _ = knapsack(1)
        fake = FakeAdapter({"status": WorkerStatus.FAILED, "termination": SolverTermination.INTERRUPTED,
                            "raw_solver_status": "kInterrupt",
                            "failure": WorkerFailure(code=WorkerFailureCode.OTHER, message="interrupted")})  # fmt: skip
        r = run(doc, fake).result
        assert r.outcome is MathOutcome.FAILED and r.metadata["milp_status"] == "INTERRUPTED"

    def test_worker_crash_through_the_orchestrator_is_an_error(self) -> None:
        doc, _ = knapsack(1)
        pool = self._pool("crash_on_solve", max_workers=1)
        try:
            r = run(doc, pool).result
            assert r.outcome is MathOutcome.FAILED and r.primal_solution is None
            assert (
                r.metadata["milp_status"] == "ERROR"
                and r.solver_termination is SolverTermination.CRASHED
            )
        finally:
            self._close(pool)

    def test_supervisor_timeout_through_the_orchestrator_is_time_limit(self) -> None:
        doc, _ = knapsack(1)
        pool = self._pool("hang_on_solve", max_workers=1, timeout_buffer_s=0.3)
        try:
            r = run(doc, pool, solver_options=SolverOptions(time_limit_seconds=0.2)).result
            assert r.outcome is MathOutcome.UNKNOWN and r.primal_solution is None
            assert r.solver_termination is SolverTermination.SUPERVISOR_KILLED
            assert (
                r.metadata["milp_status"] == "TIME_LIMIT"
                and r.metadata["optimality_status"] == "NOT_APPLICABLE"
            )
        finally:
            self._close(pool)

    @pytest.mark.parametrize("mode", ["garbage", "bad_json", "wrong_seq", "wrong_binding", "lie"])
    def test_malformed_or_lying_workers_never_yield_a_verified_incumbent(self, mode: str) -> None:
        doc, best = knapsack(2)
        pool = self._pool(mode, max_workers=1)
        try:
            r = run(doc, pool).result
            if mode == "lie":  # structurally valid but wrong numbers: the verifier decides
                assert r.metadata.get("incumbent_verification") != "VERIFIED_EXACT" or (
                    Fraction(r.objective_value).limit_denominator(10**6) == best
                )
                assert r.objective_value != 12345.0
            else:
                assert r.outcome is MathOutcome.FAILED and r.primal_solution is None
        finally:
            self._close(pool)

    def test_lp_pool_execution_is_unaffected(self) -> None:
        lp_doc = spec(
            [dvar("X", "continuous", 0, 3)], var("X"), [], problem_type="linear_programming"
        )
        pool = SolverPool(PoolConfig(max_workers=2))
        try:
            for _ in range(3):
                r = run(lp_doc, pool).result
                assert r.outcome is MathOutcome.SOLVED and independently_verified_optimal(r)
        finally:
            self._close(pool)


# ============================================================================ sense-aware metadata review
POLICY = OrchestratorConfig().policy


def _mk(
    sense: str,
    obj_o: float,
    bound_o: float | None,
    gap: float | None,
    *,
    rep: float | None = ...,
    raw: Any = None,
):  # type: ignore[no-untyped-def,assignment]
    """Build check_mip_metadata arguments from ORIGINAL-sense numbers (the worker reports minimization form)."""
    sign = -1.0 if sense == "maximize" else 1.0
    reported = sign * obj_o if rep is ... else rep
    return check_mip_metadata(
        sense,
        sign * obj_o,
        reported,
        None if bound_o is None else sign * bound_o,
        gap,
        raw or {},
        POLICY,
    )


def _expected_gap(p: float, d: float) -> float:
    return abs(p - d) / abs(p)


class TestSenseAwareMetadata:
    """Direction of the dual bound depends on the objective sense; gap is |p - d| / |p| (HiGHS)."""

    @pytest.mark.parametrize("obj", [5.0, -5.0, 250.0, -0.37])
    def test_minimize_bound_must_not_exceed_the_objective(self, obj: float) -> None:
        good = _mk("minimize", obj, obj - 1.0, _expected_gap(obj, obj - 1.0))
        assert (good.state, good.bound, good.gap) == ("CONSISTENT", "BOUND_OK", "MATCH")
        bad = _mk("minimize", obj, obj + 1.0, _expected_gap(obj, obj + 1.0))
        assert bad.state == "INCONSISTENT" and bad.bound == "WRONG_DIRECTION"
        assert "MINIMIZE" in bad.detail and "exceeds" in bad.detail

    @pytest.mark.parametrize("obj", [5.0, -5.0, 250.0, -0.37])
    def test_maximize_bound_must_not_be_below_the_objective(self, obj: float) -> None:
        good = _mk("maximize", obj, obj + 1.0, _expected_gap(obj, obj + 1.0))
        assert (good.state, good.bound, good.gap) == ("CONSISTENT", "BOUND_OK", "MATCH")
        bad = _mk("maximize", obj, obj - 1.0, _expected_gap(obj, obj - 1.0))
        assert bad.state == "INCONSISTENT" and bad.bound == "WRONG_DIRECTION"
        assert "MAXIMIZE" in bad.detail and "is below" in bad.detail

    def test_the_two_senses_are_not_interchangeable(self) -> None:
        # the same ORIGINAL-sense numbers are right for one sense and wrong for the other
        assert _mk("maximize", 10.0, 12.0, 0.2).state == "CONSISTENT"
        assert _mk("minimize", 10.0, 12.0, 0.2).state == "INCONSISTENT"
        assert _mk("minimize", 10.0, 8.0, 0.2).state == "CONSISTENT"
        assert _mk("maximize", 10.0, 8.0, 0.2).state == "INCONSISTENT"

    @pytest.mark.parametrize("sense", ["minimize", "maximize"])
    def test_direction_tolerance_boundary(self, sense: str) -> None:
        obj = 5.0
        tol = POLICY.absolute_gap_tolerance + POLICY.relative_gap_tolerance * max(1.0, abs(obj))
        away = 1.0 if sense == "minimize" else -1.0  # the wrong side of the objective
        inside = _mk(sense, obj, obj + away * 0.9 * tol, None)
        outside = _mk(sense, obj, obj + away * 1.1 * tol, None)
        assert inside.bound == "BOUND_OK" and outside.bound == "WRONG_DIRECTION"
        assert _mk(sense, obj, obj, None).bound == "BOUND_OK"  # equal is fine

    def test_gap_must_match_the_highs_formula(self) -> None:
        obj, bound = 8.0, 6.0  # minimize: gap = 2 / 8 = 0.25
        assert _mk("minimize", obj, bound, 0.25).gap == "MATCH"
        assert _mk("minimize", obj, bound, 0.5).gap == "MISMATCH"
        # the old max(1, |p|) variant must NOT be accepted for |p| < 1: p = 0.4, d = 0.3, gap = 0.25
        assert _mk("minimize", 0.4, 0.3, 0.25).gap == "MATCH"
        wrong = _mk("minimize", 0.4, 0.3, 0.1 / max(1.0, 0.4))  # 0.1 would be the max(1,|p|) value
        assert wrong.gap == "MISMATCH" and wrong.state == "INCONSISTENT"

    def test_gap_tolerance_boundary(self) -> None:
        expected = _expected_gap(8.0, 6.0)
        edge = GAP_ABS_TOL + GAP_REL_TOL * expected
        assert _mk("minimize", 8.0, 6.0, expected + 0.9 * edge).gap == "MATCH"
        assert _mk("minimize", 8.0, 6.0, expected + 2.0 * edge).gap == "MISMATCH"
        assert _mk("minimize", 8.0, 6.0, expected - 2.0 * edge).gap == "MISMATCH"

    @pytest.mark.parametrize("sense", ["minimize", "maximize"])
    def test_zero_primal_never_divides_by_zero(self, sense: str) -> None:
        away = 1.0 if sense == "maximize" else -1.0  # the correct side of a zero objective
        # primal == bound == 0 -> gap 0
        assert _mk(sense, 0.0, 0.0, 0.0).gap == "MATCH"
        assert _mk(sense, 0.0, 0.0, 0.3).gap == "MISMATCH"
        # near-zero primal (|p| <= 1e-9) is treated as zero, not divided by
        assert _mk(sense, 1e-12, 0.0, 0.0).gap == "MATCH"
        # primal 0 with a different bound: HiGHS reports an INFINITE gap
        finite = _mk(sense, 0.0, away * 3.0, 3.0)
        assert finite.gap == "MISMATCH" and finite.state == "INCONSISTENT"  # finite gap is wrong
        assert "expected infinite" in finite.detail
        unconfirmed = _mk(sense, 0.0, away * 3.0, None)
        assert unconfirmed.gap == "INFINITE_UNCONFIRMED" and unconfirmed.state == "CONSISTENT"
        confirmed = _mk(sense, 0.0, away * 3.0, None, raw={"mip_gap_raw": "inf"})
        assert confirmed.gap == "INFINITE_CONFIRMED" and confirmed.state == "CONSISTENT"

    def test_infinite_and_unavailable_solver_metadata_is_explicit(self) -> None:
        none = _mk("minimize", 5.0, None, None)
        assert (none.state, none.bound, none.gap) == ("UNAVAILABLE", "UNAVAILABLE", "UNAVAILABLE")
        neg_inf = _mk(
            "minimize", 5.0, None, None, raw={"mip_dual_bound_raw": "-inf", "mip_gap_raw": "inf"}
        )
        assert (neg_inf.bound, neg_inf.gap, neg_inf.state) == (
            "INFINITE",
            "INFINITE_CONFIRMED",
            "CONSISTENT",
        )
        # a finite gap beside an infinite bound is contradictory
        assert (
            _mk("minimize", 5.0, None, 0.3, raw={"mip_dual_bound_raw": "-inf"}).state
            == "INCONSISTENT"
        )
        # +inf / nan lower bounds cannot coexist with a feasible incumbent
        for raw_bound in ("inf", "nan"):
            r = _mk("minimize", 5.0, None, None, raw={"mip_dual_bound_raw": raw_bound})
            assert r.bound == "INVALID" and r.state == "INCONSISTENT"
        # solver gave a bound but no primal: its gap cannot be reproduced
        no_primal = _mk("minimize", 5.0, 4.0, 0.2, rep=None)
        assert no_primal.gap == "UNAVAILABLE" and no_primal.bound == "BOUND_OK"
        # infinite gap claimed although primal and bound are finite and nonzero
        assert _mk("minimize", 5.0, 4.0, None, raw={"mip_gap_raw": "inf"}).state == "INCONSISTENT"

    def test_missing_verified_incumbent_is_unavailable(self) -> None:
        r = check_mip_metadata("minimize", None, 5.0, 4.0, 0.2, {}, POLICY)
        assert r.state == "UNAVAILABLE" and "no verified incumbent" in r.detail

    def test_offset_is_part_of_both_numbers(self) -> None:
        # objective 3 + offset 7 = 10 and bound 8 + 7 = 15?? no: both already include the offset
        assert _mk("minimize", 10.0, 9.0, _expected_gap(10.0, 9.0)).state == "CONSISTENT"
        # a bound that forgot the offset (3 instead of 10-ish) has the right direction for a
        # minimization but the wrong gap, which exposes the mixed convention
        forgot = _mk("minimize", 10.0, 3.0 - 0.0, 1.0 / 10.0)
        assert forgot.gap == "MISMATCH"


class TestOffsetsEndToEnd:
    """The recomputed objective and the solver's numbers use one convention, offsets included."""

    @staticmethod
    def _doc(direction: str, offset: float) -> str:
        return spec([dvar("X", "integer", 0, 5), dvar("Y", "integer", 0, 5)],
                    add(lit(offset), var("X"), var("Y")), [con("C", add(var("X"), var("Y")), "<=", 3)],
                    direction=direction)  # fmt: skip

    def test_maximize_with_offset_accepts_the_right_convention_and_rejects_a_dropped_offset(
        self,
    ) -> None:
        # max 10 + x + y at (1, 2): objective 13; the worker reports minimization form: -13
        ok = run(self._doc("maximize", 10.0), FakeAdapter({"primal_solution": (1.0, 2.0), "objective_value": -13.0,
                                                           "mip_dual_bound": -13.0, "mip_gap": 0.0})).result  # fmt: skip
        assert (
            ok.metadata["solver_metadata_consistency"] == "CONSISTENT"
            and ok.objective_value == 13.0
        )
        # a bound that dropped the offset (min form -3 vs verified -13) is above the incumbent: wrong
        dropped = run(self._doc("maximize", 10.0), FakeAdapter({"primal_solution": (1.0, 2.0), "objective_value": -13.0,
                                                                "mip_dual_bound": -3.0, "mip_gap": 0.0})).result  # fmt: skip
        assert dropped.metadata["solver_metadata_consistency"] == "INCONSISTENT"
        assert (
            dropped.metadata["milp_status"] == "FEASIBLE"
            and dropped.metadata["optimality_status"] == "NOT_PROVEN"
        )
        # an objective that dropped the offset is caught by the independent recomputation
        no_off = run(
            self._doc("maximize", 10.0),
            FakeAdapter({"primal_solution": (1.0, 2.0), "objective_value": -3.0}),
        ).result
        assert no_off.metadata["incumbent_verification"] == "OBJECTIVE_INCONSISTENT"

    def test_minimize_with_negative_offset(self) -> None:
        # min -5 + x + y at (0, 0): objective -5, bound -6 is a valid lower bound; gap 1/5
        r = run(self._doc("minimize", -5.0), FakeAdapter({"primal_solution": (0.0, 0.0), "objective_value": -5.0,
                                                          "mip_dual_bound": -6.0, "mip_gap": 0.2})).result  # fmt: skip
        assert (
            r.metadata["solver_metadata_consistency"] == "CONSISTENT" and r.objective_value == -5.0
        )
        wrong_dir = run(self._doc("minimize", -5.0), FakeAdapter({"primal_solution": (0.0, 0.0), "objective_value": -5.0,
                                                                  "mip_dual_bound": -4.0, "mip_gap": 0.2})).result  # fmt: skip
        assert wrong_dir.metadata["solver_metadata_consistency"] == "INCONSISTENT"

    @pytest.mark.parametrize(
        ("direction", "offset", "expected"),
        [
            ("minimize", 7.0, 7.0),
            ("minimize", -3.0, -3.0),
            ("maximize", 10.0, 13.0),
            ("maximize", -20.0, -17.0),
        ],
    )
    def test_real_highs_with_offsets_is_consistent(
        self, direction: str, offset: float, expected: float
    ) -> None:
        r = run(self._doc(direction, offset), HighsAdapter(in_process=True)).result
        assert abs(r.objective_value - expected) < 1e-9
        assert r.metadata["solver_metadata_consistency"] == "CONSISTENT", r.metadata
        assert r.metadata["milp_status"] == "SOLVER_REPORTED_WITHIN_GAP"

    def test_real_highs_zero_and_negative_objectives(self) -> None:
        zero = spec([dvar("X", "integer", 0, 5), dvar("Y", "integer", 0, 5)], add(var("X"), var("Y")), [],
                    direction="minimize")  # optimum exactly 0  # fmt: skip
        r0 = run(zero, HighsAdapter(in_process=True)).result
        assert (
            r0.objective_value == 0.0 and r0.metadata["solver_metadata_consistency"] == "CONSISTENT"
        )
        neg = spec([dvar("X", "integer", 0, 5), dvar("Y", "integer", 0, 5)],
                   add(lit(-3), mul(-1, var("X")), mul(-1, var("Y"))), [con("C", add(var("X"), var("Y")), ">=", 2)],
                   direction="maximize")  # max -3 - x - y  ->  -5  # fmt: skip
        rn = run(neg, HighsAdapter(in_process=True)).result
        assert abs(rn.objective_value - (-5.0)) < 1e-9
        assert rn.metadata["solver_metadata_consistency"] == "CONSISTENT"

    def test_adapter_preserves_non_finite_solver_metadata_instead_of_dropping_it(self) -> None:
        ir, _ = lower_ranged_lp(_model(("I", "I")))
        req = WorkerRequest(request_id="raw", model_sha256="0" * 64, ir_sha256=ir.ir_sha256, compiler_version="t",
                            problem=LoweredLPPayload.from_lowered(ir),
                            options=SolverOptions(time_limit_seconds=0.0001))  # fmt: skip
        resp = solve_with_highs(req)
        if resp.mip_dual_bound is None and resp.incumbent_available is not None:
            assert "mip_dual_bound_raw" in resp.diagnostics  # never silently dropped
        if resp.incumbent_available and resp.mip_gap is None:
            assert "mip_gap_raw" in resp.diagnostics
        assert resp.raw_solver_status  # raw HiGHS status always kept


class TestRawCandidatePreservation:
    DOC = TestStatusesAndIntegrality.DOC

    def test_normalization_is_recorded_and_the_raw_candidate_is_returned_unmodified(self) -> None:
        raw = (0.9999995, 2.0)  # within the 1e-6 integrality tolerance, not exactly integral
        r = run(self.DOC, FakeAdapter({"primal_solution": raw, "objective_value": -3.0})).result
        assert (r.primal_solution["X"], r.primal_solution["Y"]) == raw  # not polished in the result
        assert r.metadata["candidate_normalization"] == "INTEGER_SNAP"
        assert r.metadata["verified_candidate"] == "integer_snapped"
        assert 0 < float(r.metadata["candidate_normalization_max_change"]) <= 1e-6
        assert 0 < float(r.metadata["raw_candidate_integrality_violation"]) <= 1e-6
        assert r.objective_value == pytest.approx(2.9999995, abs=1e-12)  # of the RAW candidate
        assert float(r.metadata["verified_candidate_objective"]) == 3.0  # of the normalized copy
        c = claim(r, K.PRIMAL_FEASIBILITY)
        assert c.level.value == "EXACT_RATIONAL" and "integer_snapped" in c.details

    def test_exact_candidate_is_not_normalized(self) -> None:
        r = run(
            self.DOC, FakeAdapter({"primal_solution": (1.0, 2.0), "objective_value": -3.0})
        ).result
        assert (
            r.metadata["candidate_normalization"] == "NONE"
            and r.metadata["verified_candidate"] == "raw"
        )
        assert "candidate_normalization_max_change" not in r.metadata

    def test_a_fractional_candidate_is_never_normalized(self) -> None:
        r = run(
            self.DOC, FakeAdapter({"primal_solution": (0.5, 2.0), "objective_value": -2.5})
        ).result
        assert r.metadata["candidate_normalization"] == "NONE"
        assert r.metadata["incumbent_verification"] == "REFUTED"
        assert (r.primal_solution["X"], r.primal_solution["Y"]) == (0.5, 2.0)


class TestMetadataNeverBeatsVerification:
    DOC = TestStatusesAndIntegrality.DOC

    def test_inconsistent_metadata_blocks_the_optimal_label_but_keeps_the_verified_incumbent(
        self,
    ) -> None:
        r = run(self.DOC, FakeAdapter({"primal_solution": (1.0, 2.0), "objective_value": -3.0,
                                       "mip_dual_bound": -1.0, "mip_gap": 0.0})).result  # fmt: skip
        assert r.solver_termination is SolverTermination.OPTIMAL  # raw status preserved
        assert r.metadata["solver_metadata_consistency"] == "INCONSISTENT"
        assert (
            r.metadata["milp_status"] == "FEASIBLE"
            and r.metadata["optimality_status"] == "NOT_PROVEN"
        )
        assert r.metadata["solver_reported_mip_dual_bound"] == "-1.0"  # raw metadata kept for audit
        assert claim(r, K.PRIMAL_FEASIBILITY).status is S.VERIFIED and r.primal_solution is not None

    def test_inconsistent_metadata_with_an_unverified_incumbent_is_never_feasible(self) -> None:
        r = run(self.DOC, FakeAdapter({"primal_solution": (4.0, 4.0), "objective_value": -8.0,
                                       "mip_dual_bound": -1.0, "mip_gap": 0.0})).result  # fmt: skip
        assert claim(r, K.PRIMAL_FEASIBILITY).status is S.REFUTED  # x + y = 8 > 3
        assert (
            r.metadata["milp_status"] == "UNKNOWN"
            and r.metadata["optimality_status"] == "NOT_APPLICABLE"
        )
        assert r.metadata["solver_metadata_consistency"] == "UNAVAILABLE"

    def test_missing_incumbent_with_reported_bound_is_not_a_solution(self) -> None:
        r = run(
            self.DOC,
            FakeAdapter({"mip_dual_bound": -3.0, "mip_gap": 0.0, "incumbent_available": False}),
        ).result
        assert (
            r.outcome is MathOutcome.UNKNOWN
            and r.primal_solution is None
            and r.objective_value is None
        )
        assert (
            r.metadata["milp_status"] == "UNKNOWN"
            and r.metadata["solver_metadata_consistency"] == "UNAVAILABLE"
        )
        assert r.metadata["solver_reported_mip_dual_bound"] == "-3.0"
        assert r.metadata["solver_reported_incumbent_available"] == "false"

    def test_unavailable_bound_is_recorded_and_not_invented(self) -> None:
        r = run(
            self.DOC, FakeAdapter({"primal_solution": (1.0, 2.0), "objective_value": -3.0})
        ).result
        assert r.metadata["solver_metadata_consistency"] == "UNAVAILABLE"
        assert (
            "solver_reported_mip_dual_bound" not in r.metadata
            and "solver_reported_mip_gap" not in r.metadata
        )
        assert r.metadata["objective_convention"].startswith("minimization form including offset")

    def test_real_highs_time_limited_metadata_is_consistent_and_never_optimal(self) -> None:
        n = 40
        ids = [f"X{k}" for k in range(n)]
        cons = [con(f"R{i}", add(*[mul((i * 7 + k * 13) % 17 + 1, var(ids[k])) for k in range(n)]), "<=", 60 + i)
                for i in range(12)]  # fmt: skip
        doc = spec([dvar(i, "binary", None, None) for i in ids],
                   add(*[mul((k * 11) % 19 + 1, var(ids[k])) for k in range(n)]), cons)  # fmt: skip
        for limit in (0.03, 0.2):
            r = run(
                doc,
                HighsAdapter(in_process=True),
                solver_options=SolverOptions(time_limit_seconds=limit),
            ).result
            if r.metadata.get("incumbent_verification", "").startswith("VERIFIED"):
                assert r.metadata["solver_metadata_consistency"] == "CONSISTENT", (
                    limit,
                    r.metadata,
                )
                assert r.metadata["milp_status"] in ("FEASIBLE", "SOLVER_REPORTED_WITHIN_GAP")
                if r.solver_termination is SolverTermination.TIME_LIMIT:
                    assert r.metadata["milp_status"] == "FEASIBLE"
