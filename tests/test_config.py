"""Tests for JARVIS configuration."""

from pathlib import Path

from app.core.config import Settings, settings


def test_singleton_has_defaults() -> None:
    assert settings.assistant_name
    assert settings.timezone == "Asia/Kolkata"
    assert settings.wake_word
    assert isinstance(settings.db_path, Path)


def test_is_configured_false_without_key() -> None:
    s = Settings()
    s.openai_api_key = ""
    assert s.is_configured() is False


def test_is_configured_rejects_placeholder() -> None:
    s = Settings()
    s.openai_api_key = "your_openai_api_key_here"
    assert s.is_configured() is False


def test_is_configured_true_with_real_key() -> None:
    s = Settings()
    s.openai_api_key = "sk-test-123"
    assert s.is_configured() is True


def test_voice_languages() -> None:
    langs = settings.get_voice_languages()
    assert "en-IN" in langs
    assert "ta-IN" in langs


def test_paths_exist_after_init() -> None:
    s = Settings()
    assert s.logs_dir.exists()
    assert s.audit_log_path.name == "audit.log"
    assert s.app_log_path.name == "jarvis.log"


def test_tamil_flag_reads_new_and_legacy_env(monkeypatch) -> None:
    monkeypatch.setenv("TAMIL_ENABLED", "False")
    monkeypatch.delenv("TAMLIL_ENABLED", raising=False)
    assert Settings().tamil_enabled is False

    monkeypatch.delenv("TAMIL_ENABLED", raising=False)
    monkeypatch.setenv("TAMLIL_ENABLED", "False")
    assert Settings().tamil_enabled is False
