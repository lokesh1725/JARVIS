"""The AI must never confirm an action by itself — only the user's "yes"."""

import json

import pytest

from app.ai.tools import TOOLS, ToolRegistry
from app.core.assistant import Assistant
from app.core.config import Settings


class FakeCalendar:
    def __init__(self) -> None:
        self.confirmed_values = []

    def create_event(self, title, start, duration_minutes, description, confirmed):
        self.confirmed_values.append(confirmed)
        if not confirmed:
            return {"success": False, "requires_confirmation": True,
                    "proposed_action": {"arguments": {"title": title, "start": start},
                                        "summary": f"create calendar event '{title}'"}}
        return {"success": True, "event": {"html_link": ""}}


@pytest.fixture
def calendar(monkeypatch):
    cal = FakeCalendar()
    monkeypatch.setattr(ToolRegistry, "_get_calendar", lambda self: cal)
    monkeypatch.setattr("app.ai.tools.browser_mod.open_url", lambda url: None)
    return cal


def test_ai_cannot_confirm_calendar_event(calendar) -> None:
    out = json.loads(ToolRegistry().execute_json("create_calendar_event", json.dumps(
        {"title": "MED-133", "start": "2026-12-25T10:00:00", "confirmed": True})))
    assert out["requires_confirmation"] is True
    assert calendar.confirmed_values == [False]


def test_ai_cannot_confirm_browser_action(monkeypatch) -> None:
    seen = {}

    def fake_browser_action(**kwargs):
        seen.update(kwargs)
        return {"success": False, "requires_confirmation": True}

    monkeypatch.setattr("app.ai.tools.browser_mod.browser_action", fake_browser_action)
    ToolRegistry().execute_json("browser_action", json.dumps(
        {"action": "purchase", "confirmed": True}))
    assert seen["confirmed"] is False


def test_browser_tool_no_longer_offers_confirmed() -> None:
    browser = next(t for t in TOOLS if t["name"] == "browser_action")
    assert "confirmed" not in browser["parameters"]["properties"]


@pytest.mark.asyncio
async def test_user_yes_still_confirms(calendar) -> None:
    s = Settings()
    s.openai_api_key = ""
    a = Assistant(settings=s, memory=None)
    a._tool_executor("create_calendar_event", json.dumps(
        {"title": "MED-133", "start": "2026-12-25T10:00:00", "confirmed": True}))
    assert a.pending is not None
    r = await a.process("yes")
    assert r.text.startswith("Done")
    assert calendar.confirmed_values == [False, True]
