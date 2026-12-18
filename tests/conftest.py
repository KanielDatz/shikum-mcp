
import pytest as _pytest


@_pytest.fixture(autouse=True)
def _no_real_embedding_model(monkeypatch):
    """Tests never download or run the real embedding model (tests that need vectors pass a fake)."""
    monkeypatch.setenv("SHIKUM_SEMANTIC", "0")
