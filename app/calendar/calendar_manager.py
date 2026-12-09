"""JARVIS Google Calendar Manager.

Create and read calendar events through the Google Calendar API v3.
All times are handled in the configured timezone (Asia/Kolkata).

Confirmation contract:
- create_event(..., confirmed=False) NEVER calls the Google API; it
  returns {"requires_confirmation": True, "proposed_action": {...}} so
  the assistant must ask the user first.
- create_event(..., confirmed=True) performs the insert and only reports
  success when the API confirms it.
"""

import logging
from datetime import datetime, timedelta, time
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

DEFAULT_TZ = "Asia/Kolkata"
TIMEFRAMES = ("today", "tomorrow", "this_week", "next_week")


def _tz(settings=None) -> ZoneInfo:
    name = getattr(settings, "timezone", None) or DEFAULT_TZ
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo(DEFAULT_TZ)


def _parse_start(raw: str, tz: ZoneInfo) -> datetime:
    """Parse an ISO datetime; naive values get the configured timezone."""
    text = (raw or "").strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt


def _timeframe_window(timeframe: str, tz: ZoneInfo) -> tuple:
    """Return (time_min, time_max) datetimes for a timeframe in tz."""
    now = datetime.now(tz)
    today_start = datetime.combine(now.date(), time.min, tzinfo=tz)

    if timeframe == "tomorrow":
        start = today_start + timedelta(days=1)
        return start, start + timedelta(days=1)
    if timeframe == "this_week":
        start = today_start - timedelta(days=today_start.weekday())
        return start, start + timedelta(days=7)
    if timeframe == "next_week":
        start = today_start - timedelta(days=today_start.weekday()) + timedelta(days=7)
        return start, start + timedelta(days=7)
    # today (default)
    return today_start, today_start + timedelta(days=1)


class CalendarManager:
    """High-level Google Calendar operations for JARVIS."""

    def __init__(self, settings: Any = None) -> None:
        if settings is None:
            from app.core.config import settings as default_settings

            settings = default_settings
        self.settings = settings
        self._service = None

    # -- connection ---------------------------------------------------------

    def is_configured(self) -> bool:
        """True when OAuth client creds exist and a token is stored."""
        if not (self.settings.google_client_id and self.settings.google_client_secret):
            return False
        try:
            from app.calendar.google_auth import get_credentials

            return get_credentials(self.settings) is not None
        except Exception:
            return False

    def _get_service(self):
        if self._service is not None:
            return self._service
        from googleapiclient.discovery import build

        from app.calendar.google_auth import get_credentials

        creds = get_credentials(self.settings)
        if creds is None:
            raise RuntimeError("Google Calendar is not authorized yet.")
        self._service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        return self._service

    # -- read ---------------------------------------------------------------

    def list_events(self, timeframe: str = "today") -> Dict[str, Any]:
        """List upcoming events for a timeframe.

        Args:
            timeframe: today | tomorrow | this_week | next_week

        Returns:
            {"success": True, "timeframe", "events": [...]} on success.
        """
        timeframe = timeframe if timeframe in TIMEFRAMES else "today"
        tz = _tz(self.settings)
        time_min, time_max = _timeframe_window(timeframe, tz)

        try:
            service = self._get_service()
            result = (
                service.events()
                .list(
                    calendarId="primary",
                    timeMin=time_min.isoformat(),
                    timeMax=time_max.isoformat(),
                    singleEvents=True,
                    orderBy="startTime",
                    maxResults=20,
                )
                .execute()
            )
        except Exception as exc:
            logger.error("Calendar list failed: %s", exc)
            return {"success": False, "error": f"Google Calendar error: {exc}",
                    "timeframe": timeframe}

        events: List[Dict[str, Any]] = []
        for item in result.get("items", []):
            start = item.get("start", {})
            end = item.get("end", {})
            events.append(
                {
                    "id": item.get("id"),
                    "title": item.get("summary", "(no title)"),
                    "start": start.get("dateTime") or start.get("date"),
                    "end": end.get("dateTime") or end.get("date"),
                    "description": item.get("description", ""),
                    "location": item.get("location", ""),
                }
            )
        return {"success": True, "timeframe": timeframe, "count": len(events),
                "events": events, "timezone": str(tz)}

    # -- write --------------------------------------------------------------

    def create_event(
        self,
        title: str,
        start: str,
        duration_minutes: int = 60,
        description: str = "",
        confirmed: bool = False,
    ) -> Dict[str, Any]:
        """Create a calendar event (confirmation-gated).

        Args:
            title: Event title.
            start: ISO datetime string (naive values assumed in Asia/Kolkata).
            duration_minutes: Event length.
            description: Optional description.
            confirmed: Must be True (user said yes) before any API call.

        Returns:
            On success: {"success": True, "event": {...}} confirmed by Google.
            Otherwise: requires_confirmation payload or honest error.
        """
        if not title or not start:
            return {"success": False, "error": "Both title and start time are required."}
        try:
            duration_minutes = int(duration_minutes or 60)
        except (TypeError, ValueError):
            duration_minutes = 60

        tz = _tz(self.settings)
        try:
            start_dt = _parse_start(start, tz)
        except ValueError:
            return {"success": False, "error": f"Invalid date/time: '{start}'."}
        end_dt = start_dt + timedelta(minutes=max(1, duration_minutes))

        if not confirmed:
            # NEVER touch the Google API before explicit confirmation.
            return {
                "success": False,
                "requires_confirmation": True,
                "proposed_action": {
                    "tool": "create_calendar_event",
                    "arguments": {
                        "title": title,
                        "start": start,
                        "duration_minutes": duration_minutes,
                        "description": description,
                    },
                    "summary": (
                        f"create calendar event '{title}' on "
                        f"{start_dt.strftime('%A %d %B %Y at %H:%M')} ({tz})"
                    ),
                },
                "message": "Confirmation required before creating the event.",
            }

        body = {
            "summary": title,
            "description": description or "",
            "start": {"dateTime": start_dt.isoformat(), "timeZone": str(tz)},
            "end": {"dateTime": end_dt.isoformat(), "timeZone": str(tz)},
            "reminders": {"useDefault": True},
        }

        try:
            service = self._get_service()
            created = service.events().insert(calendarId="primary", body=body).execute()
        except Exception as exc:
            logger.error("Calendar insert failed: %s", exc)
            return {"success": False, "error": f"Google Calendar error: {exc}"}

        if not created.get("id"):
            return {"success": False, "error": "Google API did not confirm the event."}

        return {
            "success": True,
            "event": {
                "id": created.get("id"),
                "title": created.get("summary", title),
                "start": created.get("start", {}).get("dateTime"),
                "end": created.get("end", {}).get("dateTime"),
                "html_link": created.get("htmlLink", ""),
            },
        }
