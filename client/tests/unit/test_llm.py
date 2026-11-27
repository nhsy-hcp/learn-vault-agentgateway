import json

import anthropic
import httpx2
import pytest

from agent_client import llm

REPLY = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "model": "claude-haiku-5-5",
    "content": [{"type": "text", "text": "Hello from Haiku."}],
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "usage": {"input_tokens": 12, "output_tokens": 5},
}


def _client(handler, token="vault-jwt", session=None):
    http = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler))
    return llm.make_client(token, url="http://gateway/anthropic", session=session, http_client=http)


def test_ask_sends_only_the_vault_jwt(monkeypatch):
    # A real key in the environment (e.g. from .env on the laptop) must never leave the agent
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-be-sent")
    seen = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json=REPLY)

    with _client(handler) as client:
        out = llm.ask(client, "hi")

    (req,) = seen
    assert req.url.path == "/anthropic/v1/messages"
    assert req.headers["authorization"] == "Bearer vault-jwt"
    assert "x-api-key" not in req.headers
    body = json.loads(req.content)
    assert body["model"] == "claude-haiku-5-5"
    assert body["messages"] == [{"role": "user", "content": "hi"}]
    assert out == {
        "model": "claude-haiku-5-5",
        "stop_reason": "end_turn",
        "text": "Hello from Haiku.",
        "usage": {"input_tokens": 12, "output_tokens": 5},
    }


def test_gateway_denial_is_a_permission_error():
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(403, text="authorization failed")

    with _client(handler) as client, pytest.raises(anthropic.PermissionDeniedError):
        llm.ask(client, "hi")


def test_main_reports_denial(monkeypatch, capsys):
    monkeypatch.setattr(llm, "mint", lambda agent: "jwt")

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(403, text="authorization failed")

    real = llm.make_client
    monkeypatch.setattr(
        llm,
        "make_client",
        lambda token, session=None: real(
            token,
            session=session,
            url="http://gateway/anthropic",
            http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
        ),
    )
    assert llm.main(["--agent", "orders-agent", "hi"]) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["agent"] == "orders-agent"
    assert out["status"] == 403


def test_ask_sends_the_session_header():
    seen = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json=REPLY)

    with _client(handler, session="run-1234abcd") as client:
        llm.ask(client, "hi")
    assert seen[0].headers["x-agent-session-id"] == "run-1234abcd"
