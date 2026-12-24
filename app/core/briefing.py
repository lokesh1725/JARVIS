"""JARVIS morning briefing — "good morning" → a short spoken summary of the day.

Built only from local data plus the existing Google Calendar tool, so it
costs no Gemini calls. Two parts:

- build_briefing(): pure text builder (no I/O) — easy to test
- collect_briefing(): gathers calendar, reminders, to-dos, system health
  and saved facts, then calls build_briefing()
"""

import logging
import re
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

MAX_EVENTS = 5
MAX_FACTS = 3
BATTERY_LOW = 20      # % and not charging
DISK_FULL = 90        # % used
RAM_HIGH = 80         # % used


def greeting_for(now: datetime) -> str:
    if now.hour < 12:
        return "Good morning"
    if now.hour < 17:
        return "Good afternoon"
    return "Good evening"


def _event_time(start: str) -> str:
    """'2026-12-24T10:00:00+05:30' → '10:00'; a bare date → 'all day'."""
    if not start or "T" not in start:
        return "all day"
    try:
        return datetime.fromisoformat(start).strftime("%H:%M")
    except ValueError:
        return start


def _event_label(event: Dict[str, Any]) -> str:
    title = event.get("title") or "(no title)"
    when = _event_time(str(event.get("start") or ""))
    return f"{title} (all day)" if when == "all day" else f"{title} at {when}"


def _calendar_part(calendar: Optional[Dict[str, Any]]) -> str:
    if not calendar:
        return "I couldn't reach your calendar."
    if not calendar.get("success"):
        if calendar.get("available") is False:
            return "Your calendar isn't connected yet."
        return "I couldn't reach your calendar."
    events = calendar.get("events") or []
    if not events:
        return "Your calendar is free today."
    shown = ", ".join(_event_label(e) for e in events[:MAX_EVENTS])
    word = "event" if len(events) == 1 else "events"
    extra = len(events) - MAX_EVENTS
    more = f", and {extra} more" if extra > 0 else ""
    return f"You have {len(events)} {word} today: {shown}{more}."


def reminders_due_today(reminders: List[Dict[str, Any]], now: datetime) -> List[str]:
    """Open reminders due today or already overdue."""
    today = now.date().isoformat()
    due = []
    for r in reminders or []:
        when = str(r.get("datetime") or "")[:10]
        if when and when <= today and not r.get("completed"):
            due.append(str(r.get("title") or "").strip())
    return [t for t in due if t]


def _reminder_part(titles: List[str]) -> str:
    if not titles:
        return ""
    word = "reminder" if len(titles) == 1 else "reminders"
    return f"{len(titles)} {word} today: {', '.join(titles[:MAX_EVENTS])}."


def _todo_part(todos: List[str]) -> str:
    if not todos:
        return ""
    word = "thing" if len(todos) == 1 else "things"
    names = ", ".join(todos[:MAX_FACTS])
    extra = len(todos) - MAX_FACTS
    more = f", and {extra} more" if extra > 0 else ""
    return f"You have {len(todos)} {word} on your to-do list: {names}{more}."


def health_warnings(ram: Optional[Dict[str, Any]], disk: Optional[Dict[str, Any]],
                    battery: Optional[Dict[str, Any]]) -> List[str]:
    """Only the problems — an empty list means the system is healthy."""
    warnings = []
    if battery and battery.get("percent") is not None:
        pct = int(round(float(battery["percent"])))
        if pct < BATTERY_LOW and not battery.get("power_plugged"):
            warnings.append(f"Battery is at {pct}% and not charging. Plug in soon.")
    if disk and float(disk.get("percent_used") or 0) > DISK_FULL:
        warnings.append(
            f"Your disk is {int(round(float(disk['percent_used'])))}% full.")
    if ram and float(ram.get("percent_used") or 0) > RAM_HIGH:
        warnings.append(
            f"Memory is high: {int(round(float(ram['percent_used'])))}% of RAM in use.")
    return warnings


def facts_for_today(facts: List[str], now: datetime) -> List[str]:
    """Saved facts that mention today's weekday or 'every day'."""
    day = now.strftime("%A").lower()          # "thursday" also matches "thursdays"
    pattern = re.compile(rf"\b({day}s?|every\s?day|daily)\b", re.IGNORECASE)
    return [f for f in facts if pattern.search(f)][:MAX_FACTS]


def build_briefing(now: datetime, calendar: Optional[Dict[str, Any]] = None,
                   reminders: Optional[List[Dict[str, Any]]] = None,
                   ram: Optional[Dict[str, Any]] = None,
                   disk: Optional[Dict[str, Any]] = None,
                   battery: Optional[Dict[str, Any]] = None,
                   facts: Optional[List[str]] = None,
                   todos: Optional[List[str]] = None) -> Dict[str, Any]:
    """Return {"text": spoken briefing, "sections": {...}} for the UI/API."""
    date = f"{now.strftime('%A')}, {now.day} {now.strftime('%B')}"
    sections: Dict[str, Any] = {
        "greeting": f"{greeting_for(now)}! It's {date}.",
        "calendar": _calendar_part(calendar),
        "reminders": _reminder_part(reminders_due_today(reminders or [], now)),
        "todos": _todo_part(todos or []),
        "health": health_warnings(ram, disk, battery),
        "facts": facts_for_today(facts or [], now),
    }
    parts = [sections["greeting"], sections["calendar"]]
    if sections["reminders"]:
        parts.append(sections["reminders"])
    if sections["todos"]:
        parts.append(sections["todos"])
    parts.extend(sections["health"] or ["Your system looks healthy."])
    if sections["facts"]:
        parts.append("Today: " + "; ".join(sections["facts"]) + ".")
    return {"text": " ".join(p for p in parts if p), "sections": sections}


def collect_briefing(tools: Any, memory: Any, monitor: Any,
                     timezone: str = "Asia/Kolkata",
                     now: Optional[datetime] = None) -> Dict[str, Any]:
    """Gather today's data and build the briefing. Each source may fail
    on its own; the briefing then says so instead of crashing."""
    if now is None:
        try:
            now = datetime.now(ZoneInfo(timezone))
        except Exception:
            now = datetime.now()

    calendar = None
    try:  # via the tool registry → also written to the audit log
        calendar = tools.execute("check_calendar", {"timeframe": "today"})
    except Exception:
        logger.debug("Briefing: calendar failed", exc_info=True)

    reminders: List[Dict[str, Any]] = []
    facts: List[str] = []
    todos: List[str] = []
    if memory is not None:
        try:
            todos = [t["text"] for t in memory.list_todos()]
        except Exception:
            logger.debug("Briefing: to-dos failed", exc_info=True)
        try:
            reminders = memory.get_upcoming_reminders(limit=50)
        except Exception:
            logger.debug("Briefing: reminders failed", exc_info=True)
        try:
            facts = [f["fact"] for f in memory.list_facts()]
        except Exception:
            logger.debug("Briefing: facts failed", exc_info=True)

    def safe(fn):
        try:
            return fn()
        except Exception:
            logger.debug("Briefing: system stat failed", exc_info=True)
            return None

    return build_briefing(
        now, calendar=calendar, reminders=reminders,
        ram=safe(monitor.get_ram_info), disk=safe(monitor.get_disk_info),
        battery=safe(monitor.get_battery_info), facts=facts, todos=todos)
