"""R2: domain code reaches optimization through ``SolverPort``; the Canonical Problem IR is
independent of the Solver Fabric; old import paths keep working.

The fakes here never fabricate mathematics: they record calls and either replay a result that the
real verified pipeline produced, or return nothing. The trust-boundary tests corrupt such results on
purpose to pin down what the downstream gate does and does not catch.
"""

from __future__ import annotations

import ast
import importlib
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from qorvexa.contracts.solver_port import SolverPort, SolverPortOutcome
from qorvexa.contracts.solver_runtime import SolverRuntimeResult
from qorvexa.industrial.co_orchestration import optimize as co_optimize
from qorvexa.industrial.decision_intelligence import solve_run
from qorvexa.industrial.decision_intelligence.models import Admitted, Rejection, ScenarioRun
from qorvexa.industrial.decision_intelligence.trust import admit, recompute_model_sha256
from qorvexa.industrial.production_planning import compile_problem, validate_planning_dict
from qorvexa.industrial.production_planning.admission import AdmissionError, AdmissionPolicy
from qorvexa.industrial.production_planning.compiler import CompiledFormulation
from qorvexa.industrial.production_planning.model import PlanningProblem
from qorvexa.solver_fabric import LPOrchestrator
from qorvexa.solver_fabric.highs_adapter import HighsAdapter
from tests.test_production_planning import example_min_cost, example_product_mix

SRC = Path(__file__).resolve().parents[1] / "src" / "qorvexa"
IR_MODULES = ("affine", "canonical_lp", "encoding_a", "exact", "lp_intake", "raw_ingress")
LEGACY = AdmissionPolicy.LEGACY_UNVERIFIED  # the example models carry no unit evidence


@dataclass(frozen=True)
class Outcome:
    result: SolverRuntimeResult | None
    model_sha256: str | None


@dataclass
class RecordingPort:
    """A ``SolverPort`` that records every call and returns a prepared outcome."""

    outcome: Outcome
    calls: list[tuple[bytes | str, str | None]] = field(default_factory=list)

    def solve_json(self, raw: bytes | str, job_id: str | None = None) -> Outcome:
        self.calls.append((raw, job_id))
        return self.outcome


@dataclass(frozen=True)
class Solved:
    problem: PlanningProblem
    formulation: CompiledFormulation
    result: SolverRuntimeResult
    model_sha256: str


def _solve_for_real(payload: dict[str, Any]) -> Solved:
    problem = validate_planning_dict(payload)
    formulation = compile_problem(problem)
    outcome = LPOrchestrator(HighsAdapter()).solve_json(formulation.spec_json, job_id="real")
    assert outcome.result is not None and outcome.model_sha256 is not None
    return Solved(problem, formulation, outcome.result, outcome.model_sha256)


@pytest.fixture(scope="module")
def mix() -> Solved:
    return _solve_for_real(example_product_mix())


@pytest.fixture(scope="module")
def other() -> Solved:
    return _solve_for_real(example_min_cost())


def run_through(port: SolverPort, solved: Solved, **kwargs: Any) -> ScenarioRun:
    return solve_run(port, "S1", solved.problem, solved.formulation, policy=LEGACY, **kwargs)


def forged(result: SolverRuntimeResult, **changes: Any) -> SolverRuntimeResult:
    """A new result built through the validating constructor (``model_copy`` refuses updates)."""
    data = {name: getattr(result, name) for name in type(result).model_fields}
    return type(result)(**{**data, **changes})


# ============================================================================ the port in use
class TestDomainUsesThePort:
    def test_the_port_receives_the_compiled_spec_once_with_the_scenario_id(
        self, mix: Solved
    ) -> None:
        port = RecordingPort(Outcome(mix.result, mix.model_sha256))
        run = run_through(port, mix)
        assert port.calls == [(mix.formulation.spec_json, "S1")]
        assert run.result is mix.result and run.model_sha256 == mix.model_sha256

    def test_an_explicit_job_id_is_forwarded(self, mix: Solved) -> None:
        port = RecordingPort(Outcome(mix.result, mix.model_sha256))
        run_through(port, mix, job_id="job-42")
        assert [job for _, job in port.calls] == ["job-42"]

    def test_a_replayed_real_result_passes_the_trust_gate(self, mix: Solved) -> None:
        verdict = admit(run_through(RecordingPort(Outcome(mix.result, mix.model_sha256)), mix))
        assert isinstance(verdict, Admitted)

    def test_a_rejected_admission_never_reaches_the_port(self, mix: Solved) -> None:
        port = RecordingPort(Outcome(mix.result, mix.model_sha256))
        with pytest.raises(AdmissionError):  # STRICT needs unit evidence
            solve_run(port, "S1", mix.problem, mix.formulation, policy=AdmissionPolicy.STRICT)
        assert port.calls == []

    def test_a_model_hash_expectation_is_enforced_before_the_port(self, mix: Solved) -> None:
        port = RecordingPort(Outcome(mix.result, mix.model_sha256))
        with pytest.raises(AdmissionError):
            run_through(port, mix, expected_model_sha256="0" * 64)
        assert port.calls == []

    def test_co_orchestration_calls_the_port_once_for_an_admissible_candidate(
        self, mix: Solved
    ) -> None:
        port = RecordingPort(Outcome(mix.result, mix.model_sha256))
        out = co_optimize.solve_and_verify(port, "c1", mix.problem)
        assert [job for _, job in port.calls] == ["c1"]
        assert out.status is None and out.admitted is not None

    def test_co_orchestration_never_calls_the_port_when_the_unit_gate_refuses(
        self, mix: Solved, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def refuse(problem: PlanningProblem) -> None:
            raise RuntimeError("unit engine refused")

        monkeypatch.setattr(co_optimize, "unit_evidence_for", refuse)
        port = RecordingPort(Outcome(mix.result, mix.model_sha256))
        out = co_optimize.solve_and_verify(port, "c1", mix.problem)
        assert out.status is co_optimize.CandidateStatus.ADMISSION_REJECTED
        assert port.calls == [] and out.admitted is None

    def test_the_real_orchestrator_works_through_the_port_type(self, mix: Solved) -> None:
        port: SolverPort = LPOrchestrator(HighsAdapter())
        outcome: SolverPortOutcome = port.solve_json(mix.formulation.spec_json, job_id="typed")
        assert outcome.model_sha256 == mix.model_sha256
        assert isinstance(admit(run_through(port, mix)), Admitted)


# ============================================================================ trust boundary
class TestTrustBoundary:
    """What the downstream gate catches when a port misbehaves."""

    def verdict(self, solved: Solved, outcome: Outcome) -> Admitted | Rejection:
        return admit(run_through(RecordingPort(outcome), solved))

    def code(self, solved: Solved, outcome: Outcome) -> str:
        verdict = self.verdict(solved, outcome)
        assert isinstance(verdict, Rejection)
        return verdict.code

    def test_no_result(self, mix: Solved) -> None:
        assert self.code(mix, Outcome(None, mix.model_sha256)) == "NO_RESULT"

    def test_wrong_model_hash(self, mix: Solved) -> None:
        assert self.code(mix, Outcome(mix.result, "0" * 64)) == "MODEL_HASH_MISMATCH"

    def test_another_problems_result(self, mix: Solved, other: Solved) -> None:
        outcome = Outcome(other.result, other.model_sha256)
        assert self.code(mix, outcome) == "MODEL_HASH_MISMATCH"

    def test_another_problems_result_relabelled_with_the_right_hash(
        self, mix: Solved, other: Solved
    ) -> None:
        outcome = Outcome(other.result, mix.model_sha256)
        assert self.code(mix, outcome) == "MODEL_HASH_MISMATCH"

    def test_the_result_contract_refuses_tampering_by_copy(self, mix: Solved) -> None:
        with pytest.raises(TypeError, match="bypasses validation"):
            mix.result.model_copy(update={"claims": ()})

    @pytest.mark.parametrize("stripped", [{"claims": ()}, {"lowering_evidence": None}])
    def test_the_result_contract_refuses_a_solved_result_without_evidence(
        self, mix: Solved, stripped: dict[str, Any]
    ) -> None:
        with pytest.raises(ValueError, match="validation error"):
            forged(mix.result, **stripped)

    def test_a_primal_that_disagrees_with_the_objective(self, mix: Solved) -> None:
        """The point is the true optimum; only the reported value is wrong."""
        assert mix.result.objective_value is not None
        lie = forged(mix.result, objective_value=mix.result.objective_value * 10)
        assert self.code(mix, Outcome(lie, mix.model_sha256)) == "OBJECTIVE_MISMATCH"

    def test_the_gate_recomputes_the_model_hash_without_the_port(self, mix: Solved) -> None:
        run = run_through(RecordingPort(Outcome(mix.result, "f" * 64)), mix)
        assert recompute_model_sha256(run) == mix.model_sha256

    def test_an_infeasible_primal_with_forged_claims_is_rejected(self, mix: Solved) -> None:
        assert mix.result.primal_solution is not None and mix.result.objective_value is not None
        lie = forged(
            mix.result,
            primal_solution={k: v * 10 for k, v in mix.result.primal_solution.items()},
            objective_value=mix.result.objective_value * 10,
        )
        assert self.code(mix, Outcome(lie, mix.model_sha256)) == "UNVERIFIED_RESULT"


# ============================================================================ structure
def loaded_by(module: str) -> list[str]:
    """Solver modules present after importing ``module`` in a fresh interpreter."""
    code = (
        f"import sys, {module}\n"
        "bad = ('qorvexa.solver_fabric', 'highspy', 'ortools')\n"
        "print(','.join(sorted(m for m in sys.modules "
        "if any(m == b or m.startswith(b + '.') for b in bad))))\n"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    done = subprocess.run(  # noqa: S603 - fixed interpreter and code, no external input
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, check=False
    )
    assert done.returncode == 0, done.stderr
    return [m for m in done.stdout.strip().split(",") if m]


class TestDecoupling:
    @pytest.mark.parametrize(
        "module",
        [
            "qorvexa.contracts.solver_port",
            "qorvexa.problem_ir.raw_ingress",
            "qorvexa.problem_ir.encoding_a",
            "qorvexa.industrial.production_planning",
            "qorvexa.industrial.decision_intelligence",
            "qorvexa.industrial.governance.session",
            "qorvexa.industrial.co_orchestration.engine",
        ],
    )
    def test_importing_it_loads_no_solver_code(self, module: str) -> None:
        assert loaded_by(module) == []

    def test_the_only_production_implementation_of_the_port_is_the_verifying_orchestrator(
        self,
    ) -> None:
        # Tripwire. A SolverPort implementation is trusted to verify (see solver_port.py): adding
        # one must be a deliberate, reviewed change that updates this list.
        implementers = {
            f"{path.relative_to(SRC).as_posix()}:{node.name}"
            for path in SRC.rglob("*.py")
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.ClassDef)
            and any(isinstance(i, ast.FunctionDef) and i.name == "solve_json" for i in node.body)
        }
        assert implementers == {
            "contracts/solver_port.py:SolverPort",
            "contracts/solver_port.py:PlanningSolverPort",
            "solver_fabric/orchestrator.py:LPOrchestrator",
            # Reviewed: every attempt runs through LPOrchestrator (compile, solve, verify); the
            # adaptive layer only picks engines and reports the best verified attempt.
            "solver_fabric/adaptive_orchestrator.py:AdaptiveOrchestrator",
        }

    def test_nothing_in_the_source_uses_the_old_ir_paths(self) -> None:
        old = tuple(f"qorvexa.solver_fabric.{m}" for m in IR_MODULES)
        users = [
            f"{path.relative_to(SRC).as_posix()}:{node.lineno}"
            for path in SRC.rglob("*.py")
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.ImportFrom) and node.module in old
        ]
        assert users == []


# ============================================================================ compatibility
def reexports(module: str) -> list[tuple[str, str]]:
    """(source module, name) for every ``from X import name as name`` in a shim."""
    tree = ast.parse((SRC / "solver_fabric" / f"{module}.py").read_text(encoding="utf-8"))
    return [
        (node.module, alias.name)
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module
        for alias in node.names
        if alias.asname == alias.name
    ]


class TestOldImportPaths:
    @pytest.mark.parametrize("module", IR_MODULES)
    def test_every_reexport_is_the_very_same_object(self, module: str) -> None:
        shim = importlib.import_module(f"qorvexa.solver_fabric.{module}")
        names = reexports(module)
        assert names, "shim re-exports nothing"
        for source, name in names:
            assert source.startswith("qorvexa.problem_ir.")
            assert getattr(shim, name) is getattr(importlib.import_module(source), name), name

    @pytest.mark.parametrize("module", IR_MODULES)
    def test_every_public_definition_of_the_moved_module_is_reexported(self, module: str) -> None:
        tree = ast.parse((SRC / "problem_ir" / f"{module}.py").read_text(encoding="utf-8"))
        defined: set[str] = set()
        for node in tree.body:
            if isinstance(node, ast.ClassDef | ast.FunctionDef):
                defined.add(node.name)
            elif isinstance(node, ast.Assign):
                defined |= {t.id for t in node.targets if isinstance(t, ast.Name)}
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                defined.add(node.target.id)
        public = {n for n in defined if not n.startswith("_")}
        assert public <= {name for _, name in reexports(module)}

    def test_the_fabric_package_exports_are_the_ir_objects(self) -> None:
        fabric = importlib.import_module("qorvexa.solver_fabric")
        ir = importlib.import_module("qorvexa.problem_ir.raw_ingress")
        assert fabric.parse_problem_spec_json is ir.parse_problem_spec_json
        assert all(hasattr(fabric, name) for name in fabric.__all__)
