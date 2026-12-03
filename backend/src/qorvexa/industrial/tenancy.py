"""Per-tenant storage partitioning.

Every tenant gets its own SQLite file next to the base database, so no query can reach another
tenant's rows, whatever identifiers it is given. The file name carries a hash of the tenant id:
the id can never influence the path (no traversal) and ids differing only in letter case cannot
collide on a case-insensitive filesystem.

The base file itself is the *unscoped* partition used by library callers that have no tenant. An
authenticated request always has a tenant, so rows in the base file are invisible to the API.
"""

from __future__ import annotations

import hashlib
from pathlib import Path


def tenant_database(base: str | Path, tenant_id: str) -> Path:
    if not tenant_id.strip():
        raise ValueError("tenant id is required to select a tenant partition")
    digest = hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()[:32]
    path = Path(base)
    return path.with_name(f"{path.stem}.tenant-{digest}{path.suffix}")
