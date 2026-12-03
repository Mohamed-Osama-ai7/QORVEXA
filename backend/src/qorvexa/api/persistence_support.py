"""API-side persistence wiring: audit delivery from the outbox, durable understanding records,
idempotent requests and the persistence health report."""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from qorvexa.db.audit import record_delivered_event, verify_chain
from qorvexa.db.session import Database
from qorvexa.industrial.governance.store import SqliteStore
from qorvexa.industrial.migration.legacy import status as legacy_status
from qorvexa.persistence import outbox
from qorvexa.persistence.backup import read_status as read_backup_status
from qorvexa.persistence.schema import versions
from qorvexa.persistence.sqlite import contention, integrity_errors

log = logging.getLogger("qorvexa.api.persistence")

GOVERNANCE_DB = "industrial_governance.db"


def request_digest(body: BaseModel) -> str:
    canonical = json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def deliver_audit(database: Database, store: SqliteStore) -> tuple[int, int]:
    """Move one partition's pending events into the audit chain. Never raises: the change the
    events describe is already committed, so a delivery problem must not turn into a failure
    response. Undelivered events stay pending and are retried."""

    def deliver(event: outbox.OutboxEvent) -> None:
        database.run_with_retry(
            lambda session: record_delivered_event(session, event.event_id, event.payload)
        )

    try:
        database.ensure_ready()
        sent, failed = outbox.deliver_pending(
            store.path, deliver, busy_timeout_ms=store.busy_timeout_ms
        )
    except Exception:
        database.note_audit_failure()
        log.exception("audit delivery could not run; events remain pending")
        return 0, 1
    if failed:
        database.note_audit_failure()
        log.critical("AUDIT DELIVERY FAILURE: applied changes await their audit events")
    return sent, failed


def recover_outboxes(database: Database, data_dir: Path, busy_timeout_ms: int) -> tuple[int, int]:
    """At startup: deliver whatever a previous process committed but did not deliver."""
    sent = failed = 0
    base = Path(GOVERNANCE_DB)
    for path in sorted(data_dir.glob(f"{base.stem}*{base.suffix}")):
        try:
            store = SqliteStore(path, busy_timeout_ms=busy_timeout_ms)
        except Exception:
            log.exception("persistence store cannot be opened database=%s", path.name)
            failed += 1
            continue
        done, bad = deliver_audit(database, store)
        sent, failed = sent + done, failed + bad
    if sent or failed:
        log.info("outbox recovery delivered=%d failed_partitions=%d", sent, failed)
    return sent, failed


def health_report(database: Database, store: SqliteStore, data_dir: Path, tenant_id: str) -> Any:
    """One tenant's persistence health plus process-wide counters. No business data."""
    problems: list[str] = []
    partition = store.scoped(tenant_id)
    integrity = integrity_errors(partition.path)
    if integrity:
        problems.append("governance_integrity")
    queue = outbox.status(partition.path, busy_timeout_ms=partition.busy_timeout_ms)
    if queue.failing:
        problems.append("outbox_delivery_failing")
    database.ensure_ready()
    chain = database.run_with_retry(lambda session: verify_chain(session, tenant_id))
    if not chain.valid:
        problems.append("audit_chain_invalid")
    backup = read_backup_status(data_dir)
    if backup is None:
        problems.append("no_backup_recorded")
    legacy = legacy_status(data_dir)
    if legacy["legacy_data_present"] and not legacy["runs"]:
        problems.append("legacy_data_not_migrated")
    locks = contention.snapshot()
    # lock counters are history since the process started: reported below, not a current fault
    return {
        "status": "ok" if not problems else "degraded",
        "problems": problems,
        "governance": {"schema": versions(partition.path), "integrity_errors": len(integrity)},
        "outbox": {
            "pending": queue.pending,
            "failing": queue.failing,
            "oldest_pending_at": queue.oldest_pending_at,
            "delivered": queue.delivered,
        },
        "audit_chain": {"valid": chain.valid, "events": chain.events},
        "audit_failures_since_start": database.audit_failures,
        "locks_since_start": {
            "transactions": locks.transactions,
            "slow_waits": locks.slow_lock_waits,
            "timeouts": locks.busy_failures,
            "max_wait_seconds": round(locks.max_lock_wait_seconds, 3),
        },
        "last_backup": backup,
        # presence and run states only: legacy rows belong to no known tenant
        "legacy_migration": {
            "legacy_data_present": legacy["legacy_data_present"],
            "runs": [
                {"status": r["status"], "finished_at": r["finished_at"]} for r in legacy["runs"]
            ],
        },
    }
