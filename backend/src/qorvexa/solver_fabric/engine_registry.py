# ruff: noqa: E501
"""Solver engine registry: what each engine really supports, needs and returns.

An `EngineSpec` is a factual declaration, not a promise: problem kinds, restrictions, the Python
distribution it depends on, its licence, and the semantics of its results. Availability and version
come from the installed distribution at call time, so a missing package makes the engine
``available == False`` instead of failing later.

Generic engines (`Interface.GENERIC_IR`) plug into the shared worker contract and the orchestrator's
independent verification. Typed engines (`Interface.TYPED`) own a typed problem class and verifier
(`typed_problems.py`, `typed_engines.py`).

Extension points: ``EngineRegistry.register`` accepts any further `EngineSpec` (for example a
licensed solver) whose factory the owner supplies. `KNOWN_EXTENSIONS` lists Gurobi and IPOPT as
NOT IMPLEMENTED: they are documented but never registered, never selectable and never counted as
engines.
"""

from __future__ import annotations

import importlib.metadata
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from qorvexa.problem_ir.canonical_lp import LoweredLP


class ProblemKind(StrEnum):
    LP = "LP"
    MILP = "MILP"  # includes pure integer / binary models
    QP = "QP"
    ROUTING = "ROUTING"
    MIN_COST_FLOW = "MIN_COST_FLOW"


class Interface(StrEnum):
    GENERIC_IR = "GENERIC_IR"
    TYPED = "TYPED"


@dataclass(frozen=True)
class EngineSpec:
    name: str
    interface: Interface
    kinds: frozenset[ProblemKind]
    package: str  # installed distribution that provides the engine
    license: str
    restrictions: tuple[str, ...]
    result_semantics: str
    priority: int  # default order among equally suitable engines (lower first)
    factory: Callable[[], Any]
    cancellable: bool = False
    supports: Callable[[LoweredLP], str | None] | None = None  # None -> ok, else the reason

    def version(self) -> str | None:
        try:
            return importlib.metadata.version(self.package)
        except importlib.metadata.PackageNotFoundError:
            return None

    @property
    def available(self) -> bool:
        return self.version() is not None


@dataclass(frozen=True)
class ExtensionNote:
    name: str
    status: str
    requires: str


KNOWN_EXTENSIONS: Final[dict[str, ExtensionNote]] = {
    "Gurobi": ExtensionNote(
        "Gurobi",
        "NOT_IMPLEMENTED",
        "a Gurobi licence and an adapter supplied by the licence holder",
    ),
    "IPOPT": ExtensionNote(
        "IPOPT",
        "NOT_IMPLEMENTED",
        "an NLP problem interface (the generic IR is linear) and an adapter",
    ),
}


class EngineRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, EngineSpec] = {}
        self._instances: dict[str, Any] = {}

    def register(self, spec: EngineSpec) -> None:
        if spec.name in self._specs:
            raise ValueError(f"engine {spec.name!r} is already registered")
        if spec.name in KNOWN_EXTENSIONS and not callable(spec.factory):
            raise ValueError("an extension engine needs a real factory")
        self._specs[spec.name] = spec

    def spec(self, name: str) -> EngineSpec:
        return self._specs[name]

    def names(self) -> list[str]:
        return sorted(self._specs, key=lambda n: (self._specs[n].priority, n))

    def available(self, kind: ProblemKind | None = None) -> list[EngineSpec]:
        return [
            self._specs[n]
            for n in self.names()
            if self._specs[n].available and (kind is None or kind in self._specs[n].kinds)
        ]

    def instance(self, name: str) -> Any:
        """The engine object (cached): a `SolverAdapter` for generic engines."""
        if name not in self._instances:
            self._instances[name] = self._specs[name].factory()
        return self._instances[name]

    def describe(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = [
            {
                "name": s.name,
                "interface": s.interface.value,
                "kinds": sorted(k.value for k in s.kinds),
                "available": s.available,
                "version": s.version(),
                "package": s.package,
                "license": s.license,
                "restrictions": list(s.restrictions),
                "result_semantics": s.result_semantics,
                "cancellable": s.cancellable,
            }
            for s in (self._specs[n] for n in self.names())
        ]
        rows += [
            {"name": e.name, "status": e.status, "requires": e.requires, "selectable": False}
            for e in KNOWN_EXTENSIONS.values()
            if e.name not in self._specs
        ]
        return rows

    @classmethod
    def default(cls, isolate_highs: bool = False) -> EngineRegistry:
        """``isolate_highs`` runs HiGHS in a killable worker process (hard cancel, wall-clock kill,
        Windows Job Object memory bound); the default stays in-process (time limit only)."""
        from qorvexa.solver_fabric.cpsat_adapter import CpSatAdapter
        from qorvexa.solver_fabric.cpsat_conversion import CpSatUnsupported, convert_to_cpsat
        from qorvexa.solver_fabric.highs_adapter import HighsAdapter
        from qorvexa.solver_fabric.scip_adapter import ScipAdapter

        def cpsat_supports(ir: LoweredLP) -> str | None:
            out = convert_to_cpsat(ir)
            return str(out) if isinstance(out, CpSatUnsupported) else None

        reg = cls()
        reg.register(
            EngineSpec(
                "HiGHS", Interface.GENERIC_IR, frozenset({ProblemKind.LP, ProblemKind.MILP}),
                "highspy", "MIT",
                ("linear models only (convex QP is not wired into the linear IR)",),
                "LP: exact verification can certify optimality (SOLVED); MILP: optimality is "
                "solver-reported (SOLVER_REPORTED_WITHIN_GAP), incumbent verified exactly",
                10, lambda: HighsAdapter(in_process=not isolate_highs),
                cancellable=isolate_highs,
            )
        )  # fmt: skip
        reg.register(
            EngineSpec(
                "SCIP", Interface.GENERIC_IR, frozenset({ProblemKind.MILP}),
                "pyscipopt", "MIT (PySCIPOpt wrapper); SCIP itself Apache-2.0 from version 9",
                ("linear MILP only: MINLP features are not used", "no LP duals/rays: LP not routed here",
                 "single-threaded in this wrapper", "not interruptible mid-solve (time limit only)"),
                "optimality is solver-reported, incumbent verified exactly; never SOLVED",
                20, ScipAdapter,
            )
        )  # fmt: skip
        reg.register(
            EngineSpec(
                "CP-SAT", Interface.GENERIC_IR, frozenset({ProblemKind.MILP}),
                "ortools", "Apache-2.0",
                ("pure integer/binary models with finite domains", "coefficients must be short exact "
                 "decimals and int64-safe", "no continuous columns"),
                "optimality is solver-reported within the gap limits, incumbent verified exactly; "
                "never SOLVED",
                30, CpSatAdapter, cancellable=True, supports=cpsat_supports,
            )
        )  # fmt: skip
        reg.register(
            EngineSpec(
                "OSQP", Interface.TYPED, frozenset({ProblemKind.QP}), "osqp", "Apache-2.0",
                ("convex QP only (non-convex is rejected)", "first-order method: moderate accuracy"),
                "feasibility and a numerical KKT check are verified independently; no exact certificate",
                10, lambda: None,
            )
        )  # fmt: skip
        reg.register(
            EngineSpec(
                "OR-Tools Routing", Interface.TYPED, frozenset({ProblemKind.ROUTING}), "ortools",
                "Apache-2.0",
                ("integer distance matrix", "TSP/CVRP; no time windows or pickup-delivery in this interface"),
                "heuristic: routes are verified feasible and the distance recomputed; optimality is never claimed",
                10, lambda: None,
            )
        )  # fmt: skip
        reg.register(
            EngineSpec(
                "OR-Tools MinCostFlow", Interface.TYPED, frozenset({ProblemKind.MIN_COST_FLOW}),
                "ortools", "Apache-2.0",
                ("integer capacities, costs and supplies",),
                "exact: feasibility and an optimality certificate (no negative residual cycle) are verified in integers",
                10, lambda: None,
            )
        )  # fmt: skip
        return reg
