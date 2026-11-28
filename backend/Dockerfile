# QORVEXA backend image (API only; read-only, advisory service).
# Build from the repo root:   docker build -f backend/Dockerfile backend -t qorvexa-backend:dev
# NOTE: needs a uv.lock that resolves on Linux (see docs/qorvexa/DIGITAL_TWIN_SIMULATION.md, "Build blocker").

FROM python:3.12-slim-bookworm AS builder
COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first (cache-friendly): only manifests.
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

FROM python:3.12-slim-bookworm AS runtime
RUN groupadd --gid 10001 qorvexa \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin qorvexa \
    && mkdir -p /data /artifacts && chown qorvexa:qorvexa /data /artifacts
COPY --from=builder /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    QORVEXA_ENVIRONMENT=production \
    QORVEXA_DATA_DIR=/data \
    QORVEXA_ARTIFACTS_DIR=/artifacts
# No secrets are baked in: OIDC settings, DB URL etc. are passed at run time via the environment.
USER qorvexa
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3).status == 200 else 1)"]
CMD ["uvicorn", "qorvexa.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
