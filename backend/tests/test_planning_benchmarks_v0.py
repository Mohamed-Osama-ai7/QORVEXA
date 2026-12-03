"""Automated validation & verification for QORVEXA Industrial LP Benchmarks (v0).

Covers ``backend/benchmarks/qorvexa/planning_cases.v0.jsonl``:
- JSONL integrity (unique IDs, no duplicate keys, no binary floats, complete metadata)
- Existing PlanningProblem validation, strict unit evidence, and deterministic LP compilation
- Independent exact-Fraction primal/dual/Farkas/unbounded verification of every reference solution
- End-to-end execution through the real HiGHS subprocess (`LPOrchestrator(HighsAdapter())`)
"""

from __future__ import annotations

import copy
import json
import math
import re
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from qorvexa.contracts.solver_runtime import JobState, MathOutcome, OptimalityTier
from qorvexa.contracts.solver_runtime import VerificationClaimKind as K
from qorvexa.contracts.solver_runtime import VerificationLevel as L
from qorvexa.industrial.production_planning import (
    ObjectiveMode,
    PlanningProblem,
    ReportStatus,
    build_production_report,
    compile_problem,
    parse_planning_json,
    validate_planning_dict,
)
from qorvexa.industrial.production_planning.admission import (
    AdmissionPolicy,
    AdmissionStatus,
    admit_for_solve,
)
from qorvexa.industrial.production_planning.unit_gate import compile_unit_gated
from qorvexa.industrial.units import (
    UnitStatus,
    planning_units_from_problem,
    validate_planning_units,
)
from qorvexa.industrial.units.evidence import UnitEvidence
from qorvexa.solver_fabric import (
    CanonicalRangedLP,
    LPOrchestrator,
    OrchestratorConfig,
    build_model_from_derived,
    derive_problem_forms,
    lower_ranged_lp,
)
from qorvexa.solver_fabric.highs_adapter import HighsAdapter
from qorvexa.solver_fabric.verifier import (
    check_primal,
    dual_bound_min_form,
    find_interval_conflict,
    verify_lowering,
    verify_unbounded,
)
from qorvexa.solver_fabric.worker_contract import LPAlgorithm, SolverOptions

BENCHMARK_PATH = (
    Path(__file__).resolve().parent.parent / "benchmarks" / "qorvexa" / "planning_cases.v0.jsonl"
)
CASE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,127}$")
ALLOWED_CATEGORIES = frozenset(
    {
        "product_mix",
        "multi_resource",
        "bottleneck_constrained",
        "demand_bounds",
        "cost_minimization",
        "infeasible",
        "unbounded",
    }
)
ALLOWED_OUTCOMES = frozenset({"SOLVED", "INFEASIBLE", "UNBOUNDED"})
TOL = 1e-6


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_float(_: str) -> Any:
    raise ValueError("Binary floats are forbidden in benchmark planning_problem definitions")


def _load_cases() -> list[dict[str, Any]]:
    raw_lines = BENCHMARK_PATH.read_text(encoding="utf-8").splitlines()
    assert raw_lines, "Benchmark JSONL file must not be empty"
    cases: list[dict[str, Any]] = []
    for idx, line in enumerate(raw_lines, start=1):
        assert line.strip(), f"Blank line at line {idx}"
        rec = json.loads(
            line,
            object_pairs_hook=_no_duplicate_keys,
            parse_float=_reject_float,
        )
        assert isinstance(rec, dict), f"Line {idx} must be a JSON object"
        cases.append(rec)
    return cases


CASES = _load_cases()
CASE_IDS = [c["case_id"] for c in CASES]


def _canon_from_problem(problem: PlanningProblem) -> tuple[Any, CanonicalRangedLP]:
    compiled = compile_problem(problem)
    derived = derive_problem_forms(compiled.to_spec())
    model = build_model_from_derived(derived, None)
    return compiled, model


class TestBenchmarkDatasetIntegrity:
    def test_minimum_coverage_and_unique_identifiers(self) -> None:
        assert len(CASES) >= 7
        assert len(set(CASE_IDS)) == len(CASE_IDS), "Duplicate case_id found"
        problem_ids = [c["planning_problem"]["metadata"]["problem_id"] for c in CASES]
        assert len(set(problem_ids)) == len(problem_ids), "Duplicate metadata.problem_id found"
        categories = {c["scenario_category"] for c in CASES}
        assert {
            "product_mix",
            "multi_resource",
            "bottleneck_constrained",
            "demand_bounds",
            "cost_minimization",
            "infeasible",
            "unbounded",
        } <= categories

    @pytest.mark.parametrize("case", CASES, ids=CASE_IDS)
    def test_schema_and_expected_metadata_complete(self, case: dict[str, Any]) -> None:
        required_top = {
            "schema_version",
            "case_id",
            "task",
            "scenario_category",
            "title",
            "description",
            "provenance",
            "evaluation_role",
            "units_strict_compatible",
            "assumptions",
            "planning_problem",
            "expected",
            "notes",
        }
        assert required_top <= set(case)
        assert case["schema_version"] == "planning_case/v0"
        assert CASE_ID_RE.match(case["case_id"])
        assert case["task"] == "production_planning_lp"
        assert case["scenario_category"] in ALLOWED_CATEGORIES
        assert isinstance(case["title"], str) and case["title"].strip()
        assert isinstance(case["description"], str) and case["description"].strip()
        assert isinstance(case["provenance"], str) and case["provenance"].strip()
        assert isinstance(case["evaluation_role"], str) and case["evaluation_role"].strip()
        assert isinstance(case["notes"], str) and case["notes"].strip()
        assert isinstance(case["units_strict_compatible"], bool)
        assert isinstance(case["assumptions"], list) and case["assumptions"]

        exp = case["expected"]
        assert isinstance(exp, dict)
        assert exp["objective_direction"] in {"maximize", "minimize"}
        assert exp["mathematical_outcome"] in ALLOWED_OUTCOMES
        product_ids = {p["id"] for p in case["planning_problem"]["products"]}
        resource_ids = {r["id"] for r in case["planning_problem"]["resources"]}

        if exp["mathematical_outcome"] == "SOLVED":
            assert exp["report_status"] == "VERIFIED_NUMERICAL_SOLUTION"
            assert isinstance(exp["optimal_objective_value"], str)
            assert isinstance(exp["decision_variables"], dict)
            assert isinstance(exp["dual_multipliers_min_form"], dict)
            assert isinstance(exp["bottleneck_resources"], list)
            assert set(exp["decision_variables"]) == product_ids
            assert set(exp["dual_multipliers_min_form"]) == resource_ids
            assert set(exp["bottleneck_resources"]) <= resource_ids
        elif exp["mathematical_outcome"] == "INFEASIBLE":
            assert exp["report_status"] == "INFEASIBLE_VERIFIED"
            assert exp["optimal_objective_value"] is None
            assert exp["decision_variables"] is None
            assert exp["dual_multipliers_min_form"] is None
            assert isinstance(exp["bottleneck_resources"], list)
            assert exp["bottleneck_resources"] == []
            assert isinstance(exp["infeasibility_conflict_resources"], list)
            assert set(exp["infeasibility_conflict_resources"]) <= resource_ids
            assert len(exp["infeasibility_conflict_resources"]) >= 1
        else:
            assert exp["report_status"] == "UNBOUNDED_VERIFIED"
            assert exp["optimal_objective_value"] is None
            assert exp["decision_variables"] is None
            assert exp["dual_multipliers_min_form"] is None
            assert isinstance(exp["bottleneck_resources"], list)
            assert exp["bottleneck_resources"] == []
            assert isinstance(exp["unbounded_direction"], dict)
            assert set(exp["unbounded_direction"]) == product_ids


class TestCompilationUnitsAndExactOracles:
    @pytest.mark.parametrize("case", CASES, ids=CASE_IDS)
    def test_validates_against_planning_model_and_units(self, case: dict[str, Any]) -> None:
        raw_json = json.dumps(case["planning_problem"])
        problem = parse_planning_json(raw_json)
        assert problem == validate_planning_dict(case["planning_problem"])

        expected_dir = case["expected"]["objective_direction"]
        if expected_dir == "maximize":
            assert problem.mode is ObjectiveMode.MAXIMIZE_MARGIN
        else:
            assert problem.mode is ObjectiveMode.MINIMIZE_COST

        if case["units_strict_compatible"]:
            units_inp = planning_units_from_problem(problem)
            unit_report = validate_planning_units(units_inp)
            assert unit_report.status is UnitStatus.CONSISTENT, unit_report.issues
            ev = UnitEvidence(inputs=units_inp, report_sha256=unit_report.sha256)
            compiled = compile_unit_gated(problem, ev)
            adm = admit_for_solve(problem, compiled, policy=AdmissionPolicy.STRICT, units=ev)
            assert adm.status is AdmissionStatus.ADMITTED_UNITS_VERIFIED

    @pytest.mark.parametrize("case", CASES, ids=CASE_IDS)
    def test_compilation_and_lowering_are_deterministic(self, case: dict[str, Any]) -> None:
        problem = validate_planning_dict(case["planning_problem"])
        c1, m1 = _canon_from_problem(problem)
        shuffled_raw = copy.deepcopy(case["planning_problem"])
        shuffled_raw["products"].reverse()
        shuffled_raw["resources"].reverse()
        shuffled_raw["consumptions"].reverse()
        c2, m2 = _canon_from_problem(validate_planning_dict(shuffled_raw))

        assert c1.spec_json == c2.spec_json
        assert c1.manifest.input_sha256 == c2.manifest.input_sha256
        assert m1.model_sha256 == m2.model_sha256

        ir, report = lower_ranged_lp(m1)
        chk = verify_lowering(m1, ir, report)
        assert chk.valid, chk.mismatches
        assert chk.values_rounded == 0

    @pytest.mark.parametrize("case", CASES, ids=CASE_IDS)
    def test_exact_mathematical_reference_certificate(self, case: dict[str, Any]) -> None:
        problem = validate_planning_dict(case["planning_problem"])
        compiled, model = _canon_from_problem(problem)
        exp = case["expected"]
        outcome = exp["mathematical_outcome"]

        if outcome == "SOLVED":
            x_exact = [
                Fraction(exp["decision_variables"][v.product_id])
                for v in compiled.manifest.variables
            ]
            pc = check_primal(model, x_exact)
            assert pc.exactly_feasible, f"{case['case_id']}: primal violation {pc.max_violation}"

            sign = Fraction(-1) if model.original_sense == "maximize" else Fraction(1)
            expected_obj = Fraction(exp["optimal_objective_value"])
            assert sign * pc.objective_min_form == expected_obj

            y_exact = [
                Fraction(exp["dual_multipliers_min_form"][k.resource_id])
                for k in compiled.manifest.constraints
            ]
            dual_val = dual_bound_min_form(model, y_exact)
            assert dual_val == pc.objective_min_form

            binding: list[str] = []
            for i, c_trace in enumerate(compiled.manifest.constraints):
                act = sum((a * x_exact[j] for j, a in model.rows[i]), Fraction(0))
                upper = model.row_upper[i]
                assert upper is not None and act <= upper
                if act == upper:
                    binding.append(c_trace.resource_id)
            assert sorted(binding) == sorted(exp["bottleneck_resources"])

        elif outcome == "INFEASIBLE":
            verdict = find_interval_conflict(model)
            assert verdict is not None and verdict.verified
            assert verdict.certificate_value is not None and verdict.certificate_value > 0
            conflict_row_ids = [
                c.constraint_id
                for c in compiled.manifest.constraints
                if c.resource_id in set(exp["infeasibility_conflict_resources"])
            ]
            assert any(cid in verdict.source for cid in conflict_row_ids)

        elif outcome == "UNBOUNDED":
            anchor = [Fraction(0)] * model.num_variables
            ray = [
                Fraction(exp["unbounded_direction"][v.product_id])
                for v in compiled.manifest.variables
            ]
            uv = verify_unbounded(model, anchor, ray)
            assert uv.verified, uv.reason
            assert uv.slope_min_form is not None and uv.slope_min_form < 0


class TestRealHighsSolverEndToEnd:
    @pytest.mark.parametrize("case", CASES, ids=CASE_IDS)
    def test_real_highs_pipeline_matches_benchmark_expectations(self, case: dict[str, Any]) -> None:
        assert case["units_strict_compatible"] is True, (
            f"{case['case_id']}: V0 benchmarks require strict unit compatibility"
        )
        problem = validate_planning_dict(case["planning_problem"])
        units_inp = planning_units_from_problem(problem)
        unit_report = validate_planning_units(units_inp)
        assert unit_report.status is UnitStatus.CONSISTENT
        ev = UnitEvidence(inputs=units_inp, report_sha256=unit_report.sha256)
        compiled = compile_unit_gated(problem, ev)
        adm = admit_for_solve(problem, compiled, policy=AdmissionPolicy.STRICT, units=ev)
        assert adm.units_verified

        exp = case["expected"]
        outcome = exp["mathematical_outcome"]

        if outcome == "UNBOUNDED":
            # Default presolve=True must fail closed (UNBOUNDED or UNKNOWN, never SOLVED)
            out_default = LPOrchestrator(HighsAdapter()).solve_json(
                compiled.spec_json, job_id=f"{case['case_id']}-default"
            )
            assert out_default.result is not None and out_default.model_sha256 is not None
            assert out_default.result.outcome in (MathOutcome.UNBOUNDED, MathOutcome.UNKNOWN)
            rep_default = build_production_report(
                compiled.manifest,
                out_default.result,
                expected_model_sha256=out_default.model_sha256,
            )
            assert rep_default.quantities == ()

            # Simplex with presolve=False yields an improving primal ray verified as UNBOUNDED
            cfg = OrchestratorConfig(
                solver_options=SolverOptions(presolve=False, algorithm=LPAlgorithm.SIMPLEX)
            )
            out_ray = LPOrchestrator(HighsAdapter(), cfg).solve_json(
                compiled.spec_json, job_id=f"{case['case_id']}-ray"
            )
            assert out_ray.result is not None and out_ray.model_sha256 is not None
            assert out_ray.result.outcome == MathOutcome.UNBOUNDED
            assert out_ray.result.unbounded_evidence is not None
            assert Fraction(out_ray.result.unbounded_evidence.objective_slope_min_form) < 0
            rep_ray = build_production_report(
                compiled.manifest,
                out_ray.result,
                expected_model_sha256=out_ray.model_sha256,
            )
            assert rep_ray.status == ReportStatus.UNBOUNDED_VERIFIED
            assert rep_ray.quantities == ()
            return

        out = LPOrchestrator(HighsAdapter()).solve_json(compiled.spec_json, job_id=case["case_id"])
        assert out.result is not None and out.model_sha256 is not None
        assert out.job.state == JobState.COMPLETED
        res = out.result
        rep = build_production_report(
            compiled.manifest, res, expected_model_sha256=out.model_sha256
        )

        if outcome == "INFEASIBLE":
            assert res.outcome == MathOutcome.INFEASIBLE
            assert res.infeasibility_evidence is not None
            assert Fraction(res.infeasibility_evidence.certificate_value) > 0
            assert rep.status == ReportStatus.INFEASIBLE_VERIFIED
            assert rep.quantities == ()
            return

        assert res.outcome == MathOutcome.SOLVED
        assert res.optimality_tier == OptimalityTier.GAP_NUMERICAL
        claims = {(c.claim_kind, c.level) for c in res.claims}
        assert (K.MODEL_LOWERING_VALIDATED, L.EXACT_RATIONAL) in claims
        assert (K.DUAL_GAP, L.NUMERICAL) in claims
        assert (K.DUAL_GAP, L.EXACT_RATIONAL) not in claims

        expected_obj = float(Decimal(exp["optimal_objective_value"]))
        assert res.objective_value is not None
        assert math.isclose(res.objective_value, expected_obj, abs_tol=TOL)

        assert rep.status == ReportStatus.VERIFIED_NUMERICAL_SOLUTION
        assert rep.objective_value is not None
        assert math.isclose(float(rep.objective_value), expected_obj, abs_tol=TOL)
        assert rep.objective_matches_runtime is True

        solved_q = {q.product_id: float(q.quantity) for q in rep.quantities}
        for pid, expected_val in exp["decision_variables"].items():
            assert math.isclose(solved_q[pid], float(Decimal(expected_val)), abs_tol=TOL)
        assert sorted(rep.bottleneck_resource_ids) == sorted(exp["bottleneck_resources"])
        assert all(d.meets_minimum for d in rep.demand)
        for u in rep.utilization:
            assert u.remaining >= -Decimal("1e-6") * max(Decimal(1), u.capacity)
