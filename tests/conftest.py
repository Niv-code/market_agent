import pytest

@pytest.fixture(autouse=True)
def _private_inbox(tmp_path, monkeypatch):
    """Tests never write the real message inbox (data/inbox.sqlite) and never push to a real phone."""
    from market_agent import inbox
    monkeypatch.setattr(inbox, "DB", tmp_path / "inbox.sqlite")
    monkeypatch.setattr(inbox, "VAPID_KEY", tmp_path / "vapid.pem")
    monkeypatch.setattr(inbox, "ALERTS_ONLY", tmp_path / "ALERTS_ONLY")

@pytest.fixture(autouse=True)
def _private_board(tmp_path, monkeypatch):
    """Tests never write the real agents' board (data/agents.sqlite)."""
    from market_agent import agents
    monkeypatch.setattr(agents, "DB", tmp_path / "agents.sqlite")
