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
