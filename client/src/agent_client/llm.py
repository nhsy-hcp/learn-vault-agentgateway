"""Ask Claude Haiku through agentgateway's LLM route, authenticated only by the agent's Vault JWT.

The agent never holds an Anthropic API key: it sends its 15-minute Vault JWT as `Authorization:
Bearer`, the gateway checks it (role=llm), removes it and adds the key from a gateway-only Secret.

Examples:
    agent-llm --agent llm-agent "Say hello in one sentence."
    agent-llm --agent orders-agent "hi"     # refused by the gateway: 403
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from typing import Any

import anthropic
import httpx

from agent_client.log import log_event, log_token
from agent_client.mint import agent_token
from agent_client.session import SESSION_HEADER, session_id

DEFAULT_BASE_URL = "http://127.0.0.1:13000"  # agentgateway (k3d maps it to the laptop)
DEFAULT_MODEL = "claude-haiku-5-5"


def base_url() -> str:
    return os.environ.get("ANTHROPIC_BASE_URL", DEFAULT_BASE_URL)


def make_client(
    token: str, url: str | None = None, session: str | None = None, **kwargs: Any
) -> anthropic.Anthropic:
    """An Anthropic client that authenticates with the Vault JWT only (and sends the session id).

    Passing `auth_token` explicitly stops the SDK reading ANTHROPIC_API_KEY or any other credential
    from the environment, so a real key on the laptop is never sent to the gateway.
    """
    headers = {SESSION_HEADER: session} if session else None
    return anthropic.Anthropic(
        base_url=url or base_url(),
        auth_token=token,
        max_retries=0,
        timeout=60,
        default_headers=headers,
        **kwargs,
    )


def ask(client: anthropic.Anthropic, prompt: str, model: str = DEFAULT_MODEL) -> dict[str, Any]:
    """Send one user message; return the reply text, model, stop reason and token usage."""
    response = client.messages.create(
        model=model,
        max_tokens=1024,
        messages=[{"role": "user", "content": prompt}],
    )
    text = "".join(block.text for block in response.content if block.type == "text")
    return {
        "model": response.model,
        "stop_reason": response.stop_reason,
        "text": text,
        "usage": {
            "input_tokens": response.usage.input_tokens,
            "output_tokens": response.usage.output_tokens,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--agent", default=os.environ.get("AGENT", "llm-agent"))
    parser.add_argument(
        "--model", default=DEFAULT_MODEL, help="the gateway serves claude-haiku-5-5 only"
    )
    parser.add_argument("prompt", nargs="+")
    args = parser.parse_args(argv)
    session = session_id()
    who = {"agent": args.agent, "session": session}
    out: dict[str, Any] = dict(who)

    try:
        token, source = agent_token(args.agent)
    except (FileNotFoundError, subprocess.CalledProcessError, httpx.HTTPError) as exc:
        print(json.dumps(out | {"error": f"token exchange failed: {exc}"}))
        log_event("token_exchange_failed", **who, error=str(exc))
        return 3
    log_token(token, source, **who)

    try:
        with make_client(token, session=session) as client:
            out |= ask(client, " ".join(args.prompt), args.model)
    except anthropic.APIStatusError as exc:
        # 401: no or invalid JWT, 403: role is not llm (both from the gateway); others from upstream
        print(json.dumps(out | {"status": exc.status_code, "error": exc.message}))
        log_event("llm_refused", **who, model=args.model, status=exc.status_code, error=exc.message)
        return 2
    except anthropic.APIConnectionError as exc:
        print(json.dumps(out | {"error": f"gateway unreachable: {exc}"}))
        log_event("llm_unreachable", **who, model=args.model, error=str(exc))
        return 2
    print(json.dumps(out))
    log_event("llm_replied", **out)
    return 1 if out["stop_reason"] == "refusal" else 0


if __name__ == "__main__":
    sys.exit(main())
