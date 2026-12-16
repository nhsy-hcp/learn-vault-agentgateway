"""One JSON line per step for `kubectl logs`.

The agent pods idle and the CLIs run through `kubectl exec`, whose output goes to the caller and not to
the pod's log. The pods therefore set AGENT_LOG_FILE=/proc/1/fd/1, the stdout of the pod's main process.
Without the variable (on the laptop) nothing is logged. The lines include tool results and Claude's replies
(lab data); never log tokens.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from typing import Any

from agent_client.mint import decode_claims


def log_event(event: str, **fields: Any) -> None:
    """Append one JSON line to AGENT_LOG_FILE; a log that cannot be written never fails the call."""
    path = os.environ.get("AGENT_LOG_FILE")
    if not path:
        return
    time = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    try:
        with open(path, "a") as out:
            out.write(json.dumps({"time": time, "event": event} | fields) + "\n")
    except OSError:
        pass


def log_token(token: str, source: str, **fields: Any) -> None:
    """Log the role, expiry and source (sidecar "file" or "vault" exchange) of the JWT, never the token."""
    try:
        claims = decode_claims(token)
    except (ValueError, IndexError):
        claims = {}
    log_event(
        "token_exchanged",
        **fields,
        role=claims.get("role"),
        exp=claims.get("exp"),
        token_source=source,
    )
