"""Real HiGHS mixed-integer incumbents from the fabric, judged by the re-verification gate.

The expected optima come from exhaustive enumeration (see ``test_sf_milp``), not from any solver.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any

import pytest

from qorvexa.contracts.solver_runtime import MathOutcome
from qorvexa.problem_ir.encoding_a import build_model_from_derived
from qorvexa.problem_ir.lp_intake import derive_problem_forms
from qorvexa.problem_ir.raw_ingress import parse_problem_spec_json
from qorvexa.solver_fabric.highs_adapter import HighsAdapter
from qorvexa.verification.recheck import FEASIBLE_UNPROVEN, Optimality, recheck_result
from qorvexa.verification.verifier import VerificationPolicy
from tests.test_result_recheck import rebuilt
from tests.test_sf_milp import knapsack, mixed, run

FEASIBLE_ONLY = VerificationPolicy(accept_unproven_feasible=True)


@pytest.mark.parametrize("make", [knapsack, mixed])
@pytest.mark.parametrize("seed", range(3))
def test_a_real_incumbent_is_admissible_only_as_unproven(make: Any, seed: int) -> None:
    document, best = make(seed)
    result = run(document, HighsAdapter(in_process=True)).result
    assert result is not None and result.outcome is MathOutcome.UNKNOWN
    model = build_model_from_derived(derive_problem_forms(parse_problem_spec_json(document)), None)

    assert recheck_result(model, result).code == "NO_MATHEMATICAL_CLAIM"  # default: closed
    check = recheck_result(model, result, FEASIBLE_ONLY)
    assert check.accepted and check.code == FEASIBLE_UNPROVEN, check
    assert check.optimality is Optimality.UNPROVEN
    assert check.objective is not None
    assert abs(Fraction(check.objective) - best) <= Fraction(1, 10**6)

    assert result.primal_solution is not None and result.objective_value is not None
    inflated = rebuilt(
        result,
        primal_solution={k: v + 1000.0 for k, v in result.primal_solution.items()},
    )
    assert not recheck_result(model, inflated, FEASIBLE_ONLY).accepted
    lie = rebuilt(result, objective_value=result.objective_value + 1.0)
    assert recheck_result(model, lie, FEASIBLE_ONLY).code == "OBJECTIVE_MISMATCH"
