import pytest

import vault


@pytest.fixture(autouse=True)
def history_key(monkeypatch):
    """Tests never open the desktop's real key store."""
    monkeypatch.setattr(vault, "_from_store", lambda _prompt: b"k" * 32)
    monkeypatch.setattr(vault, "_key", None)
    monkeypatch.setattr(vault, "_asked", 0.0)
