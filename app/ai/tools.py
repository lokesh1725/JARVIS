"""JARVIS AI tool definitions and safe dispatch.

Defines tool schemas in the flat format required by the OpenAI
Responses API and executes them through a validated registry.

Security rules enforced here:
- No unrestricted shell execution ever (list-args subprocess only, no shell=True).
- Applications must be in the allowlist (app/system/app_launcher.py).
- Browser URLs must be http/https only.
- Every executed action is written to the audit log.
"""

import json
import logging
from typing import Any, Callable, Dict, List, Optional

from app.core.logging_config import audit_action
from app.system import browser as browser_mod
from app.system.app_launcher import APP_ALLOWLIST, AppLauncher
from app.system.file_manager import FOLDER_ALLOWLIST, list_folder, open_folder
from app.system.system_monitor import SystemMonitor

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Tool schemas (flat format for the Responses API)
# ---------------------------------------------------------------------------

def _launch_app_enum() -> List[str]:
    return sorted(APP_ALLOWLIST.keys())


TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "name": "get_system_info",
        "description": (
            "Get live Ubuntu system monitoring information: CPU usage, RAM, "
            "disk space, battery, network, uptime, temperature or top processes."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "metric": {
                    "type": "string",
                    "enum": [
                        "cpu", "ram", "disk", "battery",
                        "network", "uptime", "temperature", "processes", "all",
                    ],
                    "description": "Which system metric to read",
                }
            },
            "required": ["metric"],
        },
    },
    {
        "type": "function",
        "name": "launch_application",
        "description": (
            "Safely launch an allowlisted application or website on the "
            "Ubuntu desktop (Firefox, VS Code, terminal, YouTube, Google, "
            "file manager, editor)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "app": {
                    "type": "string",
                    "enum": _launch_app_enum(),
                    "description": "Application identifier to launch",
                }
            },
            "required": ["app"],
        },
    },
    {
        "type": "function",
        "name": "browser_action",
        "description": (
            "Perform a safe browser action in the controlled Firefox window: "
            "open a well-known site, navigate to an http/https URL, search "
            "(Google/YouTube/GitHub/Wikipedia or the current site), open the "
            "Nth search result, click a visible link by name, scroll, go "
            "back/forward/refresh/home, manage tabs, read page text, zoom, "
            "or take a page screenshot. Sensitive actions (send_message, "
            "submit_form, download, purchase, delete, change_settings) "
            "return a confirmation request instead of executing."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "navigate", "open_url", "open_site", "search",
                        "repeat_search", "open_result", "click_link",
                        "scroll", "back", "forward", "refresh", "home",
                        "new_tab", "close_tab", "next_tab", "prev_tab",
                        "switch_tab", "read_page", "screenshot", "zoom_in",
                        "zoom_out", "send_message", "submit_form",
                        "download", "purchase", "delete", "change_settings",
                    ],
                    "description": "Browser action to perform",
                },
                "url": {
                    "type": "string",
                    "description": "Absolute http/https URL (for navigate/open_url)",
                },
                "query": {
                    "type": "string",
                    "description": "Search query text (for search)",
                },
                "site": {
                    "type": "string",
                    "description": "Site key e.g. github, youtube, wikipedia",
                },
                "engine": {
                    "type": "string",
                    "enum": ["google", "youtube"],
                    "description":                         "Search engine (for search), default google "
                        "(google | bing | youtube | site key)",
                },
                "index": {
                    "type": "integer",
                    "description": "1-based result number (for open_result)",
                },
                "direction": {
                    "type": "string",
                    "enum": ["up", "down", "top", "bottom"],
                    "description": "Scroll direction (for scroll)",
                },
                "link_name": {
                    "type": "string",
                    "description": "Visible link/control name (for click_link)",
                },
                "tab_index": {
                    "type": "integer",
                    "description": "1-based tab number (for switch_tab)",
                },
                "target": {
                    "type": "string",
                    "enum": ["page", "desktop"],
                    "description": "Screenshot target (for screenshot)",
                },
                "confirmed": {
                    "type": "boolean",
                    "description": "True only after explicit user confirmation",
                },
            },
            "required": ["action"],
        },
    },
    {
        "type": "function",
        "name": "take_screenshot",
        "description": (
            "Capture a screenshot of the Ubuntu desktop using an "
            "allowlisted screenshot tool; returns the saved file path."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "type": "function",
        "name": "open_folder",
        "description": (
            "Open an allowlisted user folder in the file manager "
            "(downloads, documents, workspace, home, pictures, desktop, ...)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "folder": {
                    "type": "string",
                    "enum": sorted(FOLDER_ALLOWLIST.keys()),
                    "description": "Folder key to open",
                },
                "list": {
                    "type": "boolean",
                    "description": "If true, list folder contents instead of opening it",
                },
            },
            "required": ["folder"],
        },
    },
    {
        "type": "function",
        "name": "check_calendar",
        "description": "Read upcoming Google Calendar events for a timeframe.",
        "parameters": {
            "type": "object",
            "properties": {
                "timeframe": {
                    "type": "string",
                    "enum": ["today", "tomorrow", "this_week", "next_week"],
                    "description": "Timeframe to check",
                }
            },
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "create_calendar_event",
        "description": (
            "Create a Google Calendar event. Requires explicit user "
            "confirmation before the event is actually created."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Event title"},
                "description": {"type": "string", "description": "Event description"},
                "start": {
                    "type": "string",
                    "description": "ISO datetime with timezone, e.g. 2026-12-09T10:00:00+05:30",
                },
                "duration_minutes": {
                    "type": "integer",
                    "description": "Event duration in minutes (default 60)",
                },
            },
            "required": ["title", "start"],
        },
    },
]


# ---------------------------------------------------------------------------
# Registry / dispatch
# ---------------------------------------------------------------------------

class ToolRegistry:
    """Validated dispatch for JARVIS tools.

    Tool results are plain JSON-serializable dicts. A result containing
    ``requires_confirmation: True`` tells the assistant to ask the user
    before anything is executed.
    """

    def __init__(self, settings: Any = None, memory: Any = None) -> None:
        self.settings = settings
        self.memory = memory
        self.launcher = AppLauncher()
        self.monitor = SystemMonitor()

    @property
    def schemas(self) -> List[Dict[str, Any]]:
        """Tool schemas for the OpenAI Responses API."""
        return TOOLS

    def execute(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute a tool by name with validated arguments.

        Args:
            name: Tool name as declared in TOOLS.
            arguments: Parsed JSON arguments from the model.

        Returns:
            JSON-serializable result dict. Never raises for tool-level
            failures; errors are returned as {"success": False, ...}.
        """
        if not isinstance(arguments, dict):
            arguments = {}

        handler = self._handlers().get(name)
        if handler is None:
            audit_action(f"tool:{name}", f"unknown tool args={arguments}", success=False)
            return {"success": False, "error": f"Unknown tool: {name}"}

        try:
            result = handler(arguments)
        except Exception as exc:  # defensive: never crash the conversation loop
            logger.exception("Tool %s failed", name)
            audit_action(f"tool:{name}", f"exception={exc} args={arguments}", success=False)
            return {"success": False, "error": f"Tool failed: {exc}"}

        if not isinstance(result, dict):
            result = {"success": True, "data": result}

        audit_action(
            f"tool:{name}",
            f"args={json.dumps(arguments, ensure_ascii=False, default=str)} "
            f"result={json.dumps(result, ensure_ascii=False, default=str)[:500]}",
            success=bool(result.get("success", True)),
        )
        return result

    def execute_json(self, name: str, arguments_json: str) -> str:
        """Execute a tool from a raw JSON arguments string (model output).

        Returns:
            JSON string suitable for a function_call_output item.
        """
        try:
            args = json.loads(arguments_json) if arguments_json else {}
        except json.JSONDecodeError:
            args = {}
            result: Dict[str, Any] = {"success": False, "error": "Invalid JSON arguments"}
            return json.dumps(result, ensure_ascii=False)
        return json.dumps(self.execute(name, args), ensure_ascii=False, default=str)

    # -- handlers ----------------------------------------------------------

    def _handlers(self) -> Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]]:
        return {
            "get_system_info": self._h_system_info,
            "launch_application": self._h_launch,
            "browser_action": self._h_browser,
            "take_screenshot": self._h_screenshot,
            "open_folder": self._h_open_folder,
            "check_calendar": self._h_check_calendar,
            "create_calendar_event": self._h_create_event,
        }

    def _h_system_info(self, args: Dict[str, Any]) -> Dict[str, Any]:
        metric = str(args.get("metric", "all")).lower()
        m = self.monitor

        if metric == "cpu":
            data = m.get_cpu_info()
        elif metric == "ram":
            data = m.get_ram_info()
        elif metric == "disk":
            data = m.get_disk_info()
        elif metric == "battery":
            data = m.get_battery_info()
            if data is None:
                return {"success": True, "metric": "battery", "available": False}
        elif metric == "network":
            data = m.get_network_info()
        elif metric == "uptime":
            data = {"uptime": m.get_uptime()}
        elif metric == "temperature":
            data = m.get_temperature_info()
            if not data.get("sensors"):
                return {"success": True, "metric": "temperature", "available": False}
        elif metric == "processes":
            data = {"top": m.get_top_processes(limit=8)}
        elif metric == "all":
            data = m.get_system_stats()
        else:
            return {"success": False, "error": f"Unknown metric: {metric}"}

        return {"success": True, "metric": metric, "data": data}

    def _h_launch(self, args: Dict[str, Any]) -> Dict[str, Any]:
        app_key = str(args.get("app", "")).strip().lower()
        if app_key == "code":
            app_key = "vscode"
        if app_key not in APP_ALLOWLIST:
            return {
                "success": False,
                "error": f"'{app_key}' is not in the application allowlist.",
            }
        result = self.launcher.launch(app_key)
        if self.memory and result.get("success"):
            try:
                self.memory.track_app_usage(app_key, "application")
            except Exception:
                logger.debug("Failed to track app usage", exc_info=True)
        return result

    def _h_browser(self, args: Dict[str, Any]) -> Dict[str, Any]:
        return browser_mod.browser_action(
            action=str(args.get("action", "")),
            url=args.get("url"),
            query=args.get("query"),
            site=args.get("site"),
            engine=str(args.get("engine", "google") or "google"),
            index=args.get("index"),
            direction=args.get("direction"),
            link_name=args.get("link_name"),
            tab_index=args.get("tab_index"),
            target=args.get("target"),
            confirmed=bool(args.get("confirmed")),
            raw_text=args.get("raw_text"),
        )

    def _h_screenshot(self, args: Dict[str, Any]) -> Dict[str, Any]:
        return browser_mod.browser_action(action="screenshot", target="desktop")

    def _h_open_folder(self, args: Dict[str, Any]) -> Dict[str, Any]:
        key = str(args.get("folder", "")).strip().lower()
        if args.get("list"):
            return list_folder(key)
        result = open_folder(key)
        if result.get("success") and self.memory:
            try:
                self.memory.track_app_usage(f"folder:{key}", "folder")
            except Exception:
                logger.debug("Failed to track folder usage", exc_info=True)
        return result

    def _h_check_calendar(self, args: Dict[str, Any]) -> Dict[str, Any]:
        timeframe = args.get("timeframe", "today")
        calendar = self._get_calendar()
        if calendar is None:
            return {
                "success": False,
                "available": False,
                "error": "Google Calendar is not connected yet. Calendar setup is required first.",
                "timeframe": timeframe,
            }
        return calendar.list_events(timeframe)

    def _h_create_event(self, args: Dict[str, Any]) -> Dict[str, Any]:
        title = str(args.get("title", "")).strip()
        start = str(args.get("start", "")).strip()
        if not title or not start:
            return {"success": False, "error": "Both title and start time are required."}

        calendar = self._get_calendar()
        if calendar is None:
            return {
                "success": False,
                "available": False,
                "error": "Google Calendar is not connected yet. Calendar setup is required first.",
                "proposed_event": {
                    "title": title,
                    "start": start,
                    "duration_minutes": args.get("duration_minutes", 60),
                    "description": args.get("description", ""),
                },
            }
        # Calendar manager is responsible for enforcing confirmation.
        result = calendar.create_event(
            title=title,
            start=start,
            duration_minutes=int(args.get("duration_minutes", 60) or 60),
            description=str(args.get("description", "") or ""),
            confirmed=bool(args.get("confirmed", False)),
        )
        # Event is live — open it in the browser so the user sees the mark.
        if result.get("success"):
            self._open_event_in_browser(result, start)
        return result

    @staticmethod
    def _open_event_in_browser(result: Dict[str, Any], start: str) -> None:
        """Open Google Calendar at the new event (best effort, never fails the tool)."""
        event = result.get("event") or {}
        url = str(event.get("html_link") or "")
        if not url.startswith(("http://", "https://")):
            # Fallback: month view anchored to the event date (YYYY/M/D).
            try:
                from datetime import datetime

                dt = datetime.fromisoformat(str(event.get("start") or start))
                url = (
                    "https://calendar.google.com/calendar/u/0/r/month/"
                    f"{dt.year}/{dt.month}/{dt.day}"
                )
            except ValueError:
                url = "https://calendar.google.com"
        try:
            browser_mod.open_url(url)
        except Exception:
            logger.debug("Could not open calendar in browser", exc_info=True)

    def _get_calendar(self) -> Optional[Any]:
        """Lazily load the calendar manager (Phase 4); None until configured."""
        try:
            from app.calendar.calendar_manager import CalendarManager  # type: ignore

            mgr = CalendarManager(self.settings)
            return mgr if mgr.is_configured() else None
        except Exception:
            return None
