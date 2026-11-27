import pytest

from agent_client.session import session_id


def test_new_session_per_run(monkeypatch):
    monkeypatch.delenv("AGENT_SESSION_ID", raising=False)
    first, second = session_id(), session_id()
    assert first != second
    assert len(first) >= 8


def test_session_from_environment(monkeypatch):
    monkeypatch.setenv("AGENT_SESSION_ID", "demo-session-01")
    assert session_id() == "demo-session-01"


@pytest.mark.parametrize("bad", ["short", "has space here", "semi;colon-12345"])
def test_invalid_session_rejected(monkeypatch, bad):
    # agentgateway ignores ids it cannot detect; fail loudly instead of silently losing the session
    monkeypatch.setenv("AGENT_SESSION_ID", bad)
    with pytest.raises(SystemExit):
        session_id()
