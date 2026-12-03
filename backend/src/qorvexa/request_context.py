"""The request-id convention shared by the API layer and authentication.

The API middleware (``qorvexa.api.security``) gives every HTTP request an id and stores it on the
request state; code that records audit events or log lines reads it back with ``request_id_of``.
The writer (``api``) and the readers (``api``, ``auth``) depend on this one convention, so it lives
here instead of in either of them. This module must stay a leaf: it imports no other ``qorvexa``
module (enforced by the ``request-context-leaf`` rule in ``tools/architecture_rules.toml``).
"""

from __future__ import annotations

from typing import Any, Final

REQUEST_ID_STATE_KEY: Final = "request_id"
"""Key under which the request id is stored in the ASGI scope state."""

NO_REQUEST_ID: Final = "-"
"""Returned when a request has no id (for example in code paths outside the middleware)."""


def request_id_of(request: Any) -> str:
    """The id the middleware assigned to ``request`` (``"-"`` when there is none)."""
    return str(getattr(request.state, REQUEST_ID_STATE_KEY, NO_REQUEST_ID))
