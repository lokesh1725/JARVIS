"""Tests for the morning briefing (no Google calls, no AI calls)."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.ai.openai_client import AIResult
from app.api.main import create_app
from app.core import briefing as b
from app.core.assistant import Assistant
from app.core.config import Settings
from app.core.intent_handler import IntentHandler
from app.memory.memory_manager import MemoryManager

IST = ZoneInfo("Asia/Kolkata")
THU_8AM = datetime(2026, 12, 24, 8, 0, tzinfo=IST)  # a Thursday

HEALTHY = dict(ram={"percent_used": 40}, disk={"percent_used": 50},
               battery={"percent": 90, "power_plugged": True})
CAL_TWO = {"success": True, "events": [
    {"title": "Standup", "start": "2026-12-24T10:00:00+05:30"},
    {"title": "MED-133 review", "start": "2026-12-24T15:00:00+05:30"},
]}


# ------------------------------------------------------------ triggers

@pytest.mark.parametrize("text", [
    "good morning", "Good morning Jarvis!", "morning briefing", "brief me",
    "what's my day?", "daily briefing", "காலை வணக்கம்", "kaalai vanakkam",
])
def test_briefing_triggers(text) -> None:
    assert IntentHandler().classify_intent(text) == ("briefing", {"action": "briefing"})


@pytest.mark.parametrize("text", [
    "good morning, can you open youtube",
    "morning walk is good",
    "what is my day rate",
])
def test_other_sentences_are_not_briefings(text) -> None:
    assert IntentHandler().classify_intent(text)[0] != "briefing"


# ------------------------------------------------------------ builder

@pytest.mark.parametrize("hour,word", [(7, "Good morning"), (13, "Good afternoon"),
                                       (19, "Good evening")])
def test_greeting_follows_the_clock(hour, word) -> None:
    now = THU_8AM.replace(hour=hour)
    assert b.build_briefing(now)["text"].startswith(f"{word}! It's Thursday, 24 December.")


def test_full_briefing_text() -> None:
    out = b.build_briefing(
        THU_8AM, calendar=CAL_TWO,
        reminders=[{"title": "call Ravi", "datetime": "2026-12-24T18:00:00"}],
        facts=["I go to the gym on Thursdays", "my manager is Ravi"], **HEALTHY)
    assert out["text"] == (
        "Good morning! It's Thursday, 24 December. "
        "You have 2 events today: Standup at 10:00, MED-133 review at 15:00. "
        "1 reminder today: call Ravi. "
        "Your system looks healthy. "
        "Today: I go to the gym on Thursdays.")


def test_calendar_not_connected_and_error() -> None:
    off = b.build_briefing(THU_8AM, calendar={"success": False, "available": False})
    assert "Your calendar isn't connected yet." in off["text"]
    err = b.build_briefing(THU_8AM, calendar={"success": False, "error": "boom"})
    assert "I couldn't reach your calendar." in err["text"]
    assert "I couldn't reach your calendar." in b.build_briefing(THU_8AM)["text"]


def test_calendar_free_one_event_all_day_and_many() -> None:
    free = b.build_briefing(THU_8AM, calendar={"success": True, "events": []})
    assert "Your calendar is free today." in free["text"]
    one = b.build_briefing(THU_8AM, calendar={"success": True, "events": [
        {"title": "Holiday", "start": "2026-12-24"}]})
    assert "You have 1 event today: Holiday (all day)." in one["text"]
    many = b.build_briefing(THU_8AM, calendar={"success": True, "events": [
        {"title": f"E{i}", "start": "2026-12-24T09:00:00+05:30"} for i in range(7)]})
    assert "You have 7 events today" in many["text"] and "and 2 more." in many["text"]


def test_health_warnings_only_when_needed() -> None:
    assert b.health_warnings(**HEALTHY) == []
    warn = b.health_warnings(ram={"percent_used": 85}, disk={"percent_used": 95},
                             battery={"percent": 15, "power_plugged": False})
    assert warn == ["Battery is at 15% and not charging. Plug in soon.",
                    "Your disk is 95% full.",
                    "Memory is high: 85% of RAM in use."]
    # low battery while charging is fine; no battery (desktop) is fine
    assert b.health_warnings(None, None, {"percent": 10, "power_plugged": True}) == []
    assert b.health_warnings(None, None, None) == []


def test_reminders_today_and_overdue_only() -> None:
    reminders = [
        {"title": "today", "datetime": "2026-12-24T18:00:00"},
        {"title": "overdue", "datetime": "2026-12-20T09:00:00"},
        {"title": "tomorrow", "datetime": "2026-12-25T09:00:00"},
        {"title": "done", "datetime": "2026-12-24T09:00:00", "completed": 1},
    ]
    assert b.reminders_due_today(reminders, THU_8AM) == ["today", "overdue"]


def test_facts_for_today_match_weekday_or_every_day() -> None:
    facts = ["I go to the gym on Thursdays", "standup every day at 10",
             "I play cricket on Sundays", "my manager is Ravi", "I walk daily"]
    assert b.facts_for_today(facts, THU_8AM) == [
        "I go to the gym on Thursdays", "standup every day at 10", "I walk daily"]


# ------------------------------------------------------------ collect

class FakeTools:
    def __init__(self, result=None, fail=False):
        self.result, self.fail, self.calls = result, fail, []

    def execute(self, name, args):
        self.calls.append((name, args))
        if self.fail:
            raise RuntimeError("down")
        return self.result


class FakeMonitor:
    def get_ram_info(self):
        return {"percent_used": 40}

    def get_disk_info(self):
        raise RuntimeError("disk read failed")

    def get_battery_info(self):
        return None


def test_collect_uses_calendar_tool_and_survives_failures(tmp_path) -> None:
    memory = MemoryManager(str(tmp_path / "b.db"))
    memory.add_fact("I go to the gym on Thursdays")
    tools = FakeTools(CAL_TWO)
    out = b.collect_briefing(tools, memory, FakeMonitor(), now=THU_8AM)
    assert tools.calls == [("check_calendar", {"timeframe": "today"})]
    assert "Standup at 10:00" in out["text"]
    assert "Today: I go to the gym on Thursdays." in out["text"]

    broken = b.collect_briefing(FakeTools(fail=True), None, FakeMonitor(), now=THU_8AM)
    assert "I couldn't reach your calendar." in broken["text"]
    memory.close()


# ------------------------------------------------------------ assistant + API

class CountingAI:
    def __init__(self):
        self.calls = 0

    async def generate_response(self, *a, **k):
        self.calls += 1
        return AIResult(text="ai")


@pytest.mark.asyncio
async def test_assistant_briefing_makes_no_ai_call(tmp_path, monkeypatch) -> None:
    s = Settings()
    s.openai_api_key = ""
    ai = CountingAI()
    a = Assistant(settings=s, memory=None, ai_client=ai)
    monkeypatch.setattr(a.tools, "execute",
                        lambda name, args: {"success": False, "available": False})
    r = await a.process("good morning")
    assert r.intent == "briefing"
    assert "Your calendar isn't connected yet." in r.text
    assert set(r.entities["sections"]) == {"greeting", "calendar", "reminders",
                                           "todos", "health", "facts"}
    assert ai.calls == 0


def test_briefing_api(tmp_path, monkeypatch) -> None:
    from app.ai.tools import ToolRegistry

    monkeypatch.setattr(ToolRegistry, "_h_check_calendar",
                        lambda self, args: {"success": True, "events": []})

    class FakeAssistant:
        async def process(self, text):
            raise AssertionError("not used")

    memory = MemoryManager(str(tmp_path / "api.db"))
    with TestClient(create_app(assistant=FakeAssistant(), memory=memory)) as c:
        body = c.get("/api/briefing").json()
    memory.close()
    assert "Your calendar is free today." in body["text"]
    assert body["sections"]["calendar"] == "Your calendar is free today."


def test_briefing_mentions_todos() -> None:
    out = b.build_briefing(THU_8AM, calendar={"success": True, "events": []},
                           todos=["buy milk", "call amma", "pay rent", "fix bike"],
                           **HEALTHY)
    assert ("You have 4 things on your to-do list: buy milk, call amma, "
            "pay rent, and 1 more.") in out["text"]
    one = b.build_briefing(THU_8AM, todos=["buy milk"])
    assert "You have 1 thing on your to-do list: buy milk." in one["text"]
    assert "to-do" not in b.build_briefing(THU_8AM)["text"]
