"""JARVIS Safe Browser Actions.

URL navigation and web search through the shared BrowserManager
(app/system/browser_session.py). Security:
- Only http:// and https:// schemes are accepted.
- Sites resolve through the predefined registry allowlist (SITE_MAP).
- Subprocess is invoked with list arguments (shell=False).
- Every action is audited by the manager.

Backends:
- Selenium-controlled Firefox (persistent profile, one reused window) when
  BROWSER_AUTOMATION is on and selenium/geckodriver/display are available.
- Plain `firefox <url>` fallback (the user's default browser, no interaction
  control) otherwise — honest errors for interactive-only commands.

Advanced automation (form filling, credential entry) is intentionally NOT
implemented here; sensitive actions require explicit user confirmation.
"""

import logging
import urllib.parse
from typing import Any, Dict, Optional

from app.system.browser_session import (
    SITE_MAP,
    get_manager,
    resolve_site,
    site_list,
)

logger = logging.getLogger(__name__)

SEARCH_ENGINE = "https://www.google.com/search?q="
YOUTUBE_SEARCH = "https://www.youtube.com/results?search_query="

# Advanced automation stays off unless the user opts in
# (credential/form filling — interactive *navigation* is Phase 10 default)
ADVANCED_AUTOMATION_ENABLED = False


def _validate_url(url: str) -> Optional[str]:
    """Return the URL if it is a safe http(s) URL, else None."""
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        return None
    parsed = urllib.parse.urlparse(url)
    if not parsed.netloc:
        return None
    return url


def open_url(url: str) -> Dict[str, Any]:
    """Navigate to a validated http(s) URL (controlled browser or fallback)."""
    safe = _validate_url(url)
    if safe is None:
        return {"success": False, "error": "Only http:// and https:// URLs are allowed."}
    return get_manager().execute("open_url", url=safe)


def open_site(name: str) -> Dict[str, Any]:
    """Open a well-known site by name/key from the registry."""
    key = resolve_site(name)
    if key is None:
        return {
            "success": False,
            "error": f"Unknown site '{name}'. Allowed: "
                     f"{', '.join(sorted(SITE_MAP))}.",
        }
    return get_manager().execute("open_site", site=key)


def search(query: str, engine: str = "google") -> Dict[str, Any]:
    """Run a web search (Google by default, or another engine/site).

    Args:
        query: Search text.
        engine: "google" (default), "youtube" or any registry site key.
    """
    query = (query or "").strip()
    if not query:
        return {"success": False, "error": "Missing search query."}
    return get_manager().execute("search", query=query, engine=engine)


def browser_action(
    action: str,
    url: Optional[str] = None,
    query: Optional[str] = None,
    site: Optional[str] = None,
    engine: str = "google",
    index: Optional[int] = None,
    direction: Optional[str] = None,
    link_name: Optional[str] = None,
    tab_index: Optional[int] = None,
    target: Optional[str] = None,
    confirmed: bool = False,
    raw_text: Optional[str] = None,
) -> Dict[str, Any]:
    """Dispatch a browser action from tool/model/voice input.

    Args:
        action: any action in the Phase 10 enum (navigate, search,
            open_site, open_result, click_link, scroll, back, forward,
            refresh, home, new_tab, close_tab, next_tab, prev_tab,
            switch_tab, read_page, screenshot, zoom_in, zoom_out, ...).
        url: Target URL for navigate/open_url.
        query: Search query for search.
        site: Site key/name for open_site / search.
        engine: Search engine for search ("google" | "youtube" | ...).
        index: Result number for open_result.
        direction: "up" | "down" | "top" | "bottom" for scroll.
        link_name: Visible link/control name for click_link.
        tab_index: 1-based tab number for switch_tab.
        target: "page" | "desktop" for screenshot.
        confirmed: True when the user already confirmed a sensitive action.
        raw_text: original voice/text command (stored in the audit context).

    Returns:
        Result dict.
    """
    action = (action or "").strip().lower()

    # Legacy aliases kept for backward compatibility
    if action == "navigate":
        action = "open_url"
    if action == "open_url":
        safe = _validate_url(url or "")
        if safe is None:
            return {"success": False,
                    "error": "Only http:// and https:// URLs are allowed."}
        url = safe
    if action in ("open_url", "open_site", "search", "repeat_search",
                  "open_result", "play", "click_link", "scroll", "read_page",
                  "screenshot", "zoom_in", "zoom_out", "back", "forward",
                  "refresh", "home", "new_tab", "close_tab", "next_tab",
                  "prev_tab", "switch_tab") or action in (
            "send_message", "submit_form", "download", "purchase",
            "delete", "change_settings"):
        params: Dict[str, Any] = {"confirmed": bool(confirmed)}
        for key, value in (("url", url), ("query", query), ("site", site),
                           ("engine", engine), ("index", index),
                           ("direction", direction), ("link_name", link_name),
                           ("tab_index", tab_index), ("target", target),
                           ("raw_text", raw_text)):
            if value is not None:
                params[key] = value
        return get_manager().execute(action, **params)

    return {"success": False, "error": f"Unknown browser action: {action}"}


def advanced_automation_available() -> bool:
    """Advanced (form-filling) automation requires explicit opt-in."""
    return ADVANCED_AUTOMATION_ENABLED


__all__ = [
    "SITE_MAP", "SEARCH_ENGINE", "YOUTUBE_SEARCH",
    "ADVANCED_AUTOMATION_ENABLED", "advanced_automation_available",
    "_validate_url", "open_url", "open_site", "search", "browser_action",
    "site_list", "resolve_site", "get_manager",
]
