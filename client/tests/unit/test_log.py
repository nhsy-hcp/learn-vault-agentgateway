import base64
import json
from types import SimpleNamespace

import pytest
from mcp.shared.exceptions import MCPError

from agent_client import client as c
from agent_client import llm
from agent_client.log import log_event


def _jwt(**claims):
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"header.{body}.signature"


@pytest.fixture
def events(monkeypatch, tmp_path):
    path = tmp_path / "agent.log"
    monkeypatch.setenv("AGENT_LOG_FILE", str(path))
    return lambda: [json.loads(line) for line in path.read_text().splitlines()]


def _call(monkeypatch, outcome):
    async def fake_call(*args, **kwargs):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(c, "agent_token", lambda agent: (_jwt(role="operator", exp=123), "vault"))
    monkeypatch.setattr(c, "call_tool", fake_call)
    return c.main(["--agent", "orders-agent", "call", "get_order", "order_id=1"])


def test_tool_call_is_logged_with_result_but_no_token(monkeypatch, events):
    ok = SimpleNamespace(is_error=False, structured_content={"result": "order 1"}, content=[])
    assert _call(monkeypatch, ok) == 0
    token, call = events()
    assert (token["event"], token["role"], token["exp"]) == ("token_exchanged", "operator", 123)
    assert token["token_source"] == "vault"
    assert (call["event"], call["agent"], call["tool"]) == (
        "tool_called",
        "orders-agent",
        "get_order",
    )
    assert call["arguments"] == {"order_id": 1}
    assert call["session"] == token["session"]
    assert "signature" not in json.dumps([token, call])
    assert call["result"] == "order 1"


def test_refused_tool_is_logged(monkeypatch, events):
    assert _call(monkeypatch, MCPError(code=-32602, message="unknown resource")) == 2
    assert events()[-1]["event"] == "tool_refused"
    assert events()[-1]["error"] == "unknown resource"


@pytest.mark.parametrize("command", [["list"], ["call", "whoami"]])
def test_crash_is_logged_and_still_raised(monkeypatch, events, command):
    async def unreachable(*args, **kwargs):
        raise ExceptionGroup("task group", [ConnectionError("gateway down")])

    monkeypatch.setattr(c, "agent_token", lambda agent: (_jwt(role="reader"), "vault"))
    monkeypatch.setattr(c, "list_tools", unreachable)
    monkeypatch.setattr(c, "call_tool", unreachable)
    with pytest.raises(ExceptionGroup):
        c.main(command)
    assert events()[-1]["event"] == "call_failed"
    assert events()[-1]["error"] == "ConnectionError: gateway down"


def test_llm_reply_is_logged(monkeypatch, events):
    reply = {
        "model": "claude-haiku-5-5",
        "stop_reason": "end_turn",
        "text": "Hello",
        "usage": {"input_tokens": 1, "output_tokens": 2},
    }
    monkeypatch.setattr(llm, "agent_token", lambda agent: (_jwt(role="llm"), "vault"))
    monkeypatch.setattr(llm, "ask", lambda *args: reply)
    assert llm.main(["hi"]) == 0
    assert events()[-1]["event"] == "llm_replied"
    assert events()[-1]["usage"] == reply["usage"]
    assert events()[-1]["text"] == "Hello"


def test_no_log_without_the_variable_and_no_failure_if_unwritable(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("AGENT_LOG_FILE", raising=False)
    log_event("x")
    monkeypatch.setenv("AGENT_LOG_FILE", str(tmp_path / "missing" / "agent.log"))
    log_event("x")
    assert capsys.readouterr().out == ""
    assert list(tmp_path.iterdir()) == []
