import time
import urllib.request

import pytest

from .store import Pair, Store


@pytest.fixture
def store(monkeypatch, tmp_path):
    """The invented store in place of the network, a clock that only moves when the client
    sleeps, and a real database in a temporary folder."""
    fake = Store(
        [Pair(1, "Lentes de Sol - Zurvo Black Olive"), Pair(2, "Lentes de sol - Brio Red")]
    )
    monkeypatch.setattr(urllib.request, "urlopen", fake.urlopen)
    monkeypatch.setattr(time, "sleep", fake.sleep)
    monkeypatch.setattr(time, "monotonic", lambda: fake.now)
    monkeypatch.setenv("MELLER_DB", str(tmp_path / "meller.db"))
    monkeypatch.delenv("MELLER_AGENT_PROFILE", raising=False)
    return fake
