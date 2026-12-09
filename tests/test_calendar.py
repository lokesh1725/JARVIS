"""Tests for Google Calendar manager (Google API fully mocked)."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.calendar.calendar_manager import (
    CalendarManager,
    _parse_start,
    _timeframe_window,
)
from app.core.config import Settings


def make_settings() -> Settings:
    s = Settings()
    s.google_client_id = "cid"
    s.google_client_secret = "csecret"
    return s


def test_timeframe_windows() -> None:
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Asia/Kolkata")
    for tf in ("today", "tomorrow", "this_week", "next_week"):
        start, end = _timeframe_window(tf, tz)
        assert start < end


def test_parse_naive_gets_configured_tz() -> None:
    from zoneinfo import ZoneInfo

    dt = _parse_start("2026-12-09T10:00:00", ZoneInfo("Asia/Kolkata"))
    assert dt.tzinfo is not None
    assert dt.hour == 10


def test_parse_iso_with_offset() -> None:
    dt = _parse_start("2026-12-09T10:00:00+05:30", None) if False else _parse_start(
        "2026-12-09T10:00:00+05:30",
        __import__("zoneinfo").ZoneInfo("Asia/Kolkata"),
    )
    assert dt.hour == 10


def test_not_configured_without_creds() -> None:
    s = Settings()
    s.google_client_id = ""
    s.google_client_secret = ""
    assert CalendarManager(s).is_configured() is False


def test_not_configured_without_token(tmp_path) -> None:
    s = make_settings()
    s.db_path = tmp_path / "x.db"  # token would live next to db
    assert CalendarManager(s).is_configured() is False


def test_unconfirmed_create_never_touches_api() -> None:
    """Confirmation gate: no Google call may happen before user says yes."""
    cm = CalendarManager(make_settings())

    def boom():
        raise AssertionError("API service must not be created before confirmation")

    cm._get_service = boom
    result = cm.create_event(
        "MED-133 review", "2026-12-09T10:00:00", duration_minutes=45, confirmed=False
    )
    assert result["success"] is False
    assert result["requires_confirmation"] is True
    args = result["proposed_action"]["arguments"]
    assert args["title"] == "MED-133 review"
    assert args["duration_minutes"] == 45
    assert "MED-133" in result["proposed_action"]["summary"]


def test_confirmed_create_returns_api_result() -> None:
    cm = CalendarManager(make_settings())
    service = MagicMock()
    service.events.return_value.insert.return_value.execute.return_value = {
        "id": "evt123",
        "summary": "MED-133 review",
        "start": {"dateTime": "2026-12-09T10:00:00+05:30"},
        "end": {"dateTime": "2026-12-09T10:45:00+05:30"},
        "htmlLink": "https://calendar.google.com/x",
    }
    cm._get_service = lambda: service

    result = cm.create_event(
        "MED-133 review", "2026-12-09T10:00:00", duration_minutes=45, confirmed=True
    )
    assert result["success"] is True
    assert result["event"]["id"] == "evt123"
    service.events.return_value.insert.assert_called_once()


def test_confirmed_create_reports_api_failure_honestly() -> None:
    cm = CalendarManager(make_settings())
    service = MagicMock()
    service.events.return_value.insert.return_value.execute.side_effect = RuntimeError("quota")
    cm._get_service = lambda: service

    result = cm.create_event("X", "2026-12-09T10:00:00", confirmed=True)
    assert result["success"] is False
    assert "quota" in result["error"]


def test_create_rejects_bad_date() -> None:
    cm = CalendarManager(make_settings())
    result = cm.create_event("X", "not-a-date", confirmed=True)
    assert result["success"] is False


def test_create_requires_title_and_start() -> None:
    cm = CalendarManager(make_settings())
    assert cm.create_event("", "2026-12-09T10:00:00")["success"] is False
    assert cm.create_event("X", "")["success"] is False


def test_list_events_formats_response() -> None:
    cm = CalendarManager(make_settings())
    service = MagicMock()
    service.events.return_value.list.return_value.execute.return_value = {
        "items": [
            {
                "id": "e1",
                "summary": "Standup",
                "start": {"dateTime": "2026-12-08T09:30:00+05:30"},
                "end": {"dateTime": "2026-12-08T09:45:00+05:30"},
                "description": "daily",
            }
        ]
    }
    cm._get_service = lambda: service

    result = cm.list_events("today")
    assert result["success"] is True
    assert result["count"] == 1
    assert result["events"][0]["title"] == "Standup"
    assert result["events"][0]["start"] == "2026-12-08T09:30:00+05:30"


def test_list_events_maps_api_error() -> None:
    cm = CalendarManager(make_settings())
    cm._get_service = lambda: (_ for _ in ()).throw(RuntimeError("offline"))
    result = cm.list_events("tomorrow")
    assert result["success"] is False
    assert "offline" in result["error"]


def test_tools_calendar_still_honest_when_unconfigured(monkeypatch) -> None:
    """Registry must keep reporting 'not connected' until setup is done."""
    from app.ai.tools import ToolRegistry

    monkeypatch.setattr(
        "app.calendar.google_auth.get_credentials", lambda settings=None: None
    )
    reg = ToolRegistry()
    result = reg.execute("check_calendar", {"timeframe": "tomorrow"})
    assert result["success"] is False
    assert result.get("available") is False
