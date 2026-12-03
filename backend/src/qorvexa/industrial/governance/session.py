"""Governed decision session: the single orchestration entry point the API layer should call.

Journey: text/claims -> proposals -> human confirmation -> READY formulation -> real solve
(existing LPOrchestrator) -> scenarios -> Decision Intelligence brief -> human approval -> audit.
Every operation checks the Principal's role; all state is persisted and re-verified on load.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Literal

from qorvexa.contracts.solver_port import SolverPort
from qorvexa.industrial.decision_intelligence import DecisionConfig, decide, solve_run
from qorvexa.industrial.decision_intelligence.explanation import DecisionBrief
from qorvexa.industrial.decision_intelligence.models import ScenarioRun
from qorvexa.industrial.formulation import (
    FormulationResult,
    FormulationState,
    Ledger,
    analyze,
    apply_defaults,
    confirm_keys,
    convert_units,
    formulate,
)
from qorvexa.industrial.governance.admission import admit_ledger_formulation
from qorvexa.industrial.governance.approval_evidence import BriefEvidence, StoredRun
from qorvexa.industrial.governance.assurance import (
    PRODUCTION_APPROVAL,
    VERIFICATION_AUTHORITY,
    ExecutionRecord,
    OutcomeRecord,
    WorkflowStage,
    WorkflowTrace,
    execution_records,
)
from qorvexa.industrial.governance.authz import Principal, Role
from qorvexa.industrial.governance.decisions import (
    DecisionError,
    DecisionHistory,
    DecisionRecord,
    Verdict,
)
from qorvexa.industrial.governance.extraction import Extractor, IngestReport, ingest_text
from qorvexa.industrial.governance.store import GovernanceUnit, SqliteStore, StoreError
from qorvexa.industrial.production_planning import ScenarioSpec, compile_scenario
from qorvexa.industrial.production_planning.acceptance import BusinessTolerancePolicy
from qorvexa.industrial.production_planning.admission import (
    AdmissionPolicy,
    AdmissionRecord,
    admit_for_solve,
)
from qorvexa.industrial.production_planning.compiler import CompiledFormulation
from qorvexa.industrial.production_planning.model import PlanningProblem
from qorvexa.industrial.units.evidence import UnitEvidence
from qorvexa.persistence.outbox import OutboxEvent
from qorvexa.verification.recheck import RECHECK_ID, SCALING_POLICY_ID

BASE_ID = "BASE"


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class GovernedSessions:
    def __init__(
        self,
        store: SqliteStore,
        orchestrator: SolverPort,
        *,
        clock: Callable[[], str] = utc_now,
        allow_self_approval: bool = False,
        policy: AdmissionPolicy = AdmissionPolicy.STRICT,
        require_units: bool | None = None,  # deprecated alias: True=STRICT, False=LEGACY
        production: bool = False,
        business_policies: Mapping[str, BusinessTolerancePolicy] | None = None,
        require_business_policy: bool = False,
    ) -> None:
        self._production = production
        self._business_policies: dict[str, BusinessTolerancePolicy] = dict(business_policies or {})
        self._require_business_policy = require_business_policy
        self._store = store
        self._orch = orchestrator
        self._clock = clock
        self._self_ok = allow_self_approval
        if require_units is not None:
            policy = AdmissionPolicy.STRICT if require_units else AdmissionPolicy.LEGACY_UNVERIFIED
        self._policy = policy

    def _db(self, p: Principal) -> SqliteStore:
        """Every read and write goes through the caller's own tenant partition."""
        return self._store.scoped(p.tenant_id)

    def _emit(
        self,
        unit: GovernanceUnit,
        p: Principal,
        action: str,
        sid: str,
        request_id: str,
        **details: str | int | bool,
    ) -> None:
        """The audit event of a change, committed by the same transaction as the change."""
        unit.emit(
            OutboxEvent(
                uuid.uuid4().hex,
                {
                    "tenant_id": p.tenant_id,
                    "actor_id": p.id,
                    "roles": sorted(r.value for r in p.roles),
                    "action": action,
                    "object_id": sid[:128],
                    "request_id": request_id[:64],
                    "occurred_at": self._clock(),
                    "details": details,
                },
            )
        )

    @property
    def store(self) -> SqliteStore:
        return self._store

    @property
    def orchestrator(self) -> SolverPort:
        return self._orch

    @property
    def policy(self) -> AdmissionPolicy:
        return self._policy

    def list_sessions(self, p: Principal) -> list[tuple[str, str, str, str]]:
        p.require(Role.VIEWER)
        return self._db(p).list_sessions()

    def append_proposals[T](
        self,
        p: Principal,
        sid: str,
        fn: Callable[[Ledger], tuple[Ledger, T]],
        *,
        understanding: tuple[str, Callable[[T], str]] | None = None,
        request_id: str = "library",
    ) -> T:
        """Append untrusted proposals (never confirmations) to the caller's own session.

        ``understanding`` = (factory_id, body builder): the analysis that produced the proposals is
        stored by the same transaction, so neither can survive without the other.
        """
        p.require(Role.PLANNER)
        store = self._db(p)
        led = store.load_ledger(sid)
        new, extra = fn(led)
        with store.unit_of_work() as unit:
            unit.save_ledger(sid, new, led.head, self._clock())
            if understanding is not None:
                factory_id, build = understanding
                unit.save_understanding(sid, factory_id, build(extra), self._clock())
            self._emit(
                unit,
                p,
                "planning.proposals_added",
                sid,
                request_id,
                added=len(new.entries) - len(led.entries),
                ledger_head=new.head,
            )
        return extra

    def understanding_of(self, p: Principal, sid: str, factory_id: str | None = None) -> str | None:
        if not p.roles & {Role.VIEWER, Role.PLANNER, Role.APPROVER}:
            p.require(Role.VIEWER)
        return self._db(p).load_understanding(sid, factory_id)

    # ---- formulation
    def create(
        self,
        p: Principal,
        session_id: str,
        title: str,
        *,
        request_id: str = "library",
        idempotency: tuple[str, str] | None = None,
    ) -> None:
        p.require(Role.PLANNER)
        with self._db(p).unit_of_work() as unit:
            unit.create_session(session_id, title, p.id, self._clock())
            self._emit(unit, p, "planning.session_created", session_id, request_id)
            if idempotency is not None:
                unit.remember(
                    "create", session_id, idempotency[0], idempotency[1], "{}", self._clock()
                )

    def _edit(
        self,
        p: Principal,
        sid: str,
        fn: Callable[[Ledger], Ledger],
        action: str,
        request_id: str,
    ) -> FormulationState:
        p.require(Role.PLANNER)
        store = self._db(p)
        led = store.load_ledger(sid)
        new = fn(led)
        with store.unit_of_work() as unit:
            unit.save_ledger(sid, new, led.head, self._clock())
            self._emit(unit, p, action, sid, request_id, ledger_head=new.head)
        return analyze(new)

    def state(self, p: Principal, sid: str) -> FormulationState:
        if not p.roles & {Role.VIEWER, Role.PLANNER, Role.APPROVER}:
            p.require(Role.VIEWER)
        return analyze(self._db(p).load_ledger(sid))

    def ingest(
        self,
        service: Principal,
        sid: str,
        text: str,
        extractor: Extractor,
        *,
        request_id: str = "library",
    ) -> IngestReport:
        service.require(Role.EXTRACTOR)
        store = self._db(service)
        led = store.load_ledger(sid)
        report = ingest_text(led, text, extractor, service)
        with store.unit_of_work() as unit:
            unit.save_ledger(sid, report.ledger, led.head, self._clock())
            self._emit(
                unit,
                service,
                "planning.claims_ingested",
                sid,
                request_id,
                accepted=len(report.accepted),
                source_sha256=report.source_sha256,
            )
        return report

    def convert_units(
        self,
        p: Principal,
        sid: str,
        slot: str,
        to_unit: str,
        rationale: str,
        *,
        request_id: str = "library",
    ) -> FormulationState:
        """A planner approves one exact unit conversion (recorded as an immutable event)."""
        return self._edit(
            p,
            sid,
            lambda ledger: convert_units(ledger, slot, to_unit, p.id, rationale, self._clock()),
            "planning.units_converted",
            request_id,
        )

    def assert_fact(
        self, p: Principal, sid: str, key: str, value: str | int, *, request_id: str = "library"
    ) -> FormulationState:
        return self._edit(
            p,
            sid,
            lambda ledger: ledger.assert_fact(key, value, p.id),
            "planning.fact_asserted",
            request_id,
        )

    def confirm(
        self, p: Principal, sid: str, keys: list[str], *, request_id: str = "library"
    ) -> FormulationState:
        return self._edit(
            p,
            sid,
            lambda ledger: confirm_keys(ledger, keys, p.id),
            "planning.facts_confirmed",
            request_id,
        )

    def assume_defaults(
        self, p: Principal, sid: str, rationale: str, *, request_id: str = "library"
    ) -> FormulationState:
        return self._edit(
            p,
            sid,
            lambda ledger: apply_defaults(ledger, p.id, rationale),
            "planning.defaults_assumed",
            request_id,
        )

    def retract(
        self, p: Principal, sid: str, seq: int, *, request_id: str = "library"
    ) -> FormulationState:
        return self._edit(
            p,
            sid,
            lambda ledger: ledger.retract(seq, p.id),
            "planning.fact_retracted",
            request_id,
        )

    def resolve(
        self, p: Principal, sid: str, winner_seq: int, *, request_id: str = "library"
    ) -> FormulationState:
        return self._edit(
            p,
            sid,
            lambda ledger: ledger.resolve(winner_seq, p.id),
            "planning.contradiction_resolved",
            request_id,
        )

    def build(self, p: Principal, sid: str) -> FormulationResult:
        p.require(Role.PLANNER)
        return formulate(self._db(p).load_ledger(sid))

    # ---- decision
    def _policy_for(self, tenant_id: str) -> BusinessTolerancePolicy | None:
        """The tenant's own business policy, or ``None`` if none is configured for it. Never
        another tenant's, and never a stand-in: a missing policy is a state of its own."""
        return self._business_policies.get(tenant_id)

    def _effective(self, config: DecisionConfig, tenant_id: str) -> DecisionConfig:
        """The server's admission and business policies always replace whatever was asked."""
        return config.model_copy(
            update={
                "admission_policy": self._policy,
                "require_unit_evidence": self._policy is AdmissionPolicy.STRICT,
                "business_policy": self._policy_for(tenant_id),
                "business_policy_required": self._require_business_policy,
            }
        )

    def _assemble(
        self,
        ledger: Ledger,
        built: FormulationResult,
        scenarios: Sequence[ScenarioSpec],
        run: Callable[
            [str, PlanningProblem, CompiledFormulation, UnitEvidence | None, AdmissionRecord],
            ScenarioRun,
        ],
    ) -> list[ScenarioRun]:
        """Baseline and scenarios, admitted under the current policy. ``run`` supplies each
        result: from the solver for a new decision, from storage for a re-verification."""
        if built.problem is None or built.compiled is None:
            raise SessionError("NOT_READY", f"formulation is {built.state.status.value}")
        ev, pol = built.unit_evidence, self._policy
        # fail-closed: nothing is solved unless the ledger-level admission succeeds
        adm = admit_ledger_formulation(ledger, built, pol)
        runs = [run(BASE_ID, built.problem, built.compiled, ev, adm)]
        for spec in scenarios:
            if spec.scenario_id == BASE_ID:
                raise SessionError("RESERVED_ID", "scenario id BASE is reserved")
            cs = compile_scenario(built.problem, spec)
            sadm = admit_for_solve(
                cs.problem, cs.formulation, policy=pol, units=ev, provenance=adm.provenance
            )
            runs.append(run(spec.scenario_id, cs.problem, cs.formulation, ev, sadm))
        return runs

    def run_decision(
        self,
        p: Principal,
        sid: str,
        scenarios: Sequence[ScenarioSpec],
        config: DecisionConfig | None = None,
        *,
        request_id: str = "library",
        idempotency: tuple[str, str] | None = None,  # (key, sha256 of the request)
    ) -> DecisionBrief:
        p.require(Role.PLANNER)
        store = self._db(p)
        ledger = store.load_ledger(sid)
        built = formulate(ledger)
        if built.problem is None or built.compiled is None or built.record is None:
            raise SessionError("NOT_READY", f"formulation is {built.state.status.value}")
        pol = self._policy

        def solve(
            scenario_id: str,
            problem: PlanningProblem,
            formulation: CompiledFormulation,
            units: UnitEvidence | None,
            admission: AdmissionRecord,
        ) -> ScenarioRun:
            return solve_run(
                self._orch,
                scenario_id,
                problem,
                formulation,
                units=units,
                policy=pol,
                admission=admission,
            )

        runs = self._assemble(ledger, built, list(scenarios), solve)
        asked = config or DecisionConfig()
        effective = self._effective(asked, p.tenant_id)
        brief = decide(runs[0], runs[1:], effective)
        executions = [r.model_dump(mode="json") for r in execution_records(runs, brief)]
        specs = {spec.scenario_id: spec for spec in scenarios}
        evidence = BriefEvidence(
            config_json=asked.model_copy(
                update={"business_policy": None, "business_policy_required": False}
            ).model_dump_json(),
            runs=tuple(
                StoredRun(
                    scenario_id=r.scenario_id,
                    spec=specs.get(r.scenario_id),
                    model_sha256=r.model_sha256,
                    result_json=None
                    if r.result is None
                    else r.result.model_dump_json(by_alias=True),
                )
                for r in runs
            ),
            business_policy_json=None
            if effective.business_policy is None
            else effective.business_policy.model_dump_json(),
            business_policy_required=effective.business_policy_required,
        )
        with store.unit_of_work() as unit:
            # a brief is saved only against the facts it was made from
            unit.require_ledger_head(sid, ledger.head)
            unit.save_brief(sid, brief, built.record.record_sha256, p.id, self._clock())
            unit.save_brief_evidence(sid, brief.brief_sha256, evidence.model_dump_json())
            unit.save_executions(sid, brief.brief_sha256, json.dumps(executions, sort_keys=True))
            self._emit(
                unit,
                p,
                "planning.brief_created",
                sid,
                request_id,
                brief_sha256=brief.brief_sha256,
                verification=VERIFICATION_AUTHORITY,
                verifier_rules=f"{RECHECK_ID},{SCALING_POLICY_ID}",
            )
            if idempotency is not None:
                unit.remember(
                    "decide",
                    sid,
                    idempotency[0],
                    idempotency[1],
                    brief.model_dump_json(),
                    self._clock(),
                )
        return brief

    def _prepare_review(
        self,
        p: Principal,
        sid: str,
        brief_sha256: str,
        verdict: Verdict,
        scenario_id: str | None,
        acknowledged: frozenset[str],
        reason: str,
    ) -> tuple[DecisionBrief, str, DecisionHistory, DecisionHistory]:
        """Every check that needs no replay and writes nothing. Raises for a refusal."""
        p.require(Role.APPROVER)
        if self._production and verdict is Verdict.APPROVED:
            raise DecisionError(
                "PRODUCTION_APPROVAL_BLOCKED",
                "approval is unavailable while independent verification is under audit",
            )
        store = self._db(p)
        brief, form_sha, created_by = store.get_brief(sid, brief_sha256)
        hist = store.load_history(sid)
        new = hist.record(
            brief=brief,
            session_id=sid,
            formulation_record_sha256=form_sha,
            principal=p,
            verdict=verdict,
            scenario_id=scenario_id,
            acknowledged=acknowledged,
            reason=reason,
            recorded_at=self._clock(),
            brief_created_by=created_by,
            allow_self_approval=self._self_ok,
        )
        return brief, form_sha, hist, new

    def check_approval(
        self,
        p: Principal,
        sid: str,
        brief_sha256: str,
        verdict: Verdict,
        scenario_id: str | None,
        acknowledged: frozenset[str],
        reason: str,
    ) -> None:
        """Whether this review would be refused before any verification: role, production block,
        self-approval, approvability and current metadata. Writes nothing, so a caller can audit a
        refusal as a refusal, and never record an attempt that must fail as one that may succeed."""
        self._prepare_review(p, sid, brief_sha256, verdict, scenario_id, acknowledged, reason)

    def _reverify(self, p: Principal, sid: str, brief: DecisionBrief, formulation_sha: str) -> str:
        """Rebuild ``brief`` from the current ledger and the stored raw results using today's
        verifier, decision code and policies. No solver is called. Anything but an identical
        brief refuses the approval; the stored brief is never altered or upgraded.

        Returns the ledger head that was verified: the approval is committed only while the facts
        still have exactly that head."""
        store = self._db(p)
        body = store.get_brief_evidence(sid, brief.brief_sha256)
        if body is None:
            raise DecisionError(
                "EVIDENCE_UNAVAILABLE",
                "the inputs of this brief were not saved, so it cannot be verified again; "
                "run the decision again",
            )
        try:
            evidence = BriefEvidence.model_validate_json(body)
            ledger = store.load_ledger(sid)
            built = formulate(ledger)
            if built.record is None or built.record.record_sha256 != formulation_sha:
                raise DecisionError(
                    "STALE_FORMULATION",
                    "the facts changed after this brief was made; run the decision again",
                )
            stored = {r.scenario_id: r for r in evidence.runs}
            baseline = stored.get(BASE_ID)
            specs = [r.spec for r in evidence.runs if r.spec is not None]
            if (
                len(stored) != len(evidence.runs)
                or baseline is None
                or baseline.spec is not None
                or len(specs) != len(evidence.runs) - 1
                or any(r.spec.scenario_id != r.scenario_id for r in evidence.runs if r.spec)
            ):
                raise DecisionError("EVIDENCE_INVALID", "stored scenarios are inconsistent")

            def replay(
                scenario_id: str,
                problem: PlanningProblem,
                formulation: CompiledFormulation,
                units: UnitEvidence | None,
                admission: AdmissionRecord,
            ) -> ScenarioRun:
                item = stored[scenario_id]
                return ScenarioRun(
                    scenario_id,
                    problem,
                    formulation,
                    item.result(),
                    item.model_sha256,
                    units,
                    admission,
                )

            runs = self._assemble(ledger, built, specs, replay)
            again = decide(runs[0], runs[1:], self._effective(evidence.config(), p.tenant_id))
        except DecisionError:
            raise
        except Exception as exc:  # whatever cannot be verified again cannot be approved
            raise DecisionError(
                "REVERIFICATION_FAILED", f"{type(exc).__name__}: {str(exc)[:200]}"
            ) from exc
        if again.brief_sha256 != brief.brief_sha256:
            raise DecisionError(
                "NOT_REPRODUCIBLE",
                "current verification rules and policies do not reproduce this brief; it stays "
                "on record but cannot be approved. Run the decision again",
            )
        return ledger.head

    def decide_on(
        self,
        p: Principal,
        sid: str,
        brief_sha256: str,
        verdict: Verdict,
        scenario_id: str | None,
        acknowledged: frozenset[str],
        reason: str,
        *,
        request_id: str = "library",
        idempotency: tuple[str, str] | None = None,
        after_replay: Callable[[], None] | None = None,  # test seam: runs between replay and commit
    ) -> DecisionRecord:
        brief, _, hist, new = self._prepare_review(
            p, sid, brief_sha256, verdict, scenario_id, acknowledged, reason
        )
        form_sha = self._db(p).get_brief(sid, brief_sha256)[1]
        verified_head: str | None = None
        if verdict is Verdict.APPROVED:  # recording a rejection needs no proof
            verified_head = self._reverify(p, sid, brief, form_sha)
            if after_replay is not None:
                after_replay()
        record = new.records[-1]
        with self._db(p).unit_of_work() as unit:
            if verified_head is not None:
                # same transaction as the write: a change of facts since the replay rolls it back
                unit.require_ledger_head(sid, verified_head)
            unit.save_history(sid, new, hist.head)
            self._emit(
                unit,
                p,
                "planning.review_recorded",
                sid,
                request_id,
                record_sha256=record.record_sha256,
                verdict=verdict.value,
                production_approval=PRODUCTION_APPROVAL,
                verified_ledger_head=verified_head or "",
            )
            if idempotency is not None:
                unit.remember(
                    "decide-on",
                    sid,
                    idempotency[0],
                    idempotency[1],
                    record.model_dump_json(),
                    self._clock(),
                )
        return record

    # ---- outcome and end-to-end evidence
    def record_outcome(
        self,
        p: Principal,
        sid: str,
        *,
        decision_record_sha256: str,
        summary: str,
        observed_objective: str | None,
        data_classification: Literal["synthetic", "operational"],
        request_id: str = "library",
        idempotency: tuple[str, str] | None = None,
    ) -> OutcomeRecord:
        """A person reports what happened after a decision. It changes nothing and controls
        nothing."""
        if not p.roles & {Role.PLANNER, Role.APPROVER}:
            p.require(Role.PLANNER)
        store = self._db(p)
        if decision_record_sha256 not in {r.record_sha256 for r in store.load_history(sid).records}:
            raise SessionError("UNKNOWN_DECISION", "no such recorded decision in this session")

        def build(seq: int) -> str:
            return OutcomeRecord(
                seq=seq,
                decision_record_sha256=decision_record_sha256,
                summary=summary,
                observed_objective=observed_objective,
                data_classification=data_classification,
                recorded_by=p.id,
                recorded_at=self._clock(),
            ).model_dump_json()

        with store.unit_of_work() as unit:
            body = unit.append_outcome(sid, build)
            self._emit(
                unit,
                p,
                "planning.outcome_recorded",
                sid,
                request_id,
                decision_record_sha256=decision_record_sha256,
                data_classification=data_classification,
            )
            if idempotency is not None:
                unit.remember("outcome", sid, idempotency[0], idempotency[1], body, self._clock())
        return OutcomeRecord.model_validate_json(body)

    def replay(
        self, p: Principal, sid: str, operation: str, key: str, request_sha: str
    ) -> str | None:
        """The stored response of an already applied request, or None if the key is new."""
        store = self._db(p)
        if operation != "create":
            store.load_ledger(sid)  # unknown in this tenant: 404 before anything else
        found = store.remembered(operation, sid, key)
        if found is None:
            return None
        if found.request_sha256 != request_sha:
            raise StoreError("IDEMPOTENCY_KEY_REUSED", "this key was used for a different request")
        return found.response

    def latest_brief(self, p: Principal, sid: str) -> DecisionBrief:
        """The latest decision run's sealed brief, so a second person can review it."""
        if not p.roles & {Role.VIEWER, Role.PLANNER, Role.APPROVER}:
            p.require(Role.VIEWER)
        store = self._db(p)
        latest = store.latest_executions(sid)
        if latest is None:
            raise StoreError("UNKNOWN_BRIEF", "no decision has been run for this session")
        return store.get_brief(sid, latest[0])[0]

    def trace(
        self, p: Principal, sid: str, understanding: WorkflowStage, audit: WorkflowStage
    ) -> WorkflowTrace:
        """The stages of one session, each with the evidence that exists for it right now."""
        if not p.roles & {Role.VIEWER, Role.PLANNER, Role.APPROVER}:
            p.require(Role.VIEWER)
        store = self._db(p)
        ledger = store.load_ledger(sid)
        built = formulate(ledger)
        latest = store.latest_executions(sid)
        brief_sha = None if latest is None else latest[0]
        executions = (
            ()
            if latest is None
            else tuple(ExecutionRecord.model_validate(r) for r in json.loads(latest[1]))
        )
        brief = None if brief_sha is None else store.get_brief(sid, brief_sha)[0]
        history = store.load_history(sid)
        outcomes = tuple(OutcomeRecord.model_validate_json(b) for b in store.load_outcomes(sid))
        current = [r for r in history.records if r.brief_sha256 == brief_sha]
        compiled = built.compiled
        solved = bool(executions)

        def stage(name: str, status: str, **evidence: object) -> WorkflowStage:
            return WorkflowStage(stage=name, status=status, evidence=evidence)

        stages = (
            stage(
                "INDUSTRIAL_INPUT",
                "RECORDED" if ledger.entries else "PENDING",
                ledger_entries=len(ledger.entries),
                ledger_head=ledger.head,
            ),
            understanding,
            stage(
                "CANONICAL_PROBLEM_IR",
                "BUILT" if compiled is not None else "PENDING",
                formulation_status=built.state.status.value,
                confirmed_facts=len(built.state.facts),
                open_issues=len(built.state.issues),
                spec_sha256=None if compiled is None else compiled.manifest.spec_sha256,
                model_sha256=next(
                    (e.model_sha256 for e in executions if e.scenario_id == "BASE"), None
                ),
            ),
            stage(
                "MATHEMATICAL_FORMULATION",
                "BUILT" if compiled is not None else "PENDING",
                **(
                    {}
                    if compiled is None
                    else {
                        "objective_mode": compiled.manifest.mode.value,
                        "variables": len(compiled.manifest.variables),
                        "constraints": len(compiled.manifest.constraints),
                    }
                ),
            ),
            stage(
                "SOLVER_SELECTION",
                "SELECTED" if solved else "PENDING",
                engines=sorted({e.selected_engine for e in executions}),
                reasons=sorted({e.selection_reason for e in executions}),
            ),
            stage(
                "SOLVER_EXECUTION",
                "EXECUTED_ADVISORY" if solved else "PENDING",
                scenarios=len(executions),
                outcomes={e.scenario_id: e.outcome for e in executions},
            ),
            stage(
                "INDEPENDENT_VERIFICATION",
                VERIFICATION_AUTHORITY if solved else "PENDING",
                trust_gate={e.scenario_id: e.trust_gate for e in executions},
                independently_verified=False,
            ),
            stage(
                "DECISION_INTELLIGENCE",
                "BRIEF_AVAILABLE_UNVERIFIED" if brief is not None else "PENDING",
                brief_sha256=brief_sha,
                recommendation=None if brief is None else brief.recommendation.status.value,
            ),
            stage(
                "HUMAN_APPROVAL",
                "HUMAN_REVIEW_RECORDED" if current else "PENDING",
                human_verdict=None if not current else current[-1].verdict.value,
                decision_record_sha256=None if not current else current[-1].record_sha256,
                production_approval=PRODUCTION_APPROVAL,
            ),
            audit,
            stage(
                "OUTCOME",
                "REPORTED" if outcomes else "PENDING",
                reported=len(outcomes),
            ),
        )
        return WorkflowTrace(
            session_id=sid, stages=stages, executions=executions, outcomes=outcomes
        )

    def history(self, sid: str, p: Principal | None = None) -> DecisionHistory:
        """Without a principal only the unscoped library partition is reachable, never a
        tenant's."""
        if p is None:
            return self._store.load_history(sid)
        if not p.roles & {Role.VIEWER, Role.PLANNER, Role.APPROVER}:
            p.require(Role.VIEWER)
        return self._db(p).load_history(sid)


class SessionError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
