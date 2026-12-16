from types import SimpleNamespace

import pytest

from agent_client import client as c


def _run(monkeypatch, argv):
    seen = {}
    monkeypatch.setattr(c, "agent_token", lambda agent: ("jwt", "vault"))

    async def fake_list(token, mode, session, url=None):
        seen["list"] = url or c.gateway_url()
        return "2026-07-28", []

    async def fake_call(token, name, arguments, mode, session, url=None):
        seen["call"] = url or c.gateway_url()
        seen["session"] = session
        return SimpleNamespace(is_error=False, structured_content={"result": {}}, content=[])

    monkeypatch.setattr(c, "list_tools", fake_list)
    monkeypatch.setattr(c, "call_tool", fake_call)
    assert c.main(argv) == 0
    return seen


def test_gateway_url_from_environment(monkeypatch):
    monkeypatch.setenv("MCP_GATEWAY_URL", "http://agentgateway.gateway:13000/")
    assert _run(monkeypatch, ["list"])["list"] == "http://agentgateway.gateway:13000/orders/mcp"
    assert (
        _run(monkeypatch, ["call", "whoami"])["call"]
        == "http://agentgateway.gateway:13000/orders/mcp"
    )


def test_gateway_url_default_is_the_laptop_mapping(monkeypatch):
    monkeypatch.delenv("MCP_GATEWAY_URL", raising=False)
    assert c.gateway_url() == "http://localhost:13000/orders/mcp"


def test_gateway_url_tolerates_an_endpoint_in_the_base(monkeypatch):
    monkeypatch.setenv("MCP_GATEWAY_URL", "http://gw:13000/mcp")
    assert c.gateway_url("terraform") == "http://gw:13000/terraform/mcp"
    monkeypatch.setenv("MCP_GATEWAY_URL", "http://gw:13000/orders/mcp/")
    assert c.gateway_url() == "http://gw:13000/orders/mcp"


def test_server_picks_the_endpoint(monkeypatch):
    monkeypatch.delenv("MCP_GATEWAY_URL", raising=False)
    monkeypatch.delenv("MCP_SERVER", raising=False)
    base = "http://localhost:13000"
    assert _run(monkeypatch, ["--server", "terraform", "list"])["list"] == base + "/terraform/mcp"
    assert _run(monkeypatch, ["--server", "playground", "list"])["list"] == base + "/mcp"
    monkeypatch.setenv("MCP_SERVER", "terraform")
    assert _run(monkeypatch, ["call", "whoami"])["call"] == base + "/terraform/mcp"


def test_unknown_server_is_refused(monkeypatch):
    with pytest.raises(ValueError):
        c.gateway_url("billing")
    with pytest.raises(SystemExit):
        c.main(["--server", "billing", "list"])


def test_call_sends_the_session(monkeypatch):
    monkeypatch.setenv("AGENT_SESSION_ID", "unit-session-1")
    assert _run(monkeypatch, ["call", "whoami"])["session"] == "unit-session-1"
