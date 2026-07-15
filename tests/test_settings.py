import pytest

from jupyter_mcp.settings import Settings


def test_settings_load_without_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOTEBOOK_PATH", "analysis.ipynb")
    monkeypatch.setenv("EXECUTION_TIMEOUT_SECONDS", "12.5")

    settings = Settings.from_env()

    assert settings.notebook_path == "analysis.ipynb"
    assert settings.execution_timeout == 12.5


def test_rejects_non_positive_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXECUTION_TIMEOUT_SECONDS", "0")

    with pytest.raises(ValueError, match="greater than zero"):
        Settings.from_env()
