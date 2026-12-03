"""Execution contract: cancellation token and normalized execution state (no solver imports).

Design rules (see ``SOLVER_EXECUTION_GOVERNANCE_REPORT.md``):

* A ``CancelToken`` is the single arbiter between "cancelled" and "delivered". It is *sealed* at the
  moment a result is handed to the caller; after that ``cancel()`` returns False (too late), before
  that every attempt completing afterwards is discarded. There is no third outcome.
* ``ExecutionState`` is a *derived* label. It never upgrades a result: OPTIMAL only for an
  independently verified optimum (LP ``SOLVED``). A MILP optimum that only the solver reports is
  FEASIBLE with the optimality caveat kept in the result metadata.
"""

from __future__ import annotations

import hashlib
import threading
import time
from enum import StrEnum
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from qorvexa.contracts.solver_runtime import MathOutcome, SolverRuntimeResult, SolverTermination


class ExecutionState(StrEnum):
    OPTIMAL = "OPTIMAL"  # independently verified optimum
    FEASIBLE = "FEASIBLE"  # independently verified incumbent, optimality not proven
    INFEASIBLE = "INFEASIBLE"
    UNBOUNDED = "UNBOUNDED"
    TIME_LIMIT = "TIME_LIMIT"  # budget ended with no verified incumbent
    CANCELLED = "CANCELLED"  # a caller cancelled; nothing from the run is delivered
    RESOURCE_LIMIT = "RESOURCE_LIMIT"  # memory limit or admission (capacity) rejection
    UNKNOWN = "UNKNOWN"
    ERROR = "ERROR"


class CancelToken:
    """Thread-safe cancellation flag with an optional monotonic deadline and a delivery seal."""

    def __init__(self, deadline_monotonic: float | None = None) -> None:
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._sealed = False
        self._reason = ""
        self.deadline_monotonic = deadline_monotonic

    def cancel(self, reason: str = "cancelled") -> bool:
        """Request cancellation. True if this call cancelled the run; False if it was already
        cancelled or the result was already delivered (sealed). Idempotent and race-safe."""
        with self._lock:
            if self._sealed or self._event.is_set():
                return False
            self._reason = reason[:200]
            self._event.set()
            return True

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        return self._reason

    def seal(self) -> bool:
        """Mark the result as delivered. False (and the run must report CANCELLED) if cancelled."""
        with self._lock:
            if self._event.is_set():
                return False
            self._sealed = True
            return True

    def wait(self, timeout: float) -> bool:
        """Block up to ``timeout`` seconds; True if cancelled."""
        return self._event.wait(max(0.0, timeout))

    def remaining(self, now: float | None = None) -> float | None:
        if self.deadline_monotonic is None:
            return None
        return self.deadline_monotonic - (time.monotonic() if now is None else now)

    def expired(self, now: float | None = None) -> bool:
        rem = self.remaining(now)
        return rem is not None and rem <= 0.0


def state_of_result(result: SolverRuntimeResult | None) -> ExecutionState:
    """Normalize one verified runtime result. Pessimistic: only verified facts raise the state."""
    if result is None:
        return ExecutionState.ERROR
    meta = result.metadata
    milp = meta.get("milp_status")
    if result.outcome is MathOutcome.SOLVED:
        return ExecutionState.OPTIMAL
    if result.outcome is MathOutcome.INFEASIBLE:
        return ExecutionState.INFEASIBLE
    if result.outcome is MathOutcome.UNBOUNDED:
        return ExecutionState.UNBOUNDED
    verified = (
        meta.get("incumbent_verification") in ("VERIFIED_EXACT", "VERIFIED_NUMERICAL")
        and result.primal_solution is not None
    )
    if verified:
        return ExecutionState.FEASIBLE
    term = result.solver_termination
    if milp == "CANCELLED":
        return ExecutionState.CANCELLED
    if term is SolverTermination.MEMORY_LIMIT:
        return ExecutionState.RESOURCE_LIMIT
    if term in (SolverTermination.TIME_LIMIT, SolverTermination.SUPERVISOR_KILLED):
        return ExecutionState.TIME_LIMIT
    if term is SolverTermination.INTERRUPTED:
        return ExecutionState.CANCELLED
    if result.outcome is MathOutcome.FAILED or term in (
        SolverTermination.CRASHED,
        SolverTermination.NUMERICAL_ERROR,
    ):
        return ExecutionState.ERROR
    return ExecutionState.UNKNOWN


# ------------------------------------------------------------------ durable execution record
EXECUTION_RECORD_SCHEMA: Final = 1
# States whose verified result may be delivered and persisted. Everything else (time limit,
# cancelled, resource limit, unknown, error) is recorded as an audit fact with NO result attached.
DELIVERABLE_STATES: Final = frozenset(
    {
        ExecutionState.OPTIMAL,
        ExecutionState.FEASIBLE,
        ExecutionState.INFEASIBLE,
        ExecutionState.UNBOUNDED,
    }
)
_HEX64 = r"^[0-9a-f]{64}$"


class AttemptRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    engine: str = Field(min_length=1, max_length=64)
    verdict: str = Field(max_length=32)
    state: ExecutionState
    objective: float | None = None
    runtime_seconds: float = Field(ge=0.0)


class SolverExecutionRecord(BaseModel):
    """Immutable account of one solver execution, whatever its outcome.

    Invariants (enforced at construction, so they hold for anything that is persisted or loaded):
    a result is attached only when it was delivered, only for a verified deliverable state, and
    only together with its own SHA-256. A cancelled, late, rejected or failed run therefore cannot
    carry a result, even if a solver produced one.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")
    schema_version: Literal[1] = 1
    job_id: str = Field(min_length=1, max_length=128)
    model_sha256: str | None = Field(default=None, pattern=_HEX64)
    state: ExecutionState
    stop_reason: str = Field(max_length=128)
    termination_cause: str = Field(default="", max_length=64)
    engine: str | None = Field(default=None, max_length=64)
    elapsed_seconds: float = Field(ge=0.0)
    budget_seconds: float = Field(ge=0.0)
    attempts: tuple[AttemptRecord, ...] = ()
    discarded: tuple[str, ...] = ()
    abandoned: tuple[str, ...] = ()
    delivered: bool = False
    result_json: str | None = None  # SolverRuntimeResult as received from the verifier
    result_sha256: str | None = Field(default=None, pattern=_HEX64)

    @model_validator(mode="after")
    def _invariants(self) -> SolverExecutionRecord:
        if self.delivered and self.state not in DELIVERABLE_STATES:
            raise ValueError(f"state {self.state.value} cannot be delivered")
        if self.result_json is None:
            if self.delivered:
                raise ValueError("a delivered verified state must carry its result")
            if self.result_sha256 is not None:
                raise ValueError("result_sha256 without a result")
            return self
        if not self.delivered:
            raise ValueError("a result may only be attached to a delivered execution")
        if self.model_sha256 is None:
            raise ValueError("a delivered result must be bound to a model hash")
        if self.result_sha256 != hashlib.sha256(self.result_json.encode("utf-8")).hexdigest():
            raise ValueError("result_sha256 does not match result_json")
        SolverRuntimeResult.model_validate_json(self.result_json)  # must be a real, valid result
        return self

    def canonical_json(self) -> str:
        return self.model_dump_json()

    def record_sha256(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()

    def result(self) -> SolverRuntimeResult | None:
        return (
            None
            if self.result_json is None
            else SolverRuntimeResult.model_validate_json(self.result_json)
        )
