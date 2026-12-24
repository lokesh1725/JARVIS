"""Tests for proactive alerts (fake battery, disk, clock and calendar)."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.core.config import Settings
from app.core.notifier import SystemAlertWatcher

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 24, 9, 50, tzinfo=IST)


class FakeMonitor:
    def __init__(self, battery=None, disk=None):
        self.battery = battery
        self.disk = disk or {"percent_used": 50, "free_gb": 100}

    def get_battery_info(self):
        return self.battery

    def get_disk_info(self):
        return self.disk


class Popups:
    def __init__(self):
        self.calls = []

    def __call__(self, title, body, urgency="normal"):
        self.calls.append((title, body, urgency))
        return True


def make(monitor, events=None, **kw):
    popups = Popups()
    get_events = (lambda: events) if events is not None else None
    w = SystemAlertWatcher(monitor, get_events=get_events, notify_fn=popups, **kw)
    return w, popups


# ------------------------------------------------------------ battery

def test_low_battery_alerts_once_then_critical_once() -> None:
    m = FakeMonitor(battery={"percent": 18, "power_plugged": False})
    w, popups = make(m)
    assert w.check_once(NOW) == 1
    assert popups.calls[-1] == ("Battery low", "Battery at 18%. Plug in soon.", "normal")
    assert w.check_once(NOW) == 0  # no spam
    m.battery = {"percent": 9, "power_plugged": False}
    assert w.check_once(NOW) == 1
    assert popups.calls[-1] == ("Battery critical", "Battery at 9%. Plug in now.",
                                "critical")
    assert w.check_once(NOW) == 0


def test_battery_alert_again_only_after_charging() -> None:
    m = FakeMonitor(battery={"percent": 15, "power_plugged": False})
    w, popups = make(m)
    w.check_once(NOW)
    m.battery = {"percent": 16, "power_plugged": True}   # plugged in
    assert w.check_once(NOW) == 0
    m.battery = {"percent": 15, "power_plugged": False}  # unplugged again
    assert w.check_once(NOW) == 1
    assert len(popups.calls) == 2


def test_no_battery_alert_when_fine_charging_or_desktop() -> None:
    for battery in ({"percent": 80, "power_plugged": False},
                    {"percent": 5, "power_plugged": True},
                    None):
        w, popups = make(FakeMonitor(battery=battery))
        assert w.check_once(NOW) == 0 and popups.calls == []


# ------------------------------------------------------------ disk

def test_disk_full_alerts_once_per_day() -> None:
    w, popups = make(FakeMonitor(disk={"percent_used": 94, "free_gb": 12}))
    assert w.check_once(NOW) == 1
    assert popups.calls[-1][:2] == ("Disk almost full", "Your disk is 94% full (12 GB free).")
    assert w.check_once(NOW + timedelta(hours=3)) == 0
    assert w.check_once(NOW + timedelta(days=1)) == 1


def test_disk_fine_no_alert() -> None:
    w, popups = make(FakeMonitor(disk={"percent_used": 70}))
    assert w.check_once(NOW) == 0


# ------------------------------------------------------------ meetings

EVENTS = {"success": True, "events": [
    {"id": "a", "title": "Standup", "start": "2026-12-24T10:00:00+05:30"},
    {"id": "b", "title": "Lunch", "start": "2026-12-24T13:00:00+05:30"},
    {"id": "c", "title": "Holiday", "start": "2026-12-24"},
]}


def test_meeting_in_10_minutes_alerts_once() -> None:
    w, popups = make(FakeMonitor(), events=EVENTS)
    assert w.check_once(NOW) == 1  # 09:50 → Standup at 10:00
    assert popups.calls[-1][:2] == ("Meeting in 10 minutes", "Standup at 10:00")
    assert w.check_once(NOW + timedelta(minutes=5)) == 0  # already told


def test_far_past_and_all_day_events_no_alert() -> None:
    w, popups = make(FakeMonitor(), events=EVENTS)
    assert w.check_once(NOW - timedelta(minutes=30)) == 0   # 09:20: too early
    w2, _ = make(FakeMonitor(), events=EVENTS)
    assert w2.check_once(NOW + timedelta(minutes=20)) == 0  # 10:10: started


def test_one_minute_wording() -> None:
    w, popups = make(FakeMonitor(), events=EVENTS)
    w.check_once(NOW + timedelta(minutes=9))
    assert popups.calls[-1][0] == "Meeting in 1 minute"


def test_calendar_fetched_at_most_every_5_minutes() -> None:
    calls = []

    def get_events():
        calls.append(1)
        return EVENTS

    w = SystemAlertWatcher(FakeMonitor(), get_events=get_events, notify_fn=Popups())
    for _ in range(5):
        w.check_once(NOW - timedelta(hours=1))
    assert len(calls) == 1


def test_calendar_not_connected_or_failing_is_safe() -> None:
    w, popups = make(FakeMonitor(), events={"success": False, "available": False})
    assert w.check_once(NOW) == 0

    def boom():
        raise RuntimeError("network down")

    w2 = SystemAlertWatcher(FakeMonitor(), get_events=boom, notify_fn=Popups())
    assert w2.check_once(NOW) == 0


def test_failed_popup_is_not_counted() -> None:
    w = SystemAlertWatcher(FakeMonitor(disk={"percent_used": 95}),
                           notify_fn=lambda *a, **k: False)
    assert w.check_once(NOW) == 0


# ------------------------------------------------------------ lifecycle

def test_start_and_stop_thread() -> None:
    w, _ = make(FakeMonitor(), interval_seconds=3600)
    w.start()
    assert w.running is True
    w.stop()
    assert w.running is False


def test_setting_and_test_default(monkeypatch) -> None:
    assert Settings().alerts_enabled is False  # conftest turns pop-ups off
    monkeypatch.setenv("ALERTS_ENABLED", "True")
    assert Settings().alerts_enabled is True
