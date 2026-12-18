import pytest as _pytest


@_pytest.fixture(autouse=True)
def _no_real_embedding_model(monkeypatch):
    """Tests never download or run the real embedding model (tests that need vectors pass a fake)."""
    monkeypatch.setenv("SHIKUM_SEMANTIC", "0")


@_pytest.fixture(autouse=True)
def _isolated_settings(monkeypatch, tmp_path):
    """Each test gets its own config file and attachment folder, and never touches a real keyring.

    Sending is set to confirm_each here so the existing submit tests exercise the send path;
    tests for the safe default (drafts_only) unset it.
    """
    monkeypatch.setenv("SHIKUM_CONFIG_FILE", str(tmp_path / "cfg" / "config.json"))
    monkeypatch.setenv("SHIKUM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    # legacy ./.shikum_state etc. in the working directory would otherwise be shared by tests
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHIKUM_ATTACHMENT_DIR", str(tmp_path))
    monkeypatch.setenv("SHIKUM_SEND_POLICY", "confirm_each")
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")
    for key in ("SHIKUM_OTP_MODE", "SHIKUM_AUTO_SUBMIT", "SHIKUM_CREDENTIAL_STORE"):
        monkeypatch.delenv(key, raising=False)
