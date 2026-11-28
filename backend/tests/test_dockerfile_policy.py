"""Static policy checks for the backend Dockerfile (no Docker needed)."""

from __future__ import annotations

import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
DOCKERFILE = (BACKEND / "Dockerfile").read_text(encoding="utf-8")
IGNORE = (BACKEND / ".dockerignore").read_text(encoding="utf-8").split()


def test_runs_as_non_root() -> None:
    users = re.findall(r"^USER\s+(\S+)", DOCKERFILE, flags=re.M)
    assert users and users[-1] not in {"root", "0"}


def test_images_and_tools_are_pinned() -> None:
    for ref in re.findall(r"^(?:FROM|COPY --from=)\s*(\S+)", DOCKERFILE, flags=re.M):
        if ref in {"builder", "runtime"}:
            continue
        assert ":" in ref and not ref.endswith(":latest"), ref


def test_lockfile_is_enforced_and_no_secrets_baked_in() -> None:
    assert "uv sync --locked" in DOCKERFILE
    assert not re.search(
        r"(?i)^(?:ENV|ARG)\s+\S*(SECRET|TOKEN|PASSWORD|KEY)\S*\s*=", DOCKERFILE, re.M
    )
    assert not re.search(r"COPY\s+.*\.env", DOCKERFILE)
    assert {".env", ".env.*", "*.sqlite3"} <= set(IGNORE)


def test_has_healthcheck_on_existing_route() -> None:
    assert "HEALTHCHECK" in DOCKERFILE and "/api/v1/health" in DOCKERFILE
    app = (BACKEND / "src/qorvexa/api/app.py").read_text(encoding="utf-8")
    assert '"/api/v1/health"' in app
