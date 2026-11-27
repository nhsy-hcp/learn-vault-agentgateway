"""Agent session id: one per CLI run, sent on every request so the gateway can group them.

agentgateway detects any `x-<vendor>-session-id` header (8+ characters of [A-Za-z0-9_-]) as the request's
agent session and records it with each request in its request log, which the AI ops dashboard groups by.
Set AGENT_SESSION_ID to continue a session across runs.
"""

from __future__ import annotations

import os
import re
import uuid

SESSION_HEADER = "x-agent-session-id"
_VALID = re.compile(r"^[A-Za-z0-9_-]{8,128}$")


def session_id() -> str:
    """AGENT_SESSION_ID if it is a valid session id, otherwise a new random one."""
    configured = os.environ.get("AGENT_SESSION_ID", "")
    if configured and not _VALID.match(configured):
        raise SystemExit("AGENT_SESSION_ID must be 8-128 characters of letters, digits, '-' or '_'")
    return configured or str(uuid.uuid4())
