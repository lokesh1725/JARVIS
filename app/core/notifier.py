"""JARVIS desktop notifications.

Sends Ubuntu notifications via `notify-send` (MATE/GNOME compatible)
and runs the reminder-due checker thread.
"""

import logging
import subprocess
import threading
import time
from typing import Any, Callable, Dict, Optional, Set

logger = logging.getLogger(__name__)

APP_NAME = "JARVIS"


def notify(title: str, body: str = "", urgency: str = "normal") -> bool:
    """Send a desktop notification (list args, no shell).

    Args:
        title: Notification title.
        body: Notification body text.
        urgency: low | normal | critical.

    Returns:
        True if notify-send ran successfully.
    """
    if not shutil_which("notify-send"):
        logger.debug("notify-send not available")
        return False
    try:
        subprocess.Popen(
            [
                "notify-send",
                "--app-name", APP_NAME,
                "--urgency", urgency,
                "--icon", "dialog-information",
                title,
                body,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except Exception as exc:
        logger.warning("notify-send failed: %s", exc)
        return False


def shutil_which(cmd: str) -> Optional[str]:
    import shutil

    return shutil.which(cmd)


class ReminderNotifier:
    """Background thread that fires desktop notifications for due reminders."""

    def __init__(
        self,
        get_reminders: Callable[[], list],
        mark_seen: Optional[Callable[[int], None]] = None,
        interval_seconds: int = 60,
        lead_minutes: int = 5,
    ) -> None:
        """
        Args:
            get_reminders: Callable returning upcoming reminder dicts
                (must include id, title, datetime fields).
            mark_seen: Optional callback after a reminder was notified.
            interval_seconds: How often to check.
            lead_minutes: Notify this many minutes before due time.
        """
        self.get_reminders = get_reminders
        self.mark_seen = mark_seen
        self.interval_seconds = interval_seconds
        self.lead_minutes = lead_minutes
        self._seen: Set[int] = set()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.notified_count = 0

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="jarvis-notifier"
        )
        self._thread.start()
        logger.info("Reminder notifier started (every %ss)", self.interval_seconds)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3)
        self._thread = None

    def check_once(self) -> int:
        """Single check pass; returns how many notifications were sent."""
        from datetime import datetime, timedelta, timezone

        try:
            reminders = self.get_reminders() or []
        except Exception as exc:
            logger.debug("reminder fetch failed: %s", exc)
            return 0

        # Asia/Kolkata local time (consistent with app timezone)
        try:
            from zoneinfo import ZoneInfo

            now = datetime.now(ZoneInfo("Asia/Kolkata"))
        except Exception:
            now = datetime.now(timezone.utc)

        sent = 0
        for rem in reminders:
            rid = rem.get("id")
            if rid is None or rid in self._seen:
                continue
            raw = rem.get("datetime") or rem.get("due_at") or ""
            try:
                due = datetime.fromisoformat(str(raw))
                if due.tzinfo is None:
                    due = due.replace(tzinfo=now.tzinfo)
            except (ValueError, TypeError):
                continue

            if due <= now + timedelta(minutes=self.lead_minutes):
                title = f"Reminder: {rem.get('title', 'Task')}"
                body = rem.get("description") or f"Due {due.strftime('%H:%M on %d %b')}"
                if notify(title, body, urgency="normal"):
                    self._seen.add(rid)
                    self.notified_count += 1
                    sent += 1
                    if self.mark_seen:
                        try:
                            self.mark_seen(rid)
                        except Exception:
                            pass
        return sent

    def _run(self) -> None:
        while not self._stop.is_set():
            self.check_once()
            self._stop.wait(self.interval_seconds)


class SystemAlertWatcher:
    """Background thread: low battery, full disk and meeting-soon pop-ups.

    Each alert fires once — the battery alert again only after charging
    (plugged in or back above BATTERY_RESET %), the disk alert once a day,
    each meeting once. No AI calls; desktop pop-ups only (never spoken).
    """

    BATTERY_LOW = 20
    BATTERY_CRITICAL = 10
    BATTERY_RESET = 25
    DISK_FULL = 90
    MEETING_LEAD_MINUTES = 10

    def __init__(
        self,
        monitor: Any,
        get_events: Optional[Callable[[], Dict[str, Any]]] = None,
        timezone: str = "Asia/Kolkata",
        interval_seconds: int = 60,
        calendar_every_seconds: int = 300,
        notify_fn: Optional[Callable[..., bool]] = None,
    ) -> None:
        """
        Args:
            monitor: SystemMonitor (get_battery_info / get_disk_info).
            get_events: Optional callable returning today's calendar result
                ({"success", "events": [{"id", "title", "start"}]}).
            timezone: IANA zone used for "now" and naive event times.
            interval_seconds: How often battery/disk/meetings are checked.
            calendar_every_seconds: How often the calendar is re-fetched.
            notify_fn: Pop-up function (tests inject a fake).
        """
        self.monitor = monitor
        self.get_events = get_events
        self.timezone = timezone
        self.interval_seconds = interval_seconds
        self.calendar_every_seconds = calendar_every_seconds
        self.notify_fn = notify_fn or notify
        self._battery_level: Optional[str] = None   # None | "low" | "critical"
        self._disk_alert_day: Optional[str] = None
        self._meetings_seen: Set[str] = set()
        self._events: list = []
        self._events_at: Optional[float] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.sent: list = []  # (title, body) history, newest last

    # -- lifecycle ----------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="jarvis-alerts")
        self._thread.start()
        logger.info("System alerts started (every %ss)", self.interval_seconds)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3)
        self._thread = None

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.check_once()
            except Exception:  # never let the thread die
                logger.debug("alert check failed", exc_info=True)
            self._stop.wait(self.interval_seconds)

    # -- checks -------------------------------------------------------------

    def _now(self):
        from datetime import datetime

        try:
            from zoneinfo import ZoneInfo

            return datetime.now(ZoneInfo(self.timezone))
        except Exception:
            return datetime.now().astimezone()

    def _send(self, title: str, body: str, urgency: str = "normal") -> None:
        if self.notify_fn(title, body, urgency=urgency):
            self.sent.append((title, body))

    def check_once(self, now: Any = None) -> int:
        """One pass over every check; returns how many pop-ups were sent."""
        now = now or self._now()
        before = len(self.sent)
        self._check_battery()
        self._check_disk(now)
        self._check_meetings(now)
        return len(self.sent) - before

    def _check_battery(self) -> None:
        try:
            battery = self.monitor.get_battery_info()
        except Exception:
            return
        if not battery or battery.get("percent") is None:
            return  # desktop PC: no battery
        pct = int(round(float(battery["percent"])))
        if battery.get("power_plugged") or pct >= self.BATTERY_RESET:
            self._battery_level = None  # charged: allow a new alert later
            return
        if pct < self.BATTERY_CRITICAL and self._battery_level != "critical":
            self._battery_level = "critical"
            self._send("Battery critical", f"Battery at {pct}%. Plug in now.",
                       urgency="critical")
        elif pct < self.BATTERY_LOW and self._battery_level is None:
            self._battery_level = "low"
            self._send("Battery low", f"Battery at {pct}%. Plug in soon.")

    def _check_disk(self, now: Any) -> None:
        try:
            disk = self.monitor.get_disk_info()
        except Exception:
            return
        used = float((disk or {}).get("percent_used") or 0)
        today = now.date().isoformat()
        if used > self.DISK_FULL and self._disk_alert_day != today:
            self._disk_alert_day = today
            free = (disk or {}).get("free_gb")
            extra = f" ({free} GB free)" if free is not None else ""
            self._send("Disk almost full", f"Your disk is {int(round(used))}% full{extra}.")

    def _refresh_events(self) -> None:
        import time as _time

        if self.get_events is None:
            return
        fresh = (self._events_at is not None
                 and _time.monotonic() - self._events_at < self.calendar_every_seconds)
        if fresh:
            return
        self._events_at = _time.monotonic()
        try:
            result = self.get_events() or {}
        except Exception:
            logger.debug("alert calendar fetch failed", exc_info=True)
            return
        if result.get("success"):
            self._events = list(result.get("events") or [])

    def _check_meetings(self, now: Any) -> None:
        from datetime import datetime, timedelta

        self._refresh_events()
        for event in self._events:
            start_raw = str(event.get("start") or "")
            if "T" not in start_raw:
                continue  # all-day event: nothing to warn about
            key = str(event.get("id") or f"{event.get('title')}@{start_raw}")
            if key in self._meetings_seen:
                continue
            try:
                start = datetime.fromisoformat(start_raw)
            except ValueError:
                continue
            if start.tzinfo is None:
                start = start.replace(tzinfo=now.tzinfo)
            if now < start <= now + timedelta(minutes=self.MEETING_LEAD_MINUTES):
                self._meetings_seen.add(key)
                minutes = max(1, int(round((start - now).total_seconds() / 60)))
                word = "minute" if minutes == 1 else "minutes"
                self._send(f"Meeting in {minutes} {word}",
                           f"{event.get('title') or '(no title)'} at {start.strftime('%H:%M')}")
