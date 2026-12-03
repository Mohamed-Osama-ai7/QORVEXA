"""FastAPI application factory.

Safety boundary: FactoryMind is advisory and read-only toward industrial systems. The API must
never expose routes that write to PLCs, change setpoints or actuate equipment; this is enforced
by ``tests/test_safety_boundary.py``. Every route except ``/api/v1/health`` requires a valid
access token and an explicit permission (deny by default); ``tests/test_auth_routes.py`` checks it.
"""

import logging
import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel

from qorvexa import __version__
from qorvexa.api.anomaly import router as anomaly_router
from qorvexa.api.assets import router as assets_router
from qorvexa.api.connectors import router as connectors_router
from qorvexa.api.copilot import router as copilot_router
from qorvexa.api.incidents import router as incidents_router
from qorvexa.api.industrial import router as industrial_router
from qorvexa.api.knowledge import router as knowledge_router
from qorvexa.api.ml_models import router as ml_router
from qorvexa.api.optimization import router as optimization_router
from qorvexa.api.persistence_support import recover_outboxes
from qorvexa.api.security import SecurityMiddleware, SlidingWindowLimiter
from qorvexa.api.twin import router as twin_router
from qorvexa.auth.tokens import TokenVerifier
from qorvexa.config import Settings, get_settings
from qorvexa.db.audit import AuditUnavailableError
from qorvexa.db.session import Database
from qorvexa.industrial.governance.authz import AuthorizationError
from qorvexa.industrial.production_planning.acceptance import load_policies

log = logging.getLogger("qorvexa")


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str
    environment: str
    operating_mode: Literal["advisory-read-only"]
    auth: Literal["configured", "not_configured"]


def _operation_id(route: APIRoute) -> str:
    # Stable, readable operation IDs (e.g. "health") give clean generated client names.
    return route.name


def _build_verifier(settings: Settings) -> TokenVerifier | None:
    if not settings.auth_configured:
        log.warning("authentication is not configured: every protected route will answer 401")
        return None
    try:
        return TokenVerifier(settings)
    except Exception:  # unreadable JWKS file, malformed keys, ...: fail closed
        log.exception("token verifier could not be initialised: protected routes answer 401")
        return None


def _sanitize_json(value: Any) -> Any:
    """Replace non-finite floats so validation errors serialize to 422 cleanly instead of 500."""
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, dict):
        return {k: _sanitize_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_json(v) for v in value]
    if isinstance(value, tuple):
        return [_sanitize_json(v) for v in value]
    return value


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    production = settings.environment == "production"

    @asynccontextmanager
    async def lifespan(running: FastAPI) -> AsyncIterator[None]:
        if settings.data_dir.is_dir():  # deliver what a previous process left pending
            try:
                await run_in_threadpool(
                    recover_outboxes,
                    running.state.db,
                    settings.data_dir,
                    settings.sqlite_busy_timeout_ms,
                )
            except Exception:  # never blocks startup; pending events stay visible in health
                log.exception("outbox recovery failed")
        try:
            yield
        finally:
            pool = running.state.solver_pool
            if pool is not None:  # no orphan solver processes after shutdown
                running.state.solver_pool = None
                running.state.governed_sessions = None
                await run_in_threadpool(pool.shutdown, drain=True, timeout=10.0)

    app = FastAPI(
        lifespan=lifespan,
        title="FactoryMind CDT API",
        version=__version__,
        description="Evidence-grounded, uncertainty-aware decision support. Advisory only.",
        generate_unique_id_function=_operation_id,
        # interactive documentation and the schema are not served in production
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
    )
    app.state.settings = settings
    app.state.verifier = _build_verifier(settings)
    app.state.db = Database(
        settings.sqlalchemy_url, busy_timeout_ms=settings.sqlite_busy_timeout_ms
    )
    app.state.limiter = SlidingWindowLimiter()
    app.state.governed_sessions = None
    app.state.solver_pool = None
    # unusable or conflicting policies stop the application at startup, never at the first request
    policy_dir = settings.business_tolerance_policy_dir
    app.state.business_policies = {} if policy_dir is None else load_policies(policy_dir)
    app.state.require_business_policy = (
        production or bool(app.state.business_policies)
        if settings.require_business_policy is None
        else settings.require_business_policy
    )
    app.state.terminology_store = None
    app.state.understanding_sessions = {}
    app.add_middleware(SecurityMiddleware, max_body_bytes=settings.max_body_bytes)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        safe_errors = _sanitize_json(
            jsonable_encoder(exc.errors(), custom_encoder={Exception: str})
        )
        return JSONResponse(status_code=422, content={"detail": safe_errors})

    @app.exception_handler(AuthorizationError)
    async def authorization_denied(_: Request, exc: AuthorizationError) -> JSONResponse:
        # a role check outside a route's own error handling is a denial, never a server error
        return JSONResponse({"detail": str(exc)}, status_code=403)

    @app.exception_handler(AuditUnavailableError)
    async def audit_unavailable(_: Request, exc: AuditUnavailableError) -> JSONResponse:
        # a state change whose audit event cannot be recorded is rolled back, never applied
        app.state.db.note_audit_failure()
        log.critical("AUDIT FAILURE: state change refused (audit log unavailable)", exc_info=exc)
        return JSONResponse(
            {"detail": "Audit log temporarily unavailable; the request was not applied"},
            status_code=503,
            headers={"Retry-After": "1"},
        )

    @app.get("/api/v1/health", response_model=HealthResponse, tags=["system"])
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            version=__version__,
            environment=settings.environment,
            operating_mode="advisory-read-only",
            auth="configured" if app.state.verifier is not None else "not_configured",
        )

    app.include_router(anomaly_router)
    app.include_router(assets_router)
    app.include_router(connectors_router)
    app.include_router(copilot_router)
    app.include_router(incidents_router)
    app.include_router(industrial_router)
    app.include_router(knowledge_router)
    app.include_router(ml_router)
    app.include_router(optimization_router)
    app.include_router(twin_router)
    return app


app = create_app()
