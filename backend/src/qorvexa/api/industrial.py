"""Industrial Decision Studio API.

Safety boundary: QORVEXA is advisory and read-only toward industrial systems.
This API orchestrates natural language intake, human fact confirmation,
formulation with dimensional units validation, admission gating,
real HiGHS optimization, scenario intelligence, and human approval audit history.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from qorvexa.api.persistence_support import (
    deliver_audit,
    health_report,
    request_digest,
)
from qorvexa.api.security import request_id_of
from qorvexa.auth.deps import get_principal, record_audit, require
from qorvexa.auth.principal import Permission
from qorvexa.auth.principal import Principal as AuthPrincipal
from qorvexa.auth.principal import Role as AuthRole
from qorvexa.db.audit import AuditUnavailableError, append_audit, verify_chain
from qorvexa.db.session import Database
from qorvexa.industrial.decision_intelligence import (
    DecisionConfig,
    MetricDirection,
    MetricObjective,
)
from qorvexa.industrial.decision_intelligence.explanation import DecisionBrief
from qorvexa.industrial.formulation import ActorKind, FormulationError
from qorvexa.industrial.formulation.analysis import FormulationResult, FormulationState
from qorvexa.industrial.governance import (
    AuthorizationError,
    DecisionError,
    ExtractedClaim,
    GovernedSessions,
    SessionError,
    SqliteStore,
    StoreError,
    Verdict,
)
from qorvexa.industrial.governance.assurance import (
    Assurance,
    OutcomeRecord,
    WorkflowStage,
    WorkflowTrace,
)
from qorvexa.industrial.governance.authz import Principal as IndustrialPrincipal
from qorvexa.industrial.governance.authz import Role as IndustrialRole
from qorvexa.industrial.governance.decisions import DecisionHistory, DecisionRecord
from qorvexa.industrial.governance.gemini_extractor import (
    EXTRACTOR_SERVICE,
    EchoExtractor,
    ExtractionUnavailableError,
    GeminiExtractor,
)
from qorvexa.industrial.ontology.adapters import (
    ContextSnapshot,
    PlanningContext,
    UnderstandingLinks,
    link_report,
    planning_context,
    understanding_snapshot,
)
from qorvexa.industrial.ontology.integrity import IntegrityReport, verify_factory
from qorvexa.industrial.ontology.resolution import IdentityResolver
from qorvexa.industrial.ontology.retrieval import RetrievalError
from qorvexa.industrial.ontology.schema import OntologyError
from qorvexa.industrial.ontology.service import FactoryOntology
from qorvexa.industrial.ontology.store import (
    OntologyStore,
    SqliteOntologyStore,
)
from qorvexa.industrial.ontology.store import (
    StoreError as OntologyStoreError,
)
from qorvexa.industrial.ontology.understanding_record import UnderstandingRecord
from qorvexa.industrial.production_planning import ScenarioSpec
from qorvexa.industrial.production_planning.admission import AdmissionError, AdmissionPolicy
from qorvexa.industrial.understanding import (
    GeminiLLMProvider,
    LLMProvider,
    Readiness,
    SourceDocument,
    SqliteTerminologyStore,
    TerminologyBook,
    TerminologyError,
    UnderstandingInputError,
    UnderstandingReport,
    UnderstandingSession,
    emit_proposals,
)
from qorvexa.industrial.understanding.adapters import ProviderUnavailable
from qorvexa.industrial.understanding.clarification import ClarificationState
from qorvexa.industrial.understanding.models import Gap, Question
from qorvexa.industrial.understanding.terminology import TermEntry
from qorvexa.persistence.sqlite import DatabaseBusyError
from qorvexa.solver_fabric import LPOrchestrator
from qorvexa.solver_fabric.pool import PoolConfig, SolverPool
from qorvexa.solver_fabric.solver_router import RoutingAdapter

log = logging.getLogger("qorvexa.api.industrial")

router = APIRouter(prefix="/api/v1/industrial", tags=["industrial"])

DEFAULT_ONTOLOGY_DB_PATH = Path("industrial_ontology.db")


def _require_factory_access(ip: IndustrialPrincipal, factory_id: str) -> None:
    """Ensure authenticated principal has explicit authorization for the requested factory."""
    if ip.factories is None or factory_id not in ip.factories:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail=f"FACTORY_FORBIDDEN: Principal not authorized for factory {factory_id}",
        )


def to_industrial_principal(p: AuthPrincipal) -> IndustrialPrincipal:
    """Map authentication token principal to governed industrial principal."""
    roles: set[IndustrialRole] = set()
    if AuthRole.VIEWER in p.roles or AuthRole.AUDITOR in p.roles:
        roles.add(IndustrialRole.VIEWER)
    if AuthRole.ENGINEER in p.roles or AuthRole.ADMIN in p.roles:
        roles.add(IndustrialRole.PLANNER)
        roles.add(IndustrialRole.VIEWER)
    if AuthRole.APPROVER in p.roles:
        roles.add(IndustrialRole.APPROVER)
        roles.add(IndustrialRole.VIEWER)
    if AuthRole.TERMINOLOGY_REVIEWER in p.roles:
        roles.add(IndustrialRole.TERMINOLOGY_REVIEWER)
        roles.add(IndustrialRole.VIEWER)
    # deny by default: a token with no recognised role holds no industrial role
    if not p.tenant_id.strip():
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="FORBIDDEN: token has no tenant")
    factories: set[str] = set(p.asset_ids)
    factories.add(p.tenant_id)
    return IndustrialPrincipal(
        id=p.actor_id,
        kind=ActorKind.HUMAN,
        roles=frozenset(roles),
        factories=frozenset(factories),
        tenant_id=p.tenant_id,
    )


_composition_lock = threading.Lock()


def get_solver_pool(app_state: Any) -> SolverPool:
    """The one bounded solver pool of this application (closed by the app lifespan)."""
    pool: SolverPool | None = getattr(app_state, "solver_pool", None)
    if pool is None:
        settings = app_state.settings
        pool = SolverPool(
            PoolConfig(
                max_workers=settings.solver_pool_max_workers,
                max_queue=settings.solver_pool_max_queue,
            )
        )
        app_state.solver_pool = pool
    return pool


def _only_pooled(sessions: GovernedSessions, pool: SolverPool | None) -> bool:
    adapter = getattr(sessions.orchestrator, "adapter", None)  # only the real orchestrator has one
    if pool is None:
        return False
    if isinstance(adapter, RoutingAdapter):
        return bool(adapter.engines) and all(e is pool for e in adapter.engines.values())
    return adapter is pool


def get_governed_sessions(request: Request) -> GovernedSessions:
    """Retrieve or initialize the singleton GovernedSessions instance.

    The application composes it with the bounded ``SolverPool`` and STRICT admission; there is no
    fallback to an unpooled adapter. Only code (never a request) can inject another instance, and
    production refuses one that would solve outside the pool or relax admission.
    """
    app_state = request.app.state
    with _composition_lock:
        sessions: GovernedSessions | None = getattr(app_state, "governed_sessions", None)
        if sessions is None:
            data_dir = app_state.settings.data_dir
            data_dir.mkdir(parents=True, exist_ok=True)
            store = SqliteStore(
                data_dir / "industrial_governance.db",
                busy_timeout_ms=app_state.settings.sqlite_busy_timeout_ms,
            )
            sessions = GovernedSessions(
                store,
                # adaptive selection over bounded engines only: CP-SAT would run inside
                # this process, so it is not offered until it has a pooled worker
                LPOrchestrator(RoutingAdapter(highs=get_solver_pool(app_state))),
                production=app_state.settings.environment == "production",
                policy=AdmissionPolicy.STRICT,
                # separation of duties is the setting, in every environment; production keeps its
                # own fixed floor (approval is blocked there altogether, see GovernedSessions)
                allow_self_approval=(
                    app_state.settings.environment != "production"
                    and not app_state.settings.require_separation_of_duties
                ),
                business_policies=getattr(app_state, "business_policies", {}),
                require_business_policy=getattr(app_state, "require_business_policy", False),
            )
            app_state.governed_sessions = sessions
    if app_state.settings.environment == "production" and not (
        sessions.policy is AdmissionPolicy.STRICT
        and _only_pooled(sessions, getattr(app_state, "solver_pool", None))
    ):
        log.critical("SOLVER GOVERNANCE: refusing sessions that bypass the pool or admission")
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail="SOLVER_GOVERNANCE: unavailable"
        )
    return sessions


def get_terminology_store(request: Request, ip: IndustrialPrincipal) -> SqliteTerminologyStore:
    """The caller's tenant partition of the terminology store."""
    app_state = request.app.state
    if not hasattr(app_state, "terminology_store") or app_state.terminology_store is None:
        data_dir = app_state.settings.data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        db_path = data_dir / "industrial_terminology.db"
        app_state.terminology_store = SqliteTerminologyStore(
            db_path, busy_timeout_ms=app_state.settings.sqlite_busy_timeout_ms
        )
    base = cast(SqliteTerminologyStore, app_state.terminology_store)
    return base.scoped(ip.tenant_id)


def get_ontology_store(request: Request, ip: IndustrialPrincipal) -> OntologyStore:
    """The caller's tenant partition of the ontology store."""
    app_state = request.app.state
    if not hasattr(app_state, "ontology_store") or app_state.ontology_store is None:
        data_dir = getattr(app_state, "settings", None) and getattr(
            app_state.settings, "data_dir", None
        )
        if data_dir:
            data_dir.mkdir(parents=True, exist_ok=True)
            db_path = data_dir / "industrial_ontology.db"
        else:
            db_path = DEFAULT_ONTOLOGY_DB_PATH
        app_state.ontology_store = SqliteOntologyStore(
            db_path,
            busy_timeout_ms=getattr(
                getattr(app_state, "settings", None), "sqlite_busy_timeout_ms", 10_000
            ),
        )
    return cast(SqliteOntologyStore, app_state.ontology_store).scoped(ip.tenant_id)


def get_factory_ontology(
    request: Request, ip: IndustrialPrincipal, factory_id: str
) -> FactoryOntology:
    """Retrieve or initialize one tenant's FactoryOntology for a factory."""
    app_state = request.app.state
    if not hasattr(app_state, "factory_ontologies") or app_state.factory_ontologies is None:
        app_state.factory_ontologies = {}
    key = (ip.tenant_id, factory_id)
    if key not in app_state.factory_ontologies:
        store = get_ontology_store(request, ip)
        app_state.factory_ontologies[key] = FactoryOntology(store, factory_id)
    return cast(FactoryOntology, app_state.factory_ontologies[key])


def _stored_understanding(
    sessions: GovernedSessions, ip: IndustrialPrincipal, session_id: str, factory_id: str | None
) -> UnderstandingRecord | None:
    body = sessions.understanding_of(ip, session_id, factory_id)
    return None if body is None else UnderstandingRecord.model_validate_json(body)


def get_understanding_session(
    request: Request,
    ip: IndustrialPrincipal,
    session_id: str,
    factory_id: str,
    stored: UnderstandingRecord | None = None,
) -> UnderstandingSession:
    """Retrieve or create one tenant's UnderstandingSession for a session and factory."""
    app_state = request.app.state
    if not hasattr(app_state, "understanding_sessions") or app_state.understanding_sessions is None:
        app_state.understanding_sessions = {}
    key = (ip.tenant_id, session_id, factory_id)
    if key not in app_state.understanding_sessions:
        store = get_terminology_store(request, ip)
        book = TerminologyBook(store, factory_id)
        provider: LLMProvider | None = None
        gemini = GeminiLLMProvider()
        if gemini.is_configured:
            provider = gemini
        rebuilt = UnderstandingSession(book, provider=provider)
        if stored is not None:
            rebuilt.restore(stored.documents)
        app_state.understanding_sessions[key] = rebuilt
    return cast(UnderstandingSession, app_state.understanding_sessions[key])


def _handle_domain_error(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):  # already a deliberate response: keep its status
        return exc
    if isinstance(exc, DatabaseBusyError):
        return HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="DATABASE_BUSY: nothing was written; retry",
            headers={"Retry-After": "2"},
        )
    if isinstance(exc, UnderstandingInputError):
        return HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, TerminologyError):
        if exc.code == "UNKNOWN_TERM":
            return HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc))
        if exc.code in {"VERSION_CONFLICT", "TERM_CONFLICT"}:
            return HTTPException(status.HTTP_409_CONFLICT, detail=str(exc))
        return HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, StoreError):
        if exc.code in {"UNKNOWN_SESSION", "UNKNOWN_BRIEF"}:
            return HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc))
        if exc.code in {
            "SESSION_EXISTS",
            "STALE_HEAD",
            "IDEMPOTENCY_KEY_REUSED",
            "DUPLICATE_REQUEST",
        }:
            return HTTPException(status.HTTP_409_CONFLICT, detail=str(exc))
        return HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, OntologyError):
        if exc.code in {"VERSION_CONFLICT", "REVISION_CONFLICT", "IDEMPOTENCY_CONFLICT"}:
            return HTTPException(status.HTTP_409_CONFLICT, detail=str(exc))
        if exc.code in {"FACTORY_FORBIDDEN", "HUMAN_APPROVAL_REQUIRED", "FORBIDDEN"}:
            return HTTPException(status.HTTP_403_FORBIDDEN, detail=str(exc))
        if exc.code in {"UNKNOWN_ENTITY", "UNKNOWN_RELATION", "UNKNOWN_LINE"}:
            return HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc))
        return HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, OntologyStoreError):
        if exc.code == "REVISION_CONFLICT":
            return HTTPException(status.HTTP_409_CONFLICT, detail=str(exc))
        return HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, RetrievalError):
        missing = str(exc).startswith("UNKNOWN")
        code = status.HTTP_404_NOT_FOUND if missing else status.HTTP_400_BAD_REQUEST
        return HTTPException(code, detail=str(exc))
    if isinstance(exc, AuthorizationError):
        return HTTPException(status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, (SessionError, FormulationError, DecisionError)):
        return HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, AdmissionError):
        return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))
    if isinstance(exc, (ExtractionUnavailableError, ProviderUnavailable)):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    log.exception("Unexpected error in industrial API: %s", exc)
    return HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Internal server error")


def industrial_access(
    *roles: IndustrialRole, write: bool = False, cost: int = 1
) -> Callable[..., AuthPrincipal]:
    """Authenticated, rate limited, and holding at least one of ``roles`` (none = any).

    The limiter key names the tenant and the person, in a bucket of its own for this router, so
    one tenant's use can never use up another's and industrial load cannot starve other routes.
    A denial is audited. Whatever the route or the service behind it checks stays in force: this
    is the first gate, not the only one.
    """
    wanted = frozenset(roles)

    def dependency(
        request: Request, principal: Annotated[AuthPrincipal, Depends(get_principal)]
    ) -> AuthPrincipal:
        settings = request.app.state.settings
        limit = settings.rate_limit_write_per_min if write else settings.rate_limit_read_per_min
        decision = request.app.state.limiter.allow(
            f"p:{principal.tenant_id}:{principal.actor_id}:i{'w' if write else 'r'}", limit, cost
        )
        if not decision.allowed:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded",
                headers={"Retry-After": str(decision.retry_after)},
            )
        try:
            held = to_industrial_principal(principal).roles
        except HTTPException:  # a token without a tenant
            record_audit(
                request,
                action="authz.denied",
                outcome="denied",
                actor_id=principal.actor_id,
                roles=principal.roles,
                object_id=request.url.path,
                reason="no_tenant",
            )
            raise
        if wanted and not held & wanted:
            record_audit(
                request,
                action="authz.denied",
                outcome="denied",
                tenant_id=principal.tenant_id,
                actor_id=principal.actor_id,
                roles=principal.roles,
                object_id=request.url.path,
                reason="missing_role:" + "|".join(sorted(r.value for r in wanted)),
            )
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Forbidden")
        return principal

    return dependency


def _deny_review(
    request: Request, principal: AuthPrincipal, session_id: str, exc: Exception
) -> None:
    """A refused review is recorded as refused, with who and why (a refusal never fails open)."""
    record_audit(
        request,
        action="planning.review_denied",
        outcome="denied",
        tenant_id=principal.tenant_id,
        actor_id=principal.actor_id,
        roles=principal.roles,
        object_type="planning_session",
        object_id=session_id[:128],
        reason=str(getattr(exc, "code", type(exc).__name__)),
    )


def _audit(
    request: Request,
    principal: AuthPrincipal,
    action: str,
    session_id: str,
    details: dict[str, Any] | None = None,
    *,
    object_type: str = "planning_session",
) -> None:
    """Append to the tenant's hash-chained audit log; if it cannot, the request fails (503)."""
    database: Database = request.app.state.db
    database.ensure_ready()
    database.run_with_retry(
        lambda session: append_audit(
            session,
            tenant_id=principal.tenant_id,
            actor_id=principal.actor_id,
            roles=principal.roles,
            action=action,
            object_type=object_type,
            object_id=session_id[:128],
            outcome="allowed",
            request_id=request_id_of(request),
            details=details or {},
        )
    )


def _deliver(request: Request, ip: IndustrialPrincipal) -> None:
    """Deliver the caller's committed-but-unrecorded audit events (never fails the request)."""
    sessions = get_governed_sessions(request)
    deliver_audit(request.app.state.db, sessions.store.scoped(ip.tenant_id))


IdempotencyKey = Annotated[
    str | None, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{8,128}$")
]


def _replayed(
    sessions: GovernedSessions,
    ip: IndustrialPrincipal,
    session_id: str,
    operation: str,
    idempotency: tuple[str, str] | None,
    response: Response,
) -> str | None:
    """The original answer to an already applied request with this key, if any."""
    if idempotency is None:
        return None
    stored = sessions.replay(ip, session_id, operation, *idempotency)
    if stored is not None:
        response.headers["Idempotency-Replayed"] = "true"
    return stored


# ---- Request / Response Schemas ----


class CreateSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    title: str = Field(min_length=1, max_length=256)


class SessionSummary(BaseModel):
    id: str
    title: str
    created_by: str
    created_at: str


class IngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=20000)
    claims: list[ExtractedClaim] | None = None
    factory_id: str | None = Field(default=None, max_length=64)
    speaker_role: str | None = Field(default=None, max_length=64)
    turn: int = Field(default=0, ge=0)
    line_id: str | None = Field(default=None, max_length=64)
    department: str | None = Field(default=None, max_length=64)
    default_currency: str | None = Field(default=None, max_length=16)


class IngestResponse(BaseModel):
    source_sha256: str
    accepted_count: int
    rejected_count: int
    accepted: list[ExtractedClaim]
    rejected: list[tuple[ExtractedClaim, str]]
    state: FormulationState
    understanding: UnderstandingReport | None = None
    readiness: Readiness | None = None
    questions: list[Question] = Field(default_factory=list)


class ProposeTermRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expression: str = Field(min_length=1, max_length=256)
    concept: str = Field(min_length=1, max_length=256)
    meaning: str = Field(default="", max_length=1000)
    entity_type: str | None = Field(default=None, max_length=64)
    canonical_id: str | None = Field(default=None, max_length=64)
    line_id: str | None = Field(default=None, max_length=64)
    department: str | None = Field(default=None, max_length=64)
    language: str = Field(default="", max_length=32)
    dialect: str = Field(default="", max_length=32)
    aliases: list[str] = Field(default_factory=list)
    spelling_variants: list[str] = Field(default_factory=list)


class TermNoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(default="", max_length=1000)


class CorrectTermRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=1, max_length=1000)
    meaning: str | None = None
    concept: str | None = None
    entity_type: str | None = None
    canonical_id: str | None = None
    line_id: str | None = None
    department: str | None = None
    aliases: list[str] | None = None
    spelling_variants: list[str] | None = None


class RollbackTermRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to_version: int = Field(ge=1)
    note: str = Field(min_length=1, max_length=1000)


class ClarificationsResponse(BaseModel):
    session_id: str
    clarification_state: ClarificationState
    questions: list[Question]
    gaps: list[Gap]


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    keys: list[str] = Field(min_length=1, max_length=500)


class AssertFactRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=256)
    value: str | int


class AssumeDefaultsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rationale: str = Field(min_length=1, max_length=1000)


class RetractRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seq: int = Field(ge=0)


class ResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    winner_seq: int = Field(ge=0)


class ConvertUnitsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slot: str = Field(min_length=1, max_length=256)
    to_unit: str = Field(min_length=1, max_length=64)
    rationale: str = Field(min_length=1, max_length=1000)


class RunDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenarios: list[ScenarioSpec] = Field(default_factory=list)
    pareto_metrics: list[str] = Field(default_factory=lambda: ["objective", "total_volume"])


class DecideOnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    brief_sha256: str = Field(min_length=64, max_length=64)
    verdict: Verdict
    scenario_id: str | None = None
    acknowledged: list[str] = Field(default_factory=list)
    reason: str = Field(min_length=1, max_length=2000)


class ReportOutcomeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision_record_sha256: str = Field(min_length=64, max_length=64)
    summary: str = Field(min_length=1, max_length=2000)
    observed_objective: str | None = Field(default=None, max_length=64)
    data_classification: Literal["synthetic", "operational"]


# ---- Endpoints ----


@router.get("/health")
def industrial_health(
    principal: Annotated[AuthPrincipal, Depends(industrial_access())],
) -> dict[str, Any]:
    extractor = GeminiExtractor()
    return {
        "status": "ok",
        "solver": "HiGHS 1.16.0",
        "operating_mode": "advisory-read-only",
        "admission_policy": "STRICT",
        "gemini_extractor_available": extractor.is_available(),
    }


@router.get("/sessions", response_model=list[SessionSummary])
def list_sessions(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(industrial_access(IndustrialRole.VIEWER))],
) -> list[SessionSummary]:
    ip = to_industrial_principal(principal)
    sessions = get_governed_sessions(request)
    try:
        rows = sessions.list_sessions(ip)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    return [SessionSummary(id=r[0], title=r[1], created_by=r[2], created_at=r[3]) for r in rows]


@router.post("/sessions", status_code=status.HTTP_201_CREATED)
def create_session(
    request: Request,
    response: Response,
    body: CreateSessionRequest,
    principal: Annotated[
        AuthPrincipal, Depends(industrial_access(IndustrialRole.PLANNER, write=True))
    ],
    idempotency_key: IdempotencyKey = None,
) -> dict[str, str]:
    ip = to_industrial_principal(principal)
    sessions = get_governed_sessions(request)
    created = {"session_id": body.session_id, "title": body.title, "status": "created"}
    idempotency = None if idempotency_key is None else (idempotency_key, request_digest(body))
    try:
        ip.require(IndustrialRole.PLANNER)
        if _replayed(sessions, ip, body.session_id, "create", idempotency, response) is not None:
            _deliver(request, ip)
            return created
        _audit(request, principal, "planning.session_create_requested", body.session_id)
        sessions.create(
            ip,
            body.session_id,
            body.title,
            request_id=request_id_of(request),
            idempotency=idempotency,
        )
    except AuditUnavailableError:
        raise
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    _deliver(request, ip)
    return created


@router.get("/sessions/{session_id}/state", response_model=FormulationState)
def get_session_state(
    request: Request,
    session_id: str,
    principal: Annotated[AuthPrincipal, Depends(industrial_access(IndustrialRole.VIEWER))],
) -> FormulationState:
    ip = to_industrial_principal(principal)
    sessions = get_governed_sessions(request)
    try:
        return sessions.state(ip, session_id)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc


@router.post("/sessions/{session_id}/ingest", response_model=IngestResponse)
def ingest_text_claims(
    request: Request,
    session_id: str,
    body: IngestRequest,
    principal: Annotated[
        AuthPrincipal, Depends(industrial_access(IndustrialRole.PLANNER, write=True, cost=2))
    ],
) -> IngestResponse:
    ip = to_industrial_principal(principal)
    ip.require(IndustrialRole.PLANNER)
    sessions = get_governed_sessions(request)

    if body.claims is not None:
        extractor = EchoExtractor(body.claims)
        try:
            report = sessions.ingest(
                replace(EXTRACTOR_SERVICE, tenant_id=ip.tenant_id),
                session_id,
                body.text,
                extractor,
                request_id=request_id_of(request),
            )
            updated_state = sessions.state(ip, session_id)
        except Exception as exc:
            raise _handle_domain_error(exc) from exc
        _deliver(request, ip)

        return IngestResponse(
            source_sha256=report.source_sha256,
            accepted_count=len(report.accepted),
            rejected_count=len(report.rejected),
            accepted=list(report.accepted),
            rejected=list(report.rejected),
            state=updated_state,
        )

    factory_id = body.factory_id or principal.tenant_id or "default-factory"
    _require_factory_access(ip, factory_id)

    cache_key = (ip.tenant_id, session_id, factory_id)
    try:
        sessions.state(ip, session_id)  # unknown in this tenant: stop before caching anything
        stored = _stored_understanding(sessions, ip, session_id, factory_id)
        understanding_session = get_understanding_session(
            request, ip, session_id, factory_id, stored
        )
        doc_id = f"{session_id}-turn-{body.turn}"
        doc = SourceDocument(
            source_id=doc_id,
            factory_id=factory_id,
            text=body.text,
            speaker_role=body.speaker_role,
            turn=body.turn,
            line_id=body.line_id,
            department=body.department,
            default_currency=body.default_currency,
        )
        und_report: UnderstandingReport = understanding_session.submit(doc)

        # Link report with Ontology IdentityResolver
        links: UnderstandingLinks | None = None
        try:
            font = get_factory_ontology(request, ip, factory_id)
            fstate = font.view(ip)
            book = TerminologyBook(get_terminology_store(request, ip), factory_id)
            resolver = IdentityResolver(fstate, font.ontology, terms=book.entries())
            links = link_report(
                und_report, resolver, line_id=body.line_id, department=body.department
            )
        except Exception as ont_exc:
            log.warning("ontology linking skipped error=%s", type(ont_exc).__name__)

        earlier = () if stored is None else stored.documents
        record = UnderstandingRecord(
            factory_id=factory_id,
            documents=(*(d for d in earlier if d != doc), doc),
            report=und_report,
            links=links,
            clarification=understanding_session.clarification_state,
        )
        # Proposals and the analysis that produced them are committed together
        rejected_cands = sessions.append_proposals(
            ip,
            session_id,
            lambda ledger: emit_proposals(
                list(und_report.candidates),
                ledger,
                replace(EXTRACTOR_SERVICE, tenant_id=ip.tenant_id),
                source_ref=f"understanding:{und_report.report_sha256[:16]}",
            ),
            understanding=(factory_id, lambda _: record.model_dump_json()),
            request_id=request_id_of(request),
        )
        updated_state = sessions.state(ip, session_id)
    except Exception as exc:
        # the cached dialogue may be ahead of what was stored: rebuild it from storage next time
        getattr(request.app.state, "understanding_sessions", {}).pop(cache_key, None)
        raise _handle_domain_error(exc) from exc
    _deliver(request, ip)

    rejected_cand_keys = {c.key for (c, _) in rejected_cands}
    accepted_claims = [
        ExtractedClaim(key=c.key, value=c.value, quote=c.quote)
        for c in und_report.candidates
        if c.status in {"SUPPORTED", "BLOCKING_FEATURE"} and c.key not in rejected_cand_keys
    ]
    rejected_claims = [
        (ExtractedClaim(key=c.key, value=c.value, quote=c.quote), reason)
        for (c, reason) in rejected_cands
    ]
    for c in und_report.candidates:
        if c.status not in {"SUPPORTED", "BLOCKING_FEATURE"}:
            rejected_claims.append(
                (ExtractedClaim(key=c.key, value=c.value, quote=c.quote), c.note or c.status)
            )

    return IngestResponse(
        source_sha256=und_report.source_sha256[0] if und_report.source_sha256 else "",
        accepted_count=len(accepted_claims),
        rejected_count=len(rejected_claims),
        accepted=accepted_claims,
        rejected=rejected_claims,
        state=updated_state,
        understanding=und_report,
        readiness=und_report.readiness,
        questions=list(und_report.questions),
    )


@router.post("/sessions/{session_id}/confirm", response_model=FormulationState)
def confirm_proposed_claims(
    request: Request,
    session_id: str,
    body: ConfirmRequest,
    principal: Annotated[
        AuthPrincipal, Depends(industrial_access(IndustrialRole.PLANNER, write=True))
    ],
) -> FormulationState:
    ip = to_industrial_principal(principal)
    sessions = get_governed_sessions(request)
    try:
        state = sessions.confirm(ip, session_id, body.keys, request_id=request_id_of(request))
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    _deliver(request, ip)
    return state


@router.post("/sessions/{session_id}/assert", response_model=FormulationState)
def assert_fact(
    request: Request,
    session_id: str,
    body: AssertFactRequest,
    principal: Annotated[
        AuthPrincipal, Depends(industrial_access(IndustrialRole.PLANNER, write=True))
    ],
) -> FormulationState:
    ip = to_industrial_principal(principal)
    sessions = get_governed_sessions(request)
    try:
        state = sessions.assert_fact(
            ip, session_id, body.key, body.value, request_id=request_id_of(request)
        )
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    _deliver(request, ip)
    return state


@router.post("/sessions/{session_id}/assume", response_model=FormulationState)
def assume_default_values(
    request: Request,
    session_id: str,
    body: AssumeDefaultsRequest,
    principal: Annotated[
        AuthPrincipal, Depends(industrial_access(IndustrialRole.PLANNER, write=True))
    ],
) -> FormulationState:
    ip = to_industrial_principal(principal)
    sessions = get_governed_sessions(request)
    try:
        state = sessions.assume_defaults(
            ip, session_id, body.rationale, request_id=request_id_of(request)
        )
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    _deliver(request, ip)
    return state


@router.post("/sessions/{session_id}/retract", response_model=FormulationState)
def retract_claim(
    request: Request,
    session_id: str,
    body: RetractRequest,
    principal: Annotated[
        AuthPrincipal, Depends(industrial_access(IndustrialRole.PLANNER, write=True))
    ],
) -> FormulationState:
    ip = to_industrial_principal(principal)
    sessions = get_governed_sessions(request)
    try:
        state = sessions.retract(ip, session_id, body.seq, request_id=request_id_of(request))
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    _deliver(request, ip)
    return state


@router.post("/sessions/{session_id}/resolve", response_model=FormulationState)
def resolve_contradiction(
    request: Request,
    session_id: str,
    body: ResolveRequest,
    principal: Annotated[
        AuthPrincipal, Depends(industrial_access(IndustrialRole.PLANNER, write=True))
    ],
) -> FormulationState:
    ip = to_industrial_principal(principal)
    sessions = get_governed_sessions(request)
    try:
        state = sessions.resolve(ip, session_id, body.winner_seq, request_id=request_id_of(request))
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    _deliver(request, ip)
    return state


@router.post("/sessions/{session_id}/convert-units", response_model=FormulationState)
def convert_planning_units(
    request: Request,
    session_id: str,
    body: ConvertUnitsRequest,
    principal: Annotated[
        AuthPrincipal, Depends(industrial_access(IndustrialRole.PLANNER, write=True))
    ],
) -> FormulationState:
    ip = to_industrial_principal(principal)
    sessions = get_governed_sessions(request)
    try:
        state = sessions.convert_units(
            ip,
            session_id,
            body.slot,
            body.to_unit,
            body.rationale,
            request_id=request_id_of(request),
        )
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    _deliver(request, ip)
    return state


@router.post("/sessions/{session_id}/build", response_model=FormulationResult)
def build_formulation(
    request: Request,
    session_id: str,
    principal: Annotated[
        AuthPrincipal, Depends(industrial_access(IndustrialRole.PLANNER, write=True))
    ],
) -> FormulationResult:
    ip = to_industrial_principal(principal)
    sessions = get_governed_sessions(request)
    try:
        return sessions.build(ip, session_id)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc


@router.post("/sessions/{session_id}/decide", response_model=DecisionBrief)
def run_decision_intelligence(
    request: Request,
    response: Response,
    session_id: str,
    body: RunDecisionRequest,
    principal: Annotated[
        AuthPrincipal, Depends(industrial_access(IndustrialRole.PLANNER, write=True, cost=5))
    ],
    idempotency_key: IdempotencyKey = None,
) -> DecisionBrief:
    ip = to_industrial_principal(principal)
    sessions = get_governed_sessions(request)
    metrics = [
        MetricObjective(metric=m, direction=MetricDirection.MAXIMIZE) for m in body.pareto_metrics
    ]
    cfg = DecisionConfig(pareto_objectives=tuple(metrics)) if metrics else None
    idempotency = None if idempotency_key is None else (idempotency_key, request_digest(body))
    try:
        ip.require(IndustrialRole.PLANNER)
        sessions.state(ip, session_id)
        stored = _replayed(sessions, ip, session_id, "decide", idempotency, response)
        if stored is not None:
            _deliver(request, ip)
            return DecisionBrief.model_validate_json(stored)
        # recorded BEFORE solving: if the audit log is down, nothing runs
        _audit(request, principal, "planning.solve_requested", session_id)
        try:
            brief = sessions.run_decision(
                ip,
                session_id,
                body.scenarios,
                config=cfg,
                request_id=request_id_of(request),
                idempotency=idempotency,
            )
        except StoreError as exc:
            # a concurrent duplicate committed first: answer with what was applied
            stored = _replayed(sessions, ip, session_id, "decide", idempotency, response)
            if exc.code != "DUPLICATE_REQUEST" or stored is None:
                raise
            brief = DecisionBrief.model_validate_json(stored)
    except AuditUnavailableError:
        raise
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    _deliver(request, ip)
    return brief


@router.post("/sessions/{session_id}/decide-on", response_model=DecisionRecord)
def approve_or_reject_decision(
    request: Request,
    response: Response,
    session_id: str,
    body: DecideOnRequest,
    principal: Annotated[
        AuthPrincipal, Depends(industrial_access(IndustrialRole.APPROVER, write=True, cost=2))
    ],
    idempotency_key: IdempotencyKey = None,
) -> DecisionRecord:
    ip = to_industrial_principal(principal)
    sessions = get_governed_sessions(request)
    idempotency = None if idempotency_key is None else (idempotency_key, request_digest(body))
    try:
        ip.require(IndustrialRole.APPROVER)
        sessions.state(ip, session_id)
        stored = _replayed(sessions, ip, session_id, "decide-on", idempotency, response)
        if stored is not None:
            _deliver(request, ip)
            return DecisionRecord.model_validate_json(stored)
        acknowledged = frozenset(body.acknowledged)
        try:  # a review that must be refused is audited as refused, never as a request
            sessions.check_approval(
                ip,
                session_id,
                body.brief_sha256,
                body.verdict,
                body.scenario_id,
                acknowledged,
                body.reason,
            )
        except (DecisionError, AuthorizationError, StoreError) as exc:
            _deny_review(request, principal, session_id, exc)
            raise
        _audit(
            request,
            principal,
            "planning.review_requested",
            session_id,
            {"brief_sha256": body.brief_sha256, "verdict": body.verdict.value},
        )
        try:
            record = sessions.decide_on(
                ip,
                session_id,
                body.brief_sha256,
                body.verdict,
                body.scenario_id,
                acknowledged,
                body.reason,
                request_id=request_id_of(request),
                idempotency=idempotency,
            )
        except (DecisionError, StoreError) as exc:  # failed verification, or facts that moved
            _deny_review(request, principal, session_id, exc)
            raise
    except AuditUnavailableError:
        raise
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    _deliver(request, ip)
    return record


@router.get("/sessions/{session_id}/history", response_model=DecisionHistory)
def get_session_history(
    request: Request,
    session_id: str,
    principal: Annotated[AuthPrincipal, Depends(industrial_access(IndustrialRole.VIEWER))],
) -> DecisionHistory:
    ip = to_industrial_principal(principal)
    ip.require(IndustrialRole.VIEWER)
    sessions = get_governed_sessions(request)
    try:
        return sessions.history(session_id, ip)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc


# ---- Outcome and end-to-end workflow evidence ----


@router.post(
    "/sessions/{session_id}/outcomes",
    response_model=OutcomeRecord,
    status_code=status.HTTP_201_CREATED,
)
def report_decision_outcome(
    request: Request,
    response: Response,
    session_id: str,
    body: ReportOutcomeRequest,
    principal: Annotated[
        AuthPrincipal,
        Depends(industrial_access(IndustrialRole.PLANNER, IndustrialRole.APPROVER, write=True)),
    ],
    idempotency_key: IdempotencyKey = None,
) -> OutcomeRecord:
    ip = to_industrial_principal(principal)
    sessions = get_governed_sessions(request)
    idempotency = None if idempotency_key is None else (idempotency_key, request_digest(body))
    try:
        # authorization comes before anything else: no session lookup, replay or "allowed" audit
        # event happens for a caller who may not report an outcome
        if not ip.roles & {IndustrialRole.PLANNER, IndustrialRole.APPROVER}:
            ip.require(IndustrialRole.PLANNER)
        sessions.state(ip, session_id)
        stored = _replayed(sessions, ip, session_id, "outcome", idempotency, response)
        if stored is not None:
            _deliver(request, ip)
            return OutcomeRecord.model_validate_json(stored)
        _audit(
            request,
            principal,
            "planning.outcome_report_requested",
            session_id,
            {"decision_record_sha256": body.decision_record_sha256},
        )
        outcome = sessions.record_outcome(
            ip,
            session_id,
            decision_record_sha256=body.decision_record_sha256,
            summary=body.summary,
            observed_objective=body.observed_objective,
            data_classification=body.data_classification,
            request_id=request_id_of(request),
            idempotency=idempotency,
        )
    except AuditUnavailableError:
        raise
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    _deliver(request, ip)
    return outcome


@router.get("/sessions/{session_id}/brief", response_model=DecisionBrief)
def get_latest_brief(
    request: Request,
    session_id: str,
    principal: Annotated[AuthPrincipal, Depends(industrial_access(IndustrialRole.VIEWER))],
) -> DecisionBrief:
    ip = to_industrial_principal(principal)
    ip.require(IndustrialRole.VIEWER)
    sessions = get_governed_sessions(request)
    try:
        return sessions.latest_brief(ip, session_id)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc


@router.get("/sessions/{session_id}/workflow", response_model=WorkflowTrace)
def get_session_workflow(
    request: Request,
    session_id: str,
    principal: Annotated[AuthPrincipal, Depends(industrial_access(IndustrialRole.VIEWER, cost=2))],
) -> WorkflowTrace:
    ip = to_industrial_principal(principal)
    ip.require(IndustrialRole.VIEWER)
    sessions = get_governed_sessions(request)
    try:
        record = _stored_understanding(sessions, ip, session_id, None)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    report = None if record is None else record.report
    links = None if record is None else record.links
    if report is not None:
        _require_factory_access(ip, report.factory_id)
    understanding = WorkflowStage(
        stage="UNDERSTANDING_ONTOLOGY",
        status="NOT_RUN" if report is None else "ANALYSED",
        evidence={"note": "no free-text intake has been analysed for this session"}
        if report is None
        else {
            "factory_id": report.factory_id,
            "readiness": report.readiness.value,
            "entities": len(report.entities),
            "candidates": len(report.candidates),
            "gaps": len(report.gaps),
            "ontology_linking": "AVAILABLE" if links is not None else "NOT_AVAILABLE",
            "persistence": "stored with the session",
        },
    )
    database: Database = request.app.state.db
    database.ensure_ready()
    chain = database.run_with_retry(lambda session: verify_chain(session, principal.tenant_id))
    audit = WorkflowStage(
        stage="AUDIT",
        status="CHAIN_VALID" if chain.valid else "CHAIN_INVALID",
        evidence={"tenant_events": chain.events, "first_invalid_seq": chain.first_invalid_seq},
    )
    try:
        return sessions.trace(ip, session_id, understanding, audit)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc


@router.get("/assurance", response_model=Assurance)
def get_assurance(principal: Annotated[AuthPrincipal, Depends(industrial_access())]) -> Assurance:
    to_industrial_principal(principal)
    return Assurance()


# ---- Understanding & Terminology Endpoints ----


@router.get("/sessions/{session_id}/understanding", response_model=UnderstandingReport)
def get_session_understanding(
    request: Request,
    session_id: str,
    principal: Annotated[AuthPrincipal, Depends(industrial_access(IndustrialRole.VIEWER))],
) -> UnderstandingReport:
    ip = to_industrial_principal(principal)
    ip.require(IndustrialRole.VIEWER)
    try:
        record = _stored_understanding(get_governed_sessions(request), ip, session_id, None)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    if record is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail=f"NO_UNDERSTANDING_REPORT: No report for session {session_id}",
        )
    _require_factory_access(ip, record.factory_id)
    return record.report


@router.get("/sessions/{session_id}/clarifications", response_model=ClarificationsResponse)
def get_session_clarifications(
    request: Request,
    session_id: str,
    principal: Annotated[AuthPrincipal, Depends(industrial_access(IndustrialRole.VIEWER))],
    factory_id: str = "default-factory",
) -> ClarificationsResponse:
    ip = to_industrial_principal(principal)
    ip.require(IndustrialRole.VIEWER)
    _require_factory_access(ip, factory_id)
    sessions = get_governed_sessions(request)
    try:
        record = _stored_understanding(sessions, ip, session_id, factory_id)
        elsewhere = record is None and sessions.understanding_of(ip, session_id) is not None
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    if elsewhere:  # authorised for factory_id, but the report belongs to another factory
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail=f"NO_UNDERSTANDING_REPORT: No report for this factory in {session_id}",
        )
    return ClarificationsResponse(
        session_id=session_id,
        clarification_state=ClarificationState() if record is None else record.clarification,
        questions=[] if record is None else list(record.report.questions),
        gaps=[] if record is None else list(record.report.gaps),
    )


@router.get("/sessions/{session_id}/ontology-links", response_model=UnderstandingLinks)
def get_session_ontology_links(
    request: Request,
    session_id: str,
    principal: Annotated[AuthPrincipal, Depends(industrial_access(IndustrialRole.VIEWER))],
) -> UnderstandingLinks:
    ip = to_industrial_principal(principal)
    ip.require(IndustrialRole.VIEWER)
    try:
        record = _stored_understanding(get_governed_sessions(request), ip, session_id, None)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    if record is None or record.links is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail=f"NO_ONTOLOGY_LINKS: No ontology links found for session {session_id}",
        )
    _require_factory_access(ip, record.links.factory_id)
    return record.links


@router.get("/persistence/health")
def get_persistence_health(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(require(Permission.AUDIT_READ))],
) -> dict[str, Any]:
    """Operator view of the caller's own tenant partition (auditor or administrator only)."""
    ip = to_industrial_principal(principal)
    sessions = get_governed_sessions(request)
    try:
        report = health_report(
            request.app.state.db,
            sessions.store,
            request.app.state.settings.data_dir,
            ip.tenant_id,
        )
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    return cast(dict[str, Any], report)


@router.get("/ontology/{factory_id}/context", response_model=ContextSnapshot)
def get_ontology_context(
    request: Request,
    factory_id: str,
    principal: Annotated[AuthPrincipal, Depends(industrial_access(IndustrialRole.VIEWER))],
    roots: str = "",
    max_nodes: int = 80,
) -> ContextSnapshot:
    ip = to_industrial_principal(principal)
    ip.require(IndustrialRole.VIEWER)
    _require_factory_access(ip, factory_id)
    try:
        font = get_factory_ontology(request, ip, factory_id)
        fstate = font.view(ip)
        root_list = [r.strip() for r in roots.split(",") if r.strip()]
        if not root_list:
            root_list = list(fstate.entities.keys())[:20]
        return understanding_snapshot(fstate, font.ontology, root_list, max_nodes=max_nodes)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc


@router.get("/ontology/{factory_id}/planning-candidates", response_model=PlanningContext)
def get_ontology_planning_candidates(
    request: Request,
    factory_id: str,
    principal: Annotated[AuthPrincipal, Depends(industrial_access(IndustrialRole.PLANNER))],
    line_id: str | None = None,
    at: str | None = None,
) -> PlanningContext:
    ip = to_industrial_principal(principal)
    ip.require(IndustrialRole.PLANNER)
    _require_factory_access(ip, factory_id)
    try:
        font = get_factory_ontology(request, ip, factory_id)
        fstate = font.view(ip)
        return planning_context(fstate, font.ontology, line_id=line_id, at=at)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc


@router.get("/ontology/{factory_id}/verify", response_model=IntegrityReport)
def verify_factory_ontology(
    request: Request,
    factory_id: str,
    principal: Annotated[AuthPrincipal, Depends(industrial_access(IndustrialRole.VIEWER))],
) -> IntegrityReport:
    ip = to_industrial_principal(principal)
    ip.require(IndustrialRole.VIEWER)
    _require_factory_access(ip, factory_id)
    try:
        store = get_ontology_store(request, ip)
        evs = store.events(factory_id)
        font = get_factory_ontology(request, ip, factory_id)
        return verify_factory(factory_id, evs, font.ontology)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc


@router.get("/terminology/{factory_id}", response_model=list[TermEntry])
def list_terms(
    request: Request,
    factory_id: str,
    principal: Annotated[AuthPrincipal, Depends(industrial_access(IndustrialRole.VIEWER))],
) -> list[TermEntry]:
    ip = to_industrial_principal(principal)
    ip.require(IndustrialRole.VIEWER)
    _require_factory_access(ip, factory_id)
    store = get_terminology_store(request, ip)
    book = TerminologyBook(store, factory_id)
    try:
        return book.entries()
    except Exception as exc:
        raise _handle_domain_error(exc) from exc


@router.get("/terminology/{factory_id}/{term_id}", response_model=list[TermEntry])
def get_term_history(
    request: Request,
    factory_id: str,
    term_id: str,
    principal: Annotated[AuthPrincipal, Depends(industrial_access(IndustrialRole.VIEWER))],
) -> list[TermEntry]:
    ip = to_industrial_principal(principal)
    ip.require(IndustrialRole.VIEWER)
    _require_factory_access(ip, factory_id)
    store = get_terminology_store(request, ip)
    book = TerminologyBook(store, factory_id)
    try:
        hist = book.history(term_id)
        if not hist:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                detail=f"UNKNOWN_TERM: Term {term_id} not found",
            )
        return hist
    except Exception as exc:
        raise _handle_domain_error(exc) from exc


@router.post(
    "/terminology/{factory_id}/propose",
    response_model=TermEntry,
    status_code=status.HTTP_201_CREATED,
)
def propose_term(
    request: Request,
    factory_id: str,
    body: ProposeTermRequest,
    principal: Annotated[
        AuthPrincipal,
        Depends(
            industrial_access(
                IndustrialRole.PLANNER, IndustrialRole.TERMINOLOGY_REVIEWER, write=True
            )
        ),
    ],
) -> TermEntry:
    ip = to_industrial_principal(principal)
    _require_factory_access(ip, factory_id)
    _audit(
        request,
        principal,
        "terminology.propose_requested",
        f"{factory_id}",
        {"factory_id": factory_id},
        object_type="terminology_term",
    )
    store = get_terminology_store(request, ip)
    book = TerminologyBook(store, factory_id)
    kw: dict[str, Any] = {}
    if body.meaning:
        kw["meaning"] = body.meaning
    if body.entity_type:
        kw["entity_type"] = body.entity_type
    if body.canonical_id:
        kw["canonical_id"] = body.canonical_id
    if body.line_id:
        kw["line_id"] = body.line_id
    if body.department:
        kw["department"] = body.department
    if body.language:
        kw["language"] = body.language
    if body.dialect:
        kw["dialect"] = body.dialect
    if body.aliases:
        kw["aliases"] = tuple(body.aliases)
    if body.spelling_variants:
        kw["spelling_variants"] = tuple(body.spelling_variants)
    try:
        return book.propose(ip, body.expression, body.concept, **kw)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc


@router.post("/terminology/{factory_id}/{term_id}/confirm", response_model=TermEntry)
def confirm_term(
    request: Request,
    factory_id: str,
    term_id: str,
    body: TermNoteRequest,
    principal: Annotated[
        AuthPrincipal, Depends(industrial_access(IndustrialRole.TERMINOLOGY_REVIEWER, write=True))
    ],
) -> TermEntry:
    ip = to_industrial_principal(principal)
    _require_factory_access(ip, factory_id)
    _audit(
        request,
        principal,
        "terminology.confirm_requested",
        f"{factory_id}:{term_id}",
        {"factory_id": factory_id},
        object_type="terminology_term",
    )
    store = get_terminology_store(request, ip)
    book = TerminologyBook(store, factory_id)
    try:
        return book.confirm(ip, term_id, note=body.note)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc


@router.post("/terminology/{factory_id}/{term_id}/reject", response_model=TermEntry)
def reject_term(
    request: Request,
    factory_id: str,
    term_id: str,
    body: TermNoteRequest,
    principal: Annotated[
        AuthPrincipal, Depends(industrial_access(IndustrialRole.TERMINOLOGY_REVIEWER, write=True))
    ],
) -> TermEntry:
    ip = to_industrial_principal(principal)
    _require_factory_access(ip, factory_id)
    _audit(
        request,
        principal,
        "terminology.reject_requested",
        f"{factory_id}:{term_id}",
        {"factory_id": factory_id},
        object_type="terminology_term",
    )
    store = get_terminology_store(request, ip)
    book = TerminologyBook(store, factory_id)
    try:
        return book.reject(ip, term_id, note=body.note)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc


@router.post("/terminology/{factory_id}/{term_id}/correct", response_model=TermEntry)
def correct_term(
    request: Request,
    factory_id: str,
    term_id: str,
    body: CorrectTermRequest,
    principal: Annotated[
        AuthPrincipal, Depends(industrial_access(IndustrialRole.TERMINOLOGY_REVIEWER, write=True))
    ],
) -> TermEntry:
    ip = to_industrial_principal(principal)
    _require_factory_access(ip, factory_id)
    _audit(
        request,
        principal,
        "terminology.correct_requested",
        f"{factory_id}:{term_id}",
        {"factory_id": factory_id},
        object_type="terminology_term",
    )
    store = get_terminology_store(request, ip)
    book = TerminologyBook(store, factory_id)
    changes: dict[str, Any] = {}
    if body.meaning is not None:
        changes["meaning"] = body.meaning
    if body.concept is not None:
        changes["concept"] = body.concept
    if body.entity_type is not None:
        changes["entity_type"] = body.entity_type
    if body.canonical_id is not None:
        changes["canonical_id"] = body.canonical_id
    if body.line_id is not None:
        changes["line_id"] = body.line_id
    if body.department is not None:
        changes["department"] = body.department
    if body.aliases is not None:
        changes["aliases"] = tuple(body.aliases)
    if body.spelling_variants is not None:
        changes["spelling_variants"] = tuple(body.spelling_variants)
    try:
        return book.correct(ip, term_id, note=body.note, **changes)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc


@router.post("/terminology/{factory_id}/{term_id}/deprecate", response_model=TermEntry)
def deprecate_term(
    request: Request,
    factory_id: str,
    term_id: str,
    body: TermNoteRequest,
    principal: Annotated[
        AuthPrincipal, Depends(industrial_access(IndustrialRole.TERMINOLOGY_REVIEWER, write=True))
    ],
) -> TermEntry:
    ip = to_industrial_principal(principal)
    _require_factory_access(ip, factory_id)
    _audit(
        request,
        principal,
        "terminology.deprecate_requested",
        f"{factory_id}:{term_id}",
        {"factory_id": factory_id},
        object_type="terminology_term",
    )
    store = get_terminology_store(request, ip)
    book = TerminologyBook(store, factory_id)
    try:
        return book.deprecate(ip, term_id, note=body.note)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc


@router.post("/terminology/{factory_id}/{term_id}/rollback", response_model=TermEntry)
def rollback_term(
    request: Request,
    factory_id: str,
    term_id: str,
    body: RollbackTermRequest,
    principal: Annotated[
        AuthPrincipal, Depends(industrial_access(IndustrialRole.TERMINOLOGY_REVIEWER, write=True))
    ],
) -> TermEntry:
    ip = to_industrial_principal(principal)
    _require_factory_access(ip, factory_id)
    _audit(
        request,
        principal,
        "terminology.rollback_requested",
        f"{factory_id}:{term_id}",
        {"factory_id": factory_id},
        object_type="terminology_term",
    )
    store = get_terminology_store(request, ip)
    book = TerminologyBook(store, factory_id)
    try:
        return book.rollback(ip, term_id, to_version=body.to_version, note=body.note)
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
