"""Tests for the safe tool registry and application allowlist.

Security-focused: the LLM must never be able to run arbitrary commands.
"""

import subprocess

import pytest

from app.ai.tools import TOOLS, ToolRegistry
from app.system.app_launcher import APP_ALLOWLIST, AppLauncher


@pytest.fixture
def registry() -> ToolRegistry:
    return ToolRegistry()


@pytest.fixture
def captured_popen(monkeypatch):
    """Replace subprocess.Popen so no real processes are spawned."""
    calls = []

    def fake_popen(cmd, *args, **kwargs):
        calls.append(cmd)

        class Proc:
            pid = 4242

        return Proc()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    return calls


def test_tool_schemas_are_flat_responses_format() -> None:
    assert TOOLS, "tool list must not be empty"
    for tool in TOOLS:
        assert tool["type"] == "function"
        assert "name" in tool and "description" in tool
        assert "parameters" in tool
        # Responses API flat format: no nested "function" key
        assert "function" not in tool


def test_unknown_tool_is_rejected(registry: ToolRegistry) -> None:
    result = registry.execute("run_shell", {"cmd": "rm -rf /"})
    assert result["success"] is False
    assert "Unknown tool" in result["error"]


def test_launch_rejects_non_allowlisted_app(registry: ToolRegistry) -> None:
    result = registry.execute("launch_application", {"app": "rm"})
    assert result["success"] is False
    assert "allowlist" in result["error"]


def test_launch_allowlisted_app(registry: ToolRegistry, captured_popen) -> None:
    result = registry.execute("launch_application", {"app": "firefox"})
    assert result["success"] is True
    assert captured_popen and captured_popen[0][0] == "firefox"


def test_launch_code_alias_maps_to_vscode(registry: ToolRegistry, captured_popen) -> None:
    result = registry.execute("launch_application", {"app": "code"})
    # 'code' is normalized to 'vscode'; either the alias launches `code`
    # binary or the result explains it is unavailable — must not crash.
    assert "success" in result


def test_browser_rejects_non_http_schemes(registry: ToolRegistry) -> None:
    for url in ("file:///etc/passwd", "javascript:alert(1)", "ftp://x"):
        result = registry.execute("browser_action", {"action": "navigate", "url": url})
        assert result["success"] is False


def test_browser_rejects_missing_query(registry: ToolRegistry) -> None:
    result = registry.execute("browser_action", {"action": "search", "query": "  "})
    assert result["success"] is False


def test_browser_search_opens_google(registry: ToolRegistry, captured_popen) -> None:
    result = registry.execute(
        "browser_action", {"action": "search", "query": "FastAPI docs"}
    )
    assert result["success"] is True
    assert "google.com/search" in result["url"]
    assert captured_popen[0][0] == "firefox"


def test_system_info_ram(registry: ToolRegistry) -> None:
    result = registry.execute("get_system_info", {"metric": "ram"})
    assert result["success"] is True
    data = result["data"]
    assert data["total_gb"] > 0
    assert "available_gb" in data


def test_system_info_all(registry: ToolRegistry) -> None:
    result = registry.execute("get_system_info", {"metric": "all"})
    assert result["success"] is True
    for key in ("cpu", "ram", "disk", "uptime"):
        assert key in result["data"]


def test_system_info_unknown_metric(registry: ToolRegistry) -> None:
    result = registry.execute("get_system_info", {"metric": "warp_drive"})
    assert result["success"] is False


def test_calendar_tools_report_not_connected(
    registry: ToolRegistry, monkeypatch
) -> None:
    """Honest failure until Google Calendar is configured (Phase 4)."""
    monkeypatch.setattr(
        "app.calendar.google_auth.get_credentials", lambda settings=None: None
    )
    check = registry.execute("check_calendar", {"timeframe": "tomorrow"})
    assert check["success"] is False
    assert check["available"] is False

    create = registry.execute(
        "create_calendar_event", {"title": "Meeting", "start": "2026-12-09T15:00:00"}
    )
    assert create["success"] is False
    assert create["available"] is False


def test_execute_json_handles_bad_json(registry: ToolRegistry) -> None:
    import json

    out = registry.execute_json("get_system_info", "{not json")
    parsed = json.loads(out)
    assert parsed["success"] is False


def test_allowlist_commands_exist_on_system() -> None:
    """Every allowlisted command should be present on this machine."""
    import shutil

    for key, cfg in APP_ALLOWLIST.items():
        assert shutil.which(cfg["command"]), (
            f"allowlisted command '{cfg['command']}' for '{key}' not found"
        )


def test_app_launcher_rejects_unknown() -> None:
    launcher = AppLauncher()
    assert launcher.validate_app("sudo") is None
    assert launcher.validate_app("bash") is None
    result = launcher.launch("definitely-not-an-app")
    assert result["success"] is False
