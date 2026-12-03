"""Build the durable ``SolverExecutionRecord`` from what the adaptive fabric reported."""

from __future__ import annotations

import hashlib

from qorvexa.contracts.solver_execution import (
    DELIVERABLE_STATES,
    AttemptRecord,
    SolverExecutionRecord,
    state_of_result,
)
from qorvexa.solver_fabric.adaptive_orchestrator import AdaptiveOutcome


def execution_record(
    outcome: AdaptiveOutcome, job_id: str, budget_seconds: float
) -> SolverExecutionRecord:
    """Record one execution. The result is attached only if the run delivered a verified state:
    a cancelled, late, rejected or failed run is recorded as an audit fact without a result."""
    state = outcome.execution_state
    best = outcome.best
    result = outcome.result if best is not None else None
    delivered = best is not None and result is not None and state in DELIVERABLE_STATES
    result_json = result.model_dump_json() if delivered and result is not None else None
    return SolverExecutionRecord(
        job_id=job_id,
        model_sha256=outcome.model_sha256,
        state=state,
        stop_reason=outcome.stop_reason[:128],
        termination_cause=outcome.termination_cause,
        engine=outcome.engine if delivered else None,
        elapsed_seconds=max(0.0, outcome.elapsed_seconds),
        budget_seconds=max(0.0, budget_seconds),
        attempts=tuple(
            AttemptRecord(
                engine=a.engine,
                verdict=a.verdict.name,
                state=state_of_result(a.outcome.result),
                objective=a.objective,
                runtime_seconds=max(0.0, a.runtime_seconds),
            )
            for a in outcome.attempts
        ),
        discarded=outcome.discarded,
        abandoned=outcome.abandoned,
        delivered=delivered,
        result_json=result_json,
        result_sha256=(
            hashlib.sha256(result_json.encode("utf-8")).hexdigest() if result_json else None
        ),
    )
