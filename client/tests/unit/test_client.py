from types import SimpleNamespace

from agent_client import client as c


def _run(monkeypatch, argv):
    seen = {}
    monkeypatch.setattr(c, "mint", lambda agent: "jwt")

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
    monkeypatch.setenv("MCP_GATEWAY_URL", "http://agentgateway.gateway:13000/mcp")
    assert _run(monkeypatch, ["list"])["list"] == "http://agentgateway.gateway:13000/mcp"
    assert _run(monkeypatch, ["call", "whoami"])["call"] == "http://agentgateway.gateway:13000/mcp"


def test_gateway_url_default_is_the_laptop_mapping(monkeypatch):
    monkeypatch.delenv("MCP_GATEWAY_URL", raising=False)
    assert c.gateway_url() == "http://localhost:13000/mcp"


def test_call_sends_the_session(monkeypatch):
    monkeypatch.setenv("AGENT_SESSION_ID", "unit-session-1")
    assert _run(monkeypatch, ["call", "whoami"])["session"] == "unit-session-1"
