"""Explainable engine selection over the registry (no learned model).

`plan_selection` returns a `SelectionPlan`: an ordered list of candidate engines, each model-level
rejection with its reason, and a stable reason code plus readable detail for the decision.

Order of decisions
  1. Capability: the engine must be installed, declare the problem kind, and accept this exact model
     (`EngineSpec.supports`, e.g. CP-SAT's exact integer conversion). Incompatible engines are
     listed in ``rejected`` and can never be chosen or used as a fallback.
  2. Explicit preference: honoured (one candidate, no fallbacks) or rejected with a reason; never
     replaced silently.
  3. Automatic: with several capable engines, measured history decides only when every candidate
     has enough samples. Engines level with the leader (same verified success rate, p50 within
     `FASTER_MARGIN` x) keep the registry's default priority order; clearly slower or less reliable
     engines are placed behind them. If all are level, or history is missing or thin, the default
     priority applies and the reason says so.
  4. Execution mode shapes how many candidates are kept: SINGLE keeps one, SEQUENTIAL_FALLBACK keeps
     up to `MAX_SEQUENTIAL` in order, PARALLEL_PORTFOLIO keeps the top `portfolio_size`.
Engines are never all run by default: the default mode is SINGLE.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from qorvexa.problem_ir.canonical_lp import LoweredLP
from qorvexa.solver_fabric.engine_registry import EngineRegistry, Interface, ProblemKind
from qorvexa.solver_fabric.performance_history import PerformanceHistory

FASTER_MARGIN: Final = 1.2
MAX_SEQUENTIAL: Final = 3
MAX_PORTFOLIO: Final = 4


class ExecutionMode(StrEnum):
    SINGLE = "SINGLE"
    SEQUENTIAL_FALLBACK = "SEQUENTIAL_FALLBACK"
    PARALLEL_PORTFOLIO = "PARALLEL_PORTFOLIO"


@dataclass(frozen=True)
class SelectionPolicy:
    preference: str | None = None  # an engine name, or None for automatic selection
    mode: ExecutionMode = ExecutionMode.SINGLE
    portfolio_size: int = 2


@dataclass(frozen=True)
class SelectionPlan:
    kind: ProblemKind
    family: str
    candidates: tuple[str, ...]  # engines to run, in order
    reason: str  # stable code
    detail: str
    preference: str | None
    mode: ExecutionMode
    rejected: dict[str, str] = field(default_factory=dict)  # engine -> why it cannot be used

    @property
    def is_rejection(self) -> bool:
        return not self.candidates


def plan_selection(
    kind: ProblemKind,
    family: str,
    registry: EngineRegistry,
    policy: SelectionPolicy,
    history: PerformanceHistory | None = None,
    ir: LoweredLP | None = None,
) -> SelectionPlan:
    rejected: dict[str, str] = {}
    capable: list[str] = []
    for name in registry.names():
        spec = registry.spec(name)
        if kind not in spec.kinds:
            continue
        if not spec.available:
            rejected[name] = f"not installed ({spec.package})"
        elif ir is not None and spec.supports is not None and (why := spec.supports(ir)):
            rejected[name] = f"cannot represent the model: {why}"
        else:
            capable.append(name)

    def plan(cands: list[str], reason: str, detail: str) -> SelectionPlan:
        return SelectionPlan(
            kind, family, tuple(cands), reason, detail, policy.preference, policy.mode, rejected
        )

    pref = policy.preference
    if pref is not None:
        if pref not in registry.names():
            return plan([], "EXPLICIT_UNKNOWN_ENGINE", f"{pref!r} is not a registered engine")
        if pref in capable:
            return plan([pref], "EXPLICIT_PREFERENCE", f"{pref} was requested explicitly")
        spec = registry.spec(pref)
        if kind not in spec.kinds:
            return plan(
                [], "EXPLICIT_ENGINE_UNSUPPORTED_KIND", f"{pref} does not solve {kind.value}"
            )
        return plan([], "EXPLICIT_ENGINE_UNUSABLE", f"{pref}: {rejected.get(pref, 'unusable')}")

    if not capable:
        return plan(
            [], "NO_CAPABLE_ENGINE", f"no available engine can solve this {kind.value} model"
        )

    ordered = list(capable)  # registry order = default priority
    reason, detail = "ONLY_CAPABLE_ENGINE", f"{capable[0]} is the only capable engine"
    if len(capable) > 1:
        reason = "DEFAULT_PRIORITY"
        detail = f"{', '.join(capable)} are capable; default priority order"
        ranking = history.ranking(family, capable) if history is not None else None
        if ranking is None:
            detail += "; performance history is missing or has too few samples"
        else:
            lead_sr = ranking[0][1].success_rate
            lead_p50 = ranking[0][1].p50_ms or 0.0
            # engines level with the leader (same success rate, p50 within the margin) keep
            # their default priority order; clearly slower or less reliable ones go behind them
            group = [
                e
                for e, st in ranking
                if st.success_rate == lead_sr and (st.p50_ms or 0.0) <= lead_p50 * FASTER_MARGIN
            ]
            if len(group) == len(ranking):
                detail += "; history has no clear leader"
            else:
                ordered = sorted(group, key=lambda e: registry.spec(e).priority) + [
                    e for e, _ in ranking if e not in group
                ]
                reason = "HISTORY_RANKING"
                detail = "; ".join(
                    f"{e}: p50 {st.p50_ms:.1f} ms, success {st.success_rate:.0%} ({st.runs} runs)"
                    for e, st in ranking
                )

    if policy.mode is ExecutionMode.SINGLE:
        keep = ordered[:1]
    elif policy.mode is ExecutionMode.SEQUENTIAL_FALLBACK:
        keep = ordered[:MAX_SEQUENTIAL]
    else:
        keep = ordered[: max(1, min(policy.portfolio_size, MAX_PORTFOLIO))]
    return plan(keep, reason, detail)


def is_typed_kind(kind: ProblemKind, registry: EngineRegistry) -> bool:
    return any(
        registry.spec(n).interface is Interface.TYPED
        for n in registry.names()
        if kind in registry.spec(n).kinds
    )
