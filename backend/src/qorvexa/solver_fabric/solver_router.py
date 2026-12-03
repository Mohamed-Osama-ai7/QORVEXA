"""Capability- and evidence-based routing between HiGHS and CP-SAT.

`select_engine` is a pure function of the lowered model, the routing policy, the engines that are
actually available and a table of benchmark evidence. `RoutingAdapter` wraps the engines behind the
ordinary `SolverAdapter` contract, so the orchestrator, its verification and the worker contract are
unchanged: it picks an engine per request, records why, and returns that engine's RAW response with
routing diagnostics. Every decision carries a stable reason code and a human-readable detail.

Decision order (AUTO preference)
--------------------------------
1. Mathematical compatibility, always first:
     continuous LP                                  -> HiGHS  (CP-SAT is not an LP solver)
     any continuous column next to integer columns  -> HiGHS  (CP-SAT needs integer columns only)
     integer model CP-SAT cannot represent exactly  -> HiGHS  (`CPSAT_UNSUPPORTED_FALLBACK` + code)
     no capable engine available                    -> explicit rejection
2. Both engines can solve it: the model's feature family decides, using measured evidence only.
     BINARY_ASSIGNMENT, BINARY_GENERAL, INTEGER_GENERAL, INTEGER_BIG_M
   A family prefers an engine only if ``routing_evidence.json`` holds at least
   `MIN_EVIDENCE_SAMPLES` instances for it, the engine was faster (by `FASTER_MARGIN`) on at least
   `MIN_WIN_RATE` of them, and the median speedup is at least `MIN_MEDIAN_SPEEDUP`. Otherwise the
   documented default is HiGHS (`NO_CONCLUSIVE_EVIDENCE`): scheduling or assignment structure on its
   own never selects CP-SAT. The evidence file is produced by ``benchmarks/solver_cpsat``.

An explicit preference (HIGHS or CPSAT) is honoured or rejected, never silently replaced. After an
execution failure the router falls back to HiGHS only when ``fallback_on_failure`` is set, the
preference is AUTO and HiGHS can solve the model; the reason is recorded and at most one fallback
attempt is made. A time limit or UNKNOWN result is not a failure and is never re-solved elsewhere.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Final

from qorvexa.contracts.solver_runtime import SolverTermination
from qorvexa.problem_ir.canonical_lp import LoweredLP
from qorvexa.solver_fabric.cpsat_conversion import (
    CpSatModel,
    CpSatUnsupported,
    convert_to_cpsat,
)
from qorvexa.solver_fabric.worker_contract import (
    MAX_RAW_TEXT,
    ProblemClass,
    SolverAdapter,
    WorkerFailure,
    WorkerFailureCode,
    WorkerRequest,
    WorkerResponse,
    WorkerStatus,
    adapter_capabilities,
)

HIGHS: Final = "HiGHS"
CPSAT: Final = "CP-SAT"

# Evidence thresholds (a family prefers an engine only when all three hold)
MIN_EVIDENCE_SAMPLES: Final = 5
MIN_WIN_RATE: Final = 0.8
MIN_MEDIAN_SPEEDUP: Final = 1.5
FASTER_MARGIN: Final = 1.2  # an engine is "faster" on an instance if its time is 1.2x better
BIG_M_MIN_MAGNITUDE: Final = 10.0
BIG_M_MIN_RATIO: Final = 10.0
EVIDENCE_FILE: Final = Path(__file__).with_name("routing_evidence.json")

# Fallback is allowed after these execution failures only (never after a time limit or UNKNOWN).
_FALLBACK_CODES: Final = frozenset(
    {
        WorkerFailureCode.UNAVAILABLE,
        WorkerFailureCode.SOLVER_ERROR,
        WorkerFailureCode.CRASHED,
        WorkerFailureCode.MEMORY_LIMIT,
        WorkerFailureCode.OTHER,
    }
)


class SolverPreference(StrEnum):
    AUTO = "AUTO"
    HIGHS = "HIGHS"
    CPSAT = "CPSAT"


@dataclass(frozen=True)
class RoutingPolicy:
    preference: SolverPreference = SolverPreference.AUTO
    fallback_on_failure: bool = False


class ModelStructure(StrEnum):
    CONTINUOUS_LP = "CONTINUOUS_LP"
    MIXED_CONTINUOUS_INTEGER = "MIXED_CONTINUOUS_INTEGER"
    BINARY_ASSIGNMENT = "BINARY_ASSIGNMENT"  # all binary, mostly 0/1 cardinality rows
    BINARY_GENERAL = "BINARY_GENERAL"  # all binary, other rows (packing, knapsack, ...)
    INTEGER_BIG_M = "INTEGER_BIG_M"  # integer columns linked to binaries with big-M coefficients
    INTEGER_GENERAL = "INTEGER_GENERAL"  # other pure integer


@dataclass(frozen=True)
class ModelProfile:
    num_variables: int
    num_rows: int
    num_continuous: int
    num_integer: int
    num_binary: int
    structure: ModelStructure
    has_difference_rows: bool  # scheduling-like precedence rows (a feature, never decisive alone)
    has_big_m: bool


def _row(ir: LoweredLP, i: int) -> list[tuple[int, float]]:
    start, stop = ir.row_start[i], ir.row_start[i + 1]
    return [(ir.col_index[k], ir.values[k]) for k in range(start, stop)]


def _is_cardinality_row(ir: LoweredLP, i: int) -> bool:
    entries = _row(ir, i)
    if not entries or any(v != 1.0 for _, v in entries):
        return False
    return all(
        b in (float("inf"), float("-inf")) or float(b).is_integer()
        for b in (ir.row_lower[i], ir.row_upper[i])
    )


def _is_difference_row(ir: LoweredLP, i: int) -> bool:
    entries = _row(ir, i)
    return len(entries) == 2 and entries[0][1] == -entries[1][1] and entries[0][1] != 0


def _is_big_m_row(ir: LoweredLP, i: int) -> bool:
    """A binary column whose coefficient dwarfs the row's other coefficients, in a row that also
    holds a general integer column (the usual linearisation of a disjunction)."""
    entries = _row(ir, i)
    types = ir.var_types
    if not any(types[j] == "I" for j, _ in entries):
        return False
    mags = [abs(v) for _, v in entries if v != 0]
    if not mags:
        return False
    smallest = min(mags)
    return any(
        types[j] == "B" and abs(v) >= BIG_M_MIN_MAGNITUDE and abs(v) >= BIG_M_MIN_RATIO * smallest
        for j, v in entries
    )


def profile_model(ir: LoweredLP) -> ModelProfile:
    types = ir.var_types or ("C",) * ir.num_variables
    n_c = sum(t == "C" for t in types)
    n_b = sum(t == "B" for t in types)
    n_i = sum(t == "I" for t in types)
    rows = range(ir.num_rows)
    diff = ir.var_types != () and any(_is_difference_row(ir, i) for i in rows)
    big_m = ir.var_types != () and n_c == 0 and any(_is_big_m_row(ir, i) for i in rows)
    if not ir.var_types:
        structure = ModelStructure.CONTINUOUS_LP
    elif n_c:
        structure = ModelStructure.MIXED_CONTINUOUS_INTEGER
    elif big_m:
        structure = ModelStructure.INTEGER_BIG_M
    elif n_i == 0:
        cardinality = sum(_is_cardinality_row(ir, i) for i in rows)
        assignment = ir.num_rows > 0 and cardinality * 2 >= ir.num_rows
        structure = (
            ModelStructure.BINARY_ASSIGNMENT if assignment else ModelStructure.BINARY_GENERAL
        )
    else:
        structure = ModelStructure.INTEGER_GENERAL
    return ModelProfile(ir.num_variables, ir.num_rows, n_c, n_i, n_b, structure, diff, big_m)


# --------------------------------------------------------------------------------- evidence
@dataclass(frozen=True)
class FamilyEvidence:
    family: str
    samples: int
    cpsat_faster: int
    highs_faster: int
    median_speedup_cpsat: float  # median of highs_time / cpsat_time (>1: CP-SAT faster)


def load_evidence(path: Path | None = None) -> dict[str, FamilyEvidence]:
    """Benchmark evidence per model family; empty (so routing defaults to HiGHS) if absent."""
    try:
        doc = json.loads((path or EVIDENCE_FILE).read_text(encoding="utf-8"))
        return {
            fam: FamilyEvidence(
                fam,
                int(v["samples"]),
                int(v["cpsat_faster"]),
                int(v["highs_faster"]),
                float(v["median_speedup_cpsat"]),
            )
            for fam, v in doc["families"].items()
        }
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def evidence_verdict(ev: FamilyEvidence | None) -> tuple[str | None, str]:
    """(engine the evidence supports or None, explanation)."""
    if ev is None:
        return None, "no benchmark evidence for this family"
    if ev.samples < MIN_EVIDENCE_SAMPLES:
        return None, f"only {ev.samples} benchmark instance(s); {MIN_EVIDENCE_SAMPLES} required"
    facts = (
        f"{ev.samples} instances: CP-SAT faster on {ev.cpsat_faster}, HiGHS on {ev.highs_faster}, "
        f"median CP-SAT speedup {ev.median_speedup_cpsat:.2f}x"
    )
    if (
        ev.cpsat_faster >= MIN_WIN_RATE * ev.samples
        and ev.median_speedup_cpsat >= MIN_MEDIAN_SPEEDUP
    ):
        return CPSAT, facts
    if (
        ev.highs_faster >= MIN_WIN_RATE * ev.samples
        and ev.median_speedup_cpsat <= 1.0 / MIN_MEDIAN_SPEEDUP
    ):
        return HIGHS, facts
    return None, f"no consistent winner ({facts})"


DEFAULT_EVIDENCE: Final = load_evidence()


@dataclass(frozen=True)
class SelectionDecision:
    engine: str | None  # None = rejected
    reason: str  # stable code
    detail: str
    preference: SolverPreference
    structure: ModelStructure
    considered: dict[str, str] = field(default_factory=dict)  # engine -> why (not) usable

    @property
    def rejected(self) -> bool:
        return self.engine is None


def select_engine(
    ir: LoweredLP,
    policy: RoutingPolicy,
    available: Mapping[str, frozenset[ProblemClass]],
    evidence: Mapping[str, FamilyEvidence] | None = None,
) -> SelectionDecision:
    """Choose an engine for ``ir`` among ``available`` (engine name -> declared problem classes)."""
    prof = profile_model(ir)
    pref = policy.preference
    table = DEFAULT_EVIDENCE if evidence is None else evidence
    considered: dict[str, str] = {}

    def done(engine: str | None, reason: str, detail: str) -> SelectionDecision:
        return SelectionDecision(engine, reason, detail, pref, prof.structure, considered)

    needed = ProblemClass.MILP if ir.var_types else ProblemClass.LP
    cpsat_model: CpSatModel | CpSatUnsupported | None = None
    if ProblemClass.MILP in available.get(CPSAT, frozenset()):
        cpsat_model = convert_to_cpsat(ir)
        considered[CPSAT] = (
            "usable" if isinstance(cpsat_model, CpSatModel) else f"unsupported: {cpsat_model.code}"
        )
    else:
        considered[CPSAT] = "not available"
    highs_ok = needed in available.get(HIGHS, frozenset())
    considered[HIGHS] = "usable" if highs_ok else "not available"
    cpsat_ok = isinstance(cpsat_model, CpSatModel)

    if pref is SolverPreference.HIGHS:
        if highs_ok:
            return done(HIGHS, "EXPLICIT_PREFERENCE", "HiGHS was requested explicitly")
        return done(None, "EXPLICIT_ENGINE_UNAVAILABLE", "HiGHS was requested but is not available")
    if pref is SolverPreference.CPSAT:
        if cpsat_ok:
            return done(CPSAT, "EXPLICIT_PREFERENCE", "CP-SAT was requested explicitly")
        why = (
            str(cpsat_model)
            if isinstance(cpsat_model, CpSatUnsupported)
            else "CP-SAT is not available"
        )
        return done(None, "EXPLICIT_ENGINE_UNSUPPORTED", f"CP-SAT was requested but {why}")

    # AUTO -- 1. compatibility
    if prof.structure is ModelStructure.CONTINUOUS_LP:
        if highs_ok:
            return done(HIGHS, "CONTINUOUS_LP", "continuous LP: only HiGHS solves LPs")
        return done(None, "NO_CAPABLE_ENGINE", "continuous LP and HiGHS is not available")
    if prof.structure is ModelStructure.MIXED_CONTINUOUS_INTEGER:
        if highs_ok:
            return done(
                HIGHS,
                "MIXED_CONTINUOUS_INTEGER",
                f"{prof.num_continuous} continuous column(s) next to integer columns",
            )
        return done(None, "NO_CAPABLE_ENGINE", "mixed model and HiGHS is not available")
    if not cpsat_ok:
        if highs_ok:
            code = cpsat_model.code if isinstance(cpsat_model, CpSatUnsupported) else "UNAVAILABLE"
            return done(HIGHS, "CPSAT_UNSUPPORTED_FALLBACK", f"CP-SAT cannot represent it: {code}")
        return done(None, "NO_CAPABLE_ENGINE", "no engine can solve this integer model")
    if not highs_ok:
        return done(CPSAT, "ONLY_CAPABLE_ENGINE", "HiGHS is not available")

    # AUTO -- 2. both engines can solve it: measured evidence for the model family, else default
    family = prof.structure.value
    features = []
    if prof.has_difference_rows:
        features.append("scheduling-like difference rows")
    if prof.has_big_m:
        features.append("big-M linking")
    note = f" [{', '.join(features)}]" if features else ""
    engine, why = evidence_verdict(table.get(family))
    if engine is not None:
        return done(engine, "BENCHMARK_EVIDENCE", f"{family}{note}: {why}")
    return done(HIGHS, "NO_CONCLUSIVE_EVIDENCE", f"{family}{note}: {why}; default HiGHS")


def _annotate(response: WorkerResponse, extra: dict[str, str]) -> WorkerResponse:
    merged = {**response.diagnostics, **extra}
    return response.model_copy(update={"diagnostics": merged})


class RoutingAdapter(SolverAdapter):
    """Routes each request to HiGHS or CP-SAT and records the decision in the diagnostics."""

    def __init__(
        self,
        highs: SolverAdapter | None = None,
        cpsat: SolverAdapter | None = None,
        policy: RoutingPolicy | None = None,
        evidence: Mapping[str, FamilyEvidence] | None = None,
    ) -> None:
        self._engines: dict[str, SolverAdapter] = {}
        if highs is not None:
            self._engines[HIGHS] = highs
        if cpsat is not None:
            self._engines[CPSAT] = cpsat
        self._policy = policy or RoutingPolicy()
        self._evidence = evidence
        self.last_decision: SelectionDecision | None = None

    @property
    def engines(self) -> Mapping[str, SolverAdapter]:
        """The execution boundaries this router can dispatch to (read-only copy)."""
        return dict(self._engines)

    @property
    def name(self) -> str:
        return "Router"

    @property
    def capabilities(self) -> frozenset[ProblemClass]:
        caps: set[ProblemClass] = set()
        for engine in self._engines.values():
            caps |= adapter_capabilities(engine)
        return frozenset(caps) or frozenset({ProblemClass.LP})

    def _capabilities_by_engine(self) -> dict[str, frozenset[ProblemClass]]:
        return {name: adapter_capabilities(a) for name, a in self._engines.items()}

    def _decision_diag(self, d: SelectionDecision) -> dict[str, str]:
        return {
            "router_engine": d.engine or "NONE",
            "router_reason": d.reason,
            "router_detail": d.detail[:500],
            "router_preference": d.preference.value,
            "router_structure": d.structure.value,
            "router_considered": json.dumps(d.considered, sort_keys=True)[:500],
        }

    def solve(self, request: WorkerRequest) -> WorkerResponse:
        ir = request.problem.to_lowered()
        decision = select_engine(ir, self._policy, self._capabilities_by_engine(), self._evidence)
        self.last_decision = decision
        diag = self._decision_diag(decision)
        if decision.engine is None:
            return WorkerResponse(
                contract_version=request.contract_version,
                request_id=request.request_id,
                model_sha256=request.model_sha256,
                ir_sha256=request.ir_sha256,
                status=WorkerStatus.FAILED,
                termination=SolverTermination.NOT_RUN,
                raw_solver_status="ROUTING_REJECTED",
                solver_name="Router",
                failure=WorkerFailure(
                    code=WorkerFailureCode.INVALID_REQUEST,
                    message=f"{decision.reason}: {decision.detail}"[:MAX_RAW_TEXT],
                ),
                diagnostics=diag,
            )
        response = self._engines[decision.engine].solve(request)
        response = _annotate(response, diag)
        if (
            decision.engine == CPSAT
            and response.status is WorkerStatus.FAILED
            and response.failure is not None
            and response.failure.code in _FALLBACK_CODES
            and self._policy.fallback_on_failure
            and self._policy.preference is SolverPreference.AUTO
            and HIGHS in self._engines
        ):
            fallback = self._engines[HIGHS].solve(request)
            return _annotate(
                fallback,
                {
                    **diag,
                    "router_engine": HIGHS,
                    "router_fallback_from": CPSAT,
                    "router_fallback_reason": (
                        f"{response.failure.code.value}: {response.failure.message}"
                    )[:500],
                },
            )
        return response
