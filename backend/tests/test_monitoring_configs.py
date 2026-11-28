"""Monitoring configs must only reference metrics that exist in the source (no YAML dependency)."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MON = ROOT / "deploy" / "monitoring"
SRC = ROOT / "backend" / "src" / "qorvexa"
METRIC = re.compile(r"\bqorvexa_[a-z_]+\b")
SUFFIXES = ("_bucket", "_sum", "_count")


def defined_metrics() -> set[str]:
    names: set[str] = set()
    for path in SRC.rglob("*.py"):
        names |= set(re.findall(r'"(qorvexa_[a-z_]+)"', path.read_text(encoding="utf-8")))
    return names


def _base(name: str) -> str:
    for s in SUFFIXES:
        if name.endswith(s):
            return name[: -len(s)]
    return name


def test_alert_rules_use_only_defined_metrics() -> None:
    text = (MON / "alerts.yml").read_text(encoding="utf-8")
    used = {m for m in METRIC.findall(text)}
    assert used, "alerts reference no metrics"
    known = defined_metrics()
    assert {m for m in used if m not in known and _base(m) not in known} == set()


def test_dashboard_is_valid_and_uses_only_defined_metrics() -> None:
    dash = json.loads((MON / "grafana/dashboards/connector-health.json").read_text("utf-8"))
    known = defined_metrics()
    ids = [p["id"] for p in dash["panels"]]
    assert len(ids) == len(set(ids)) and dash["uid"] == "qorvexa-connectors"
    for p in dash["panels"]:
        for t in p["targets"]:
            used = METRIC.findall(t["expr"])
            assert used and all(m in known or _base(m) in known for m in used), t["expr"]


def test_no_secrets_and_localhost_binding() -> None:
    compose = (MON / "docker-compose.monitoring.yml").read_text(encoding="utf-8")
    assert "${GRAFANA_ADMIN_PASSWORD:?" in compose  # password only from the environment
    assert 'GF_AUTH_ANONYMOUS_ENABLED: "false"' in compose
    assert all("127.0.0.1:" in ln for ln in compose.splitlines() if "ports:" in ln)
    for f in MON.rglob("*"):
        if f.is_file():
            assert not re.search(
                r"(?i)(password|token|secret)\s*[:=]\s*[\"']?[a-z0-9]{6,}",
                f.read_text("utf-8").replace("${GRAFANA_ADMIN_PASSWORD", ""),
            ), f
