"""One direct test for each P0 requirement not already proved by the other re-verification tests."""

from __future__ import annotations

from fractions import Fraction

import pytest

from qorvexa.contracts.solver_runtime import (
    MathOutcome,
    SolverRuntimeResult,
    SolverTermination,
)
from qorvexa.verification.recheck import RECHECK_ID, recheck_result
from qorvexa.verification.verifier import GAP_POLICY_ID
from tests.test_production_planning import canon, example_min_cost, example_product_mix, solved_dto
from tests.test_result_recheck import rebuilt
from tests.test_result_recheck_numerics import FEASIBLE_ONLY, incumbent, model
from tests.test_solver_port import loaded_by

F = Fraction


@pytest.mark.parametrize(
    ("lower", "upper", "good", "bad"),
    [
        pytest.param(None, F(10), [0.0, 10.0], [10.001], id="at_most"),
        pytest.param(F(10), None, [10.0, 50.0], [9.999], id="at_least"),
        pytest.param(F(10), F(10), [10.0], [9.999, 10.001], id="equal"),
        pytest.param(F(5), F(10), [5.0, 10.0], [4.999, 10.001], id="ranged"),
    ],
)
def test_every_constraint_direction_is_enforced(
    lower: Fraction | None, upper: Fraction | None, good: list[float], bad: list[float]
) -> None:
    m = model([F(0)], [({0: F(1)}, lower, upper)])
    for x in good:
        assert recheck_result(m, incumbent(m, [x], 0.0), FEASIBLE_ONLY).accepted, x
    for x in bad:
        check = recheck_result(m, incumbent(m, [x], 0.0), FEASIBLE_ONLY)
        assert check.code == "PRIMAL_INFEASIBLE", x


@pytest.mark.parametrize("broken", range(3))
def test_each_row_is_checked_on_its_own(broken: int) -> None:
    rows = [({j: F(1)}, None, F(1)) for j in range(3)]
    m = model([F(0)] * 3, [(r[0], r[1], r[2]) for r in rows])
    x = [1.0, 1.0, 1.0]
    x[broken] = 1.5
    check = recheck_result(m, incumbent(m, x, 0.0), FEASIBLE_ONLY)
    assert check.code == "PRIMAL_INFEASIBLE" and f"row r{broken} " in check.detail


def roomy_min_cost() -> dict[str, object]:
    """min 2A + 3B, A >= 10, B >= 5; capacity 22 leaves feasible points above the optimum 35."""
    raw = example_min_cost()
    raw["resources"][0]["capacity"] = "22"
    return raw


@pytest.mark.parametrize(
    ("raw", "sense", "optimum", "value", "worse", "worse_value"),
    [
        (example_product_mix(), "maximize", (20.0, 60.0), 2600.0, (10.0, 10.0), 700.0),
        (roomy_min_cost(), "minimize", (10.0, 5.0), 35.0, (11.0, 5.0), 37.0),
    ],
)
def test_both_objective_senses(
    raw: dict[str, object],
    sense: str,
    optimum: tuple[float, float],
    value: float,
    worse: tuple[float, float],
    worse_value: float,
) -> None:
    _, m = canon(raw)
    assert m.original_sense == sense
    best = recheck_result(m, solved_dto(m, optimum, m.variable_ids, value))
    assert best.accepted and best.objective is not None and Fraction(best.objective) == value
    inferior = recheck_result(m, solved_dto(m, worse, m.variable_ids, worse_value))
    assert inferior.code == "OPTIMALITY_NOT_VERIFIED"
    flipped = recheck_result(m, solved_dto(m, optimum, m.variable_ids, -value))
    assert flipped.code == "OBJECTIVE_MISMATCH"


def test_variable_names_must_match_the_model_exactly() -> None:
    _, m = canon(example_product_mix())
    result = solved_dto(m, (20.0, 60.0), (m.variable_ids[0], "VAR-9999"), 2600.0)
    assert recheck_result(m, result).code == "PRIMAL_KEYS"


@pytest.mark.parametrize(
    "termination",
    [SolverTermination.TIME_LIMIT, SolverTermination.CRASHED, SolverTermination.OPTIMAL],
)
def test_failed_and_pointless_results_are_refused_even_when_incumbents_are_allowed(
    termination: SolverTermination,
) -> None:
    _, m = canon(example_product_mix())
    good = solved_dto(m, (20.0, 60.0), m.variable_ids, 2600.0)
    common = {
        "solver_termination": termination,
        "lowering_evidence": good.lowering_evidence,
        "claims": (good.claims[0],),
    }
    nothing = SolverRuntimeResult(outcome=MathOutcome.UNKNOWN, **common)  # type: ignore[arg-type]
    failed = SolverRuntimeResult(
        outcome=MathOutcome.FAILED,
        failure_details="worker died",
        primal_solution=good.primal_solution,
        objective_value=2600.0,
        **common,  # type: ignore[arg-type]
    )
    for result in (nothing, failed):
        check = recheck_result(m, result, FEASIBLE_ONLY)
        assert not check.accepted and check.code == "NO_MATHEMATICAL_CLAIM"


def test_forged_metadata_and_producer_provenance_never_become_the_gates_own() -> None:
    _, m = canon(example_product_mix())
    boast = {"optimality_independently_verified": "true", "verified_by": RECHECK_ID}
    bad = rebuilt(solved_dto(m, (10.0, 10.0), m.variable_ids, 700.0), metadata=boast)
    assert recheck_result(m, bad).code == "OPTIMALITY_NOT_VERIFIED"
    good = solved_dto(m, (20.0, 60.0), m.variable_ids, 2600.0)
    assert good.gap_evidence is not None and good.gap_evidence.policy_id == "p"
    check = recheck_result(m, good)
    assert (check.verifier, check.policy_id) == (RECHECK_ID, GAP_POLICY_ID)
    assert check.model_sha256 == m.model_sha256


def test_importing_the_verifier_loads_no_solver() -> None:
    assert loaded_by("qorvexa.verification.recheck") == []
