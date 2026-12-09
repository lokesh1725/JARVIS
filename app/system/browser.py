"""JARVIS Safe Browser Actions.

URL navigation and web search in Firefox. Security:
- Only http:// and https:// schemes are accepted.
- Subprocess is invoked with list arguments (shell=False).
- Every action is audited by the caller (tools registry).

Advanced browser automation (form filling, scraping) is intentionally NOT
implemented here; it requires an explicit user-permission flag (Phase 5+).
"""

import logging
import shutil
import subprocess
import urllib.parse
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# Well-known sites the assistant may open directly
SITE_MAP = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
    "maps": "https://maps.google.com",
    "calendar": "https://calendar.google.com",
    "stackoverflow": "https://stackoverflow.com",
    "reddit": "https://www.reddit.com",
    "wikipedia": "https://wikipedia.org",
    "twitter": "https://twitter.com",
    "x": "https://x.com",
    "linkedin": "https://www.linkedin.com",
    "chatgpt": "https://chat.openai.com",
    "spotify": "https://open.spotify.com",
}

SEARCH_ENGINE = "https://www.google.com/search?q="
YOUTUBE_SEARCH = "https://www.youtube.com/results?search_query="

# Advanced automation stays off unless the user opts in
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


def _firefox_open(url: str) -> Dict[str, Any]:
    if not shutil.which("firefox"):
        return {"success": False, "error": "Firefox is not installed."}
    try:
        subprocess.Popen(["firefox", url])  # list args, no shell
    except Exception as exc:
        return {"success": False, "error": str(exc)}
    return {"success": True, "url": url}


def open_url(url: str) -> Dict[str, Any]:
    """Navigate Firefox to a validated http(s) URL."""
    safe = _validate_url(url)
    if safe is None:
        return {"success": False, "error": "Only http:// and https:// URLs are allowed."}
    return _firefox_open(safe)


def open_site(name: str) -> Dict[str, Any]:
    """Open a well-known site by key from SITE_MAP."""
    key = (name or "").strip().lower().replace(" ", "")
    url = SITE_MAP.get(key)
    if url is None:
        return {
            "success": False,
            "error": f"Unknown site '{name}'. Allowed: {', '.join(sorted(SITE_MAP))}.",
        }
    return _firefox_open(url)


def search(query: str, engine: str = "google") -> Dict[str, Any]:
    """Run a web search in Firefox.

    Args:
        query: Search text.
        engine: "google" (default) or "youtube".
    """
    query = (query or "").strip()
    if not query:
        return {"success": False, "error": "Missing search query."}
    if engine == "youtube":
        url = YOUTUBE_SEARCH + urllib.parse.quote_plus(query)
    else:
        url = SEARCH_ENGINE + urllib.parse.quote_plus(query)
    result = _firefox_open(url)
    if result.get("success"):
        result["query"] = query
        result["engine"] = engine
    return result


def browser_action(
    action: str,
    url: Optional[str] = None,
    query: Optional[str] = None,
    site: Optional[str] = None,
    engine: str = "google",
) -> Dict[str, Any]:
    """Dispatch a browser action from tool/model input.

    Args:
        action: "navigate" | "search" | "open_site"
        url: Target URL for navigate.
        query: Search query for search.
        site: Site key for open_site.
        engine: Search engine for search ("google" | "youtube").

    Returns:
        Result dict.
    """
    action = (action or "").strip().lower()

    if action == "navigate":
        if not url:
            return {"success": False, "error": "Missing URL for navigate action."}
        return open_url(url)

    if action == "search":
        return search(query or "", engine=engine)

    if action == "open_site":
        return open_site(site or "")

    return {"success": False, "error": f"Unknown browser action: {action}"}


def advanced_automation_available() -> bool:
    """Advanced automation requires explicit opt-in (never default-on)."""
    return ADVANCED_AUTOMATION_ENABLED
