import pytest

from wcl_coach import talents


@pytest.fixture(autouse=True)
def no_talent_download(monkeypatch):
    """Tests stay offline: no talent trees unless a test brings its own."""
    monkeypatch.setattr(talents, "load", lambda log=None: None)
