"""The port through which application and domain code ask for a problem to be solved.

Domain packages depend on these two protocols instead of the concrete Solver Fabric.
``qorvexa.solver_fabric.LPOrchestrator`` satisfies ``SolverPort`` structurally; the composition root
(``qorvexa.api``) chooses and constructs it.

**The port carries a trust obligation, not just a signature.** An implementation is responsible for
running the whole verified pipeline: strict ingress of the given JSON, exact canonicalisation, a
checked lowering, the solve, and *independent verification* of what the solver returned. The result
it returns must carry only claims that were actually established, bound to ``model_sha256``.

Downstream code (``industrial.decision_intelligence.trust``) re-checks the bindings: it recompiles
the problem, recomputes the canonical model hash itself (with ``qorvexa.problem_ir``, never through
this port) and rejects results whose hashes or evidence do not match. It does **not** repeat the
solver verification. So an implementation that fabricates verification claims is not caught there:
only wire implementations that really verify, and only at the composition root.
"""

from __future__ import annotations

from typing import Protocol

from qorvexa.contracts.solver_execution import CancelToken, ExecutionState
from qorvexa.contracts.solver_runtime import SolverRuntimeResult


class SolverPortOutcome(Protocol):
    """What a caller may read from one solve attempt."""

    @property
    def result(self) -> SolverRuntimeResult | None:
        """The verified runtime result, or ``None`` if no result was produced."""
        ...

    @property
    def model_sha256(self) -> str | None:
        """Hash of the canonical model that was solved (``None`` if the input never compiled)."""
        ...


class SolverPort(Protocol):
    """Solve a compiled problem specification through a verifying pipeline."""

    def solve_json(self, raw: bytes | str, job_id: str | None = None) -> SolverPortOutcome:
        """Solve the raw ``GeneralizedProblemSpec`` JSON.

        Rejections and solver failures are reported in the outcome's result, not raised.
        """
        ...


class PlanningSolverOutcome(SolverPortOutcome, Protocol):
    """A verified solve plus the engine-selection facts a planning domain reports.

    ``is_feasible`` is true only when the fabric verified an incumbent (a verified feasible or
    decisive result); it says nothing about optimality, which stays in ``result``.
    """

    @property
    def engine(self) -> str | None:
        """Name of the engine whose verified result is reported, if any."""
        ...

    @property
    def objective(self) -> float | None:
        """Objective of the reported attempt, as verified by the fabric."""
        ...

    @property
    def is_feasible(self) -> bool: ...

    @property
    def selection_reason(self) -> str | None: ...

    @property
    def candidate_engines(self) -> tuple[str, ...]: ...

    @property
    def rejected_engines(self) -> tuple[tuple[str, str], ...]: ...

    @property
    def stop_reason(self) -> str: ...

    @property
    def execution_state(self) -> ExecutionState:
        """Normalized state; OPTIMAL only for an independently verified optimum."""
        ...


class PlanningSolverPort(Protocol):
    """``SolverPort`` whose outcome also reports engine selection (adaptive orchestration)."""

    def solve_json(
        self,
        raw: bytes | str,
        job_id: str | None = None,
        *,
        cancel: CancelToken | None = None,
    ) -> PlanningSolverOutcome:
        """Solve the raw ``GeneralizedProblemSpec`` JSON through the verifying pipeline.

        ``cancel`` lets the caller abort: a cancelled run delivers no result (state CANCELLED), and
        ``cancel.cancel()`` returns False once a result has already been delivered."""
        ...
