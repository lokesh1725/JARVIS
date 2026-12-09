"""Tests for logging + audit trail setup."""

import app.core.logging_config as lc


def test_setup_logging_creates_files(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(lc, "_configured", False)
    lc.setup_logging(tmp_path)

    assert (tmp_path / "jarvis.log").exists()
    assert (tmp_path / "audit.log").exists()


def test_audit_action_writes_to_audit_log(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(lc, "_configured", False)
    lc.setup_logging(tmp_path)

    lc.audit_action("launch_application", 'app="firefox"', success=True)
    lc.audit_action("launch_application", 'app="rm"', success=False)

    content = (tmp_path / "audit.log").read_text(encoding="utf-8")
    assert "[OK] launch_application" in content
    assert "[FAILED] launch_application" in content


def test_setup_logging_idempotent() -> None:
    # Second call must be a no-op, not raise
    lc.setup_logging(lc.Path("/tmp") if hasattr(lc, "Path") else None)
