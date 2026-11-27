from types import SimpleNamespace

from agent_client import client as c


def _run(monkeypatch, argv):
    seen = {}
    monkeypatch.setattr(c, "mint", lambda agent: "jwt")

    async def fake_list(token, mode, session, url):
        seen["list"] = url
        return "2026-07-28", []

    async def fake_call(token, name, arguments, mode, session, url=None):
        seen["call"] = url

        return SimpleNamespace(is_error=False, structured_content={"result": {}}, content=[])

    monkeypatch.setattr(c, "list_tools", fake_list)
    monkeypatch.setattr(c, "call_tool", fake_call)
    assert c.main(argv) == 0
    return seen


def test_standalone_gateway_used_for_list_and_call(monkeypatch):
    # Regression: `--gateway standalone call` used to fall back to the controller gateway
    monkeypatch.setenv("STANDALONE_MCP_URL", "http://standalone/mcp")
    monkeypatch.setenv("MCP_GATEWAY_URL", "http://controller/mcp")
    assert _run(monkeypatch, ["--gateway", "standalone", "list"])["list"] == "http://standalone/mcp"
    assert _run(monkeypatch, ["--gateway", "standalone", "call", "whoami"])["call"] == (
        "http://standalone/mcp"
    )


def test_controller_gateway_is_the_default(monkeypatch):
    monkeypatch.setenv("MCP_GATEWAY_URL", "http://controller/mcp")
    assert _run(monkeypatch, ["call", "whoami"])["call"] == "http://controller/mcp"
