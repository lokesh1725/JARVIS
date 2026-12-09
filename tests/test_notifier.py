"""Tests for notifications and the reminder notifier."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.notifier import ReminderNotifier, notify


def test_notify_returns_false_without_send(monkeypatch) -> None:
    monkeypatch.setattr("app.core.notifier.shutil_which", lambda cmd: None)
    assert notify("title", "body") is False


def test_notify_calls_notify_send(monkeypatch) -> None:
    calls = []

    def fake_popen(cmd, **kw):
        calls.append(cmd)

        class P:
            pid = 1

        return P()

    monkeypatch.setattr("subprocess.Popen", fake_popen)
    monkeypatch.setattr("app.core.notifier.shutil_which", lambda cmd: "/usr/bin/notify-send")
    assert notify("JARVIS", "hello", urgency="low") is True
    assert calls[0][0] == "notify-send"
    assert "JARVIS" in calls[0]


def _due_in(minutes: int) -> str:
    tz = ZoneInfo("Asia/Kolkata")
    return (datetime.now(tz) + timedelta(minutes=minutes)).isoformat()


def test_notifier_fires_for_due_reminder(monkeypatch) -> None:
    sent = []
    monkeypatch.setattr("app.core.notifier.notify",
                        lambda t, b, urgency="normal": sent.append(t) or True)
    reminders = [{"id": 1, "title": "MED-133", "datetime": _due_in(2)}]
    n = ReminderNotifier(get_reminders=lambda: reminders, lead_minutes=5)
    assert n.check_once() == 1
    assert sent and "MED-133" in sent[0]
    # second pass dedupes
    assert n.check_once() == 0


def test_notifier_ignores_far_future(monkeypatch) -> None:
    sent = []
    monkeypatch.setattr("app.core.notifier.notify",
                        lambda t, b, urgency="normal": sent.append(t) or True)
    reminders = [{"id": 2, "title": "Later", "datetime": _due_in(180)}]
    n = ReminderNotifier(get_reminders=lambda: reminders, lead_minutes=5)
    assert n.check_once() == 0
    assert sent == []


def test_notifier_handles_bad_datetime(monkeypatch) -> None:
    monkeypatch.setattr("app.core.notifier.notify",
                        lambda t, b, urgency="normal": True)
    reminders = [{"id": 3, "title": "Bad", "datetime": "not-a-date"}]
    n = ReminderNotifier(get_reminders=lambda: reminders)
    assert n.check_once() == 0


def test_notifier_handles_fetch_error(monkeypatch) -> None:
    def boom():
        raise RuntimeError("db gone")

    n = ReminderNotifier(get_reminders=boom)
    assert n.check_once() == 0
