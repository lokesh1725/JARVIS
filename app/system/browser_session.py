"""JARVIS Browser Session — persistent, visible Firefox automation.

Provides:
- SITES: safe, predefined website registry (URL, aliases, search template,
  result selectors). Nothing outside this registry can be opened by name.
- BrowserContext: live state shared with the dashboard (site, url, tab,
  last query, results, status phrase, recent actions).
- BrowserSession: one Selenium-controlled Firefox window reused for every
  voice command (persistent profile, never a new window per command).
- BrowserManager: lazy session start, subprocess fallback to the user's
  default browser when automation is unavailable, audit logging.

Security:
- Only http(s) URLs; sites resolve through the registry allowlist.
- No shell ever (list-args subprocess, shell=False).
- No credential entry: nothing here types into password fields.
- Page content is treated as untrusted data (read-only extraction).
"""

from __future__ import annotations

import logging
import re
import os
import shutil
import subprocess
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from app.core.logging_config import audit_action

logger = logging.getLogger(__name__)

try:  # selenium is a declared dependency, but degrade gracefully if missing
    from selenium.common.exceptions import (  # type: ignore
        NoSuchElementException,
        TimeoutException,
        WebDriverException,
    )
    from selenium.webdriver.common.by import By  # type: ignore

    _SELENIUM = True
except Exception:  # pragma: no cover - exercised only without selenium
    _SELENIUM = False

    class TimeoutException(Exception):  # type: ignore
        pass

    class WebDriverException(Exception):  # type: ignore
        pass

    class NoSuchElementException(Exception):  # type: ignore
        pass

    class By:  # type: ignore
        CSS_SELECTOR = "css selector"
        XPATH = "xpath"
        ID = "id"
        LINK_TEXT = "link text"
        PARTIAL_LINK_TEXT = "partial link text"
        TAG_NAME = "tag name"


# ---------------------------------------------------------------------------
# Site registry (allowlist)
# ---------------------------------------------------------------------------

def _site(url: str, aliases: List[str], search: Optional[str] = None,
          selectors: Optional[List[str]] = None) -> Dict[str, Any]:
    return {"url": url, "aliases": aliases, "search": search,
            "selectors": selectors or []}


# Selector strings: "css:..." or "xpath:..."
_SITES: Dict[str, Dict[str, Any]] = {
    "google": _site(
        "https://www.google.com",
        ["google", "google search", "the google", "கூகிள்", "கூகுள்"],
        "https://www.google.com/search?q={q}",
        ["xpath://div[@id='search']//a[.//h3]", "css:#search a[href]"],
    ),
    "bing": _site(
        "https://www.bing.com",
        ["bing", "bing search"],
        "https://www.bing.com/search?q={q}",
        ["css:li.b_algo h2 a", "css:#b_results h2 a"],
    ),
    "youtube": _site(
        "https://www.youtube.com",
        ["youtube", "you tube", "yt", "யூடியூப்", "யூட்யூப்"],
        "https://www.youtube.com/results?search_query={q}",
        ["css:ytd-video-renderer a#video-title",
         "css:ytd-rich-item-renderer a#video-title",
         "css:a#video-title"],
    ),
    "github": _site(
        "https://github.com",
        ["github", "git hub", "கித்ஹப்"],
        "https://github.com/search?q={q}",
        ["css:div[data-testid='results-list'] a",
         "css:.repo-list a", "css:#results a"],
    ),
    "gmail": _site(
        "https://mail.google.com",
        ["gmail", "mail", "google mail"],
        "https://mail.google.com/mail/u/0/#search/{q}",
    ),
    "maps": _site(
        "https://maps.google.com",
        ["maps", "google maps", "map"],
        "https://www.google.com/maps/search/?q={q}",
    ),
    "calendar": _site(
        "https://calendar.google.com",
        ["calendar", "my calendar", "google calendar", "calender"],
    ),
    "stackoverflow": _site(
        "https://stackoverflow.com",
        ["stackoverflow", "stack overflow", "stack-overflow", "so"],
        "https://stackoverflow.com/search?q={q}",
        ["css:a.s-link", "css:.s-post-summary--content-title a"],
    ),
    "reddit": _site(
        "https://www.reddit.com",
        ["reddit"],
        "https://www.reddit.com/search/?q={q}",
    ),
    "wikipedia": _site(
        "https://wikipedia.org",
        ["wikipedia", "wiki", "விக்கிபீடியா"],
        "https://en.wikipedia.org/w/index.php?search={q}",
        ["css:ul.searchresults a", "css:li.searchresult a",
         "css:.mw-search-result-heading a"],
    ),
    "twitter": _site(
        "https://twitter.com",
        ["twitter", "tweet"],
        "https://twitter.com/search?q={q}",
    ),
    "x": _site(
        "https://x.com",
        ["x", "x com", "twitter x"],
        "https://x.com/search?q={q}",
    ),
    "linkedin": _site(
        "https://www.linkedin.com",
        ["linkedin", "linked in"],
        "https://www.linkedin.com/search/results/all/?keywords={q}",
    ),
    "chatgpt": _site(
        "https://chat.openai.com",
        ["chatgpt", "chat gpt", "gpt", "openai chat"],
    ),
    "spotify": _site(
        "https://open.spotify.com",
        ["spotify", "spotify web player"],
        "https://open.spotify.com/search/{q}",
    ),
}

# Back-compat alias used by older code/tests: key -> url
SITE_MAP: Dict[str, str] = {k: v["url"] for k, v in _SITES.items()}

_ALIAS_INDEX: Dict[str, str] = {}
for _key, _cfg in _SITES.items():
    _ALIAS_INDEX[_key] = _key
    for _alias in _cfg["aliases"]:
        _ALIAS_INDEX[_alias] = _key


def resolve_site(name: Optional[str]) -> Optional[str]:
    """Resolve a user-facing site name (any alias) to a registry key."""
    if not name:
        return None
    key = " ".join(str(name).strip().lower().split())
    key = key.rstrip(".!?,")
    if key in _ALIAS_INDEX:
        return _ALIAS_INDEX[key]
    # strip leading "open/go to/the/my" style prefixes
    stripped = key
    for prefix in ("open ", "go to ", "the ", "my ", "visit ", "launch "):
        if stripped.startswith(prefix):
            stripped = stripped[len(prefix):]
    return _ALIAS_INDEX.get(stripped)


def site_url(key: str) -> Optional[str]:
    cfg = _SITES.get(key)
    return cfg["url"] if cfg else None


def site_search_template(key: str) -> Optional[str]:
    cfg = _SITES.get(key)
    return cfg["search"] if cfg else None


def site_aliases() -> List[str]:
    return sorted(_ALIAS_INDEX)


_DISPLAY_NAMES = {
    "google": "Google", "bing": "Bing", "youtube": "YouTube",
    "github": "GitHub",
    "gmail": "Gmail", "maps": "Maps", "calendar": "Calendar",
    "stackoverflow": "Stack Overflow", "reddit": "Reddit",
    "wikipedia": "Wikipedia", "twitter": "Twitter", "x": "X",
    "linkedin": "LinkedIn", "chatgpt": "ChatGPT", "spotify": "Spotify",
}


def site_display(key: Optional[str]) -> str:
    """Friendly spoken name for a site key."""
    if not key:
        return ""
    return _DISPLAY_NAMES.get(key, str(key).title())


def site_list() -> List[str]:
    return sorted(_SITES)


def detect_site(url: Optional[str]) -> Optional[str]:
    """Best-effort site key for a URL (gmail before google, etc.)."""
    if not url:
        return None
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return None
    if not host:
        return None
    checks = [
        ("mail.google.com", "gmail"),
        ("calendar.google.com", "calendar"),
        ("maps.google.com", "maps"),
        ("google.com", "google"),
        ("bing.com", "bing"),
        ("youtube.com", "youtube"),
        ("youtu.be", "youtube"),
        ("github.com", "github"),
        ("stackoverflow.com", "stackoverflow"),
        ("wikipedia.org", "wikipedia"),
        ("reddit.com", "reddit"),
        ("twitter.com", "twitter"),
        ("x.com", "x"),
        ("linkedin.com", "linkedin"),
        ("chat.openai.com", "chatgpt"),
        ("chatgpt.com", "chatgpt"),
        ("open.spotify.com", "spotify"),
    ]
    for suffix, key in checks:
        if host == suffix or host.endswith("." + suffix):
            return key
    return None


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------

@dataclass
class SearchResult:
    """One organic result captured from the last search / results page."""

    index: int
    title: str
    url: str

    def to_dict(self) -> Dict[str, Any]:
        return {"index": self.index, "title": self.title, "url": self.url}


@dataclass
class BrowserContext:
    """Live browser state exposed to the dashboard and the assistant."""

    status: str = "IDLE"                 # phrase shown in the panel
    state: str = "idle"                  # idle | running | completed | failed
    site: Optional[str] = None           # registry key of current site
    url: Optional[str] = None
    title: Optional[str] = None
    tab_index: int = 0                   # 1-based; 0 = unknown
    tab_count: int = 0
    last_query: Optional[str] = None
    last_engine: Optional[str] = None
    last_action: Optional[str] = None    # phrase of the most recent action
    last_error: Optional[str] = None
    results: List[SearchResult] = field(default_factory=list)
    recent_actions: List[Dict[str, Any]] = field(default_factory=list)
    backend: str = "none"                # selenium | default | none
    last_command: Optional[str] = None   # raw voice/text command
    updated_at: float = field(default_factory=time.time)

    def note_action(self, action: str, success: bool,
                    detail: str = "") -> None:
        self.recent_actions.insert(0, {
            "action": action,
            "success": success,
            "detail": detail[:160],
            "at": time.time(),
        })
        del self.recent_actions[12:]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "state": self.state,
            "site": self.site,
            "url": self.url,
            "title": self.title,
            "tab_index": self.tab_index,
            "tab_count": self.tab_count,
            "last_query": self.last_query,
            "last_engine": self.last_engine,
            "last_action": self.last_action,
            "last_error": self.last_error,
            "last_command": self.last_command,
            "backend": self.backend,
            "results": [r.to_dict() for r in self.results[:10]],
            "recent_actions": self.recent_actions[:8],
            "updated_at": self.updated_at,
        }


# ---------------------------------------------------------------------------
# Session (Selenium wrapper)
# ---------------------------------------------------------------------------

_MAX_RESULTS = 10
_GENERIC_SELECTORS = [
    "css:main a[href]",
    "css:#search a[href]",
    "css:article a[href]",
    "css:body a[href]",
]


def _parse_selector(spec: str) -> tuple:
    if spec.startswith("xpath:"):
        return By.XPATH, spec[len("xpath:"):]
    if spec.startswith("css:"):
        return By.CSS_SELECTOR, spec[len("css:"):]
    return By.CSS_SELECTOR, spec


class BrowserSession:
    """One controlled Firefox window; every method returns a result dict."""

    def __init__(self, driver: Any, context: BrowserContext,
                 timeout: float = 10.0,
                 screenshot_dir: Optional[str] = None) -> None:
        self.driver = driver
        self.context = context
        self.timeout = timeout
        self.screenshot_dir = screenshot_dir or "data/screenshots"
        self._zoom_level = 100

    # -- helpers ----------------------------------------------------------

    def _run(self, phrase: str, fn: Callable[[], Dict[str, Any]],
             action: Optional[str] = None) -> Dict[str, Any]:
        """Run an operation with status tracking and error normalization."""
        self.context.status = phrase
        self.context.state = "running"
        self.context.last_action = phrase
        self.context.updated_at = time.time()
        try:
            result = fn()
        except TimeoutException:
            try:
                self.driver.execute_script("window.stop();")
            except Exception:
                pass
            result = {"success": False,
                      "error": "Timed out waiting for the page to load."}
        except NoSuchElementException:
            result = {"success": False,
                      "error": "I couldn't find that element on the page."}
        except WebDriverException as exc:
            # keep the underlying message (page crash, closed window, …)
            # so dead-session recovery can classify the failure
            detail = " ".join(str(exc).split())[:200]
            result = {"success": False,
                      "error": (f"Browser error: {exc.__class__.__name__}"
                                f"{': ' + detail if detail else '.'}")}
        except Exception as exc:  # defensive: never crash the voice loop
            logger.exception("Browser action failed")
            result = {"success": False, "error": str(exc)}

        ok = bool(result.get("success"))
        self.context.state = "completed" if ok else "failed"
        self.context.last_error = None if ok else str(
            result.get("error", "unknown error"))
        self.context.updated_at = time.time()
        self.context.note_action(action or phrase, ok,
                                 str(result.get("error", "")) if not ok
                                 else str(result.get("url", "")))
        audit_action("browser", f"{action or phrase} -> "
                     f"{'OK' if ok else 'FAILED: ' + str(result.get('error'))}")
        return result

    def _sync_tabs(self) -> None:
        try:
            handles = list(self.driver.window_handles)
            current = self.driver.current_window_handle
            self.context.tab_count = len(handles)
            self.context.tab_index = (handles.index(current) + 1
                                      if current in handles else 1)
        except Exception:
            pass

    def _sync_page(self) -> None:
        try:
            self.context.url = self.driver.current_url
            self.context.title = self.driver.title
            self.context.site = detect_site(self.context.url)
        except Exception:
            pass
        self._sync_tabs()

    def _navigate(self, url: str, phrase: str) -> Dict[str, Any]:
        self._zoom_level = 100
        self.driver.get(url)
        self.context.results = []
        self._sync_page()
        return {"success": True, "url": self.context.url,
                "title": self.context.title, "site": self.context.site,
                "phrase": phrase}

    # -- navigation -------------------------------------------------------

    def open_url(self, url: str, phrase: str = "OPENING PAGE") -> Dict[str, Any]:
        return self._run(phrase, lambda: self._navigate(url, phrase),
                         action=phrase)

    def open_site(self, key: str) -> Dict[str, Any]:
        cfg = _SITES.get(key)
        if cfg is None:
            return {"success": False,
                    "error": f"Unknown site '{key}'. Allowed: "
                             f"{', '.join(sorted(_SITES))}."}
        phrase = f"OPENING {key.upper()}"
        return self._run(phrase, lambda: self._navigate(cfg["url"], phrase),
                         action=phrase)

    def _google_blocked(self) -> bool:
        """True when Google served the reCAPTCHA /sorry interstitial."""
        try:
            url = (self.driver.current_url or "").lower()
        except Exception:
            return False
        if "/sorry/" in url or "google.com/sorry" in url:
            return True
        try:
            if self.driver.find_elements(
                    By.CSS_SELECTOR,
                    "iframe[src*='recaptcha'], #recaptcha, .g-recaptcha"):
                return True
        except Exception:
            pass
        return False

    def search(self, query: str, site: Optional[str] = None) -> Dict[str, Any]:
        query = (query or "").strip()
        if not query:
            return {"success": False, "error": "Missing search query."}

        wanted = site or self.context.site or "google"
        template = site_search_template(wanted)
        used = wanted
        if template is None:
            # site has no URL-search (or unknown) → honest Google fallback
            wanted, template, used = "google", site_search_template("google"), "google"
        phrase = f"SEARCHING {used.upper()}"

        def _go() -> Dict[str, Any]:
            url = template.format(q=urllib.parse.quote_plus(query))
            out = self._navigate(url, phrase)
            actual = used
            captcha_fallback = False
            # Google serves a reCAPTCHA "sorry" page to automated browsers.
            # Re-run the same query on Bing so the voice command still
            # completes with real results instead of a robot check.
            if used == "google" and self._google_blocked():
                bing_tpl = site_search_template("bing")
                if bing_tpl:
                    fb_phrase = "SEARCHING BING (GOOGLE CHECK)"
                    self.context.status = fb_phrase
                    out = self._navigate(
                        bing_tpl.format(q=urllib.parse.quote_plus(query)),
                        fb_phrase)
                    actual = "bing"
                    captcha_fallback = True
            out.update({"query": query, "site": actual, "engine": actual,
                        "used": actual})
            if captcha_fallback:
                out["phrase"] = "SEARCHING BING (GOOGLE CHECK)"
                out["captcha_fallback"] = True
                out["note"] = ("Google asked for a robot check — "
                               "showed Bing results instead.")
            self.context.last_query = query
            self.context.last_engine = actual
            self._collect_results()
            out["results_count"] = len(self.context.results)
            out["results"] = [r.to_dict() for r in self.context.results]
            if not captcha_fallback and used != site and site:
                out["note"] = f"No search URL for '{site}' — searched Google."
            return out

        return self._run(phrase, _go, action=phrase)

    def repeat_search(self) -> Dict[str, Any]:
        if not self.context.last_query:
            return {"success": False, "error": "There is no previous search to repeat."}
        return self.search(self.context.last_query,
                           site=self.context.last_engine)

    def back(self) -> Dict[str, Any]:
        phrase = "GOING BACK"

        def _go() -> Dict[str, Any]:
            self.driver.back()
            self._sync_page()
            return {"success": True, "url": self.context.url,
                    "title": self.context.title}
        return self._run(phrase, _go, action=phrase)

    def forward(self) -> Dict[str, Any]:
        phrase = "GOING FORWARD"

        def _go() -> Dict[str, Any]:
            self.driver.forward()
            self._sync_page()
            return {"success": True, "url": self.context.url}
        return self._run(phrase, _go, action=phrase)

    def refresh(self) -> Dict[str, Any]:
        phrase = "REFRESHING PAGE"

        def _go() -> Dict[str, Any]:
            self.driver.refresh()
            self._sync_page()
            return {"success": True, "url": self.context.url}
        return self._run(phrase, _go, action=phrase)

    def home(self) -> Dict[str, Any]:
        key = self.context.site or "google"
        cfg = _SITES.get(key) or _SITES["google"]
        phrase = f"OPENING {key.upper()} HOMEPAGE"
        return self._run(phrase, lambda: self._navigate(cfg["url"], phrase),
                         action=phrase)

    # -- tabs -------------------------------------------------------------

    def new_tab(self, url: Optional[str] = None) -> Dict[str, Any]:
        phrase = "OPENING NEW TAB"

        def _go() -> Dict[str, Any]:
            self.driver.switch_to.new_window("tab")
            if url:
                self.driver.get(url)
            self.context.results = []
            self._sync_page()
            return {"success": True, "tab_index": self.context.tab_index,
                    "tab_count": self.context.tab_count,
                    "url": self.context.url}
        return self._run(phrase, _go, action=phrase)

    def close_tab(self) -> Dict[str, Any]:
        phrase = "CLOSING TAB"

        def _go() -> Dict[str, Any]:
            self.driver.close()
            remaining = list(self.driver.window_handles)
            if not remaining:
                self.context.tab_count = 0
                self.context.tab_index = 0
                return {"success": True, "session_ended": True}
            self.driver.switch_to.window(remaining[0])
            self._sync_page()
            return {"success": True, "tab_index": self.context.tab_index,
                    "tab_count": self.context.tab_count}
        return self._run(phrase, _go, action=phrase)

    def _switch_relative(self, step: int) -> Dict[str, Any]:
        handles = list(self.driver.window_handles)
        if not handles:
            return {"success": False, "error": "There are no open tabs."}
        current = self.driver.current_window_handle
        idx = handles.index(current) if current in handles else 0
        target = handles[(idx + step) % len(handles)]
        self.driver.switch_to.window(target)
        self.context.results = []
        self._sync_page()
        return {"success": True, "tab_index": self.context.tab_index,
                "tab_count": self.context.tab_count,
                "url": self.context.url}

    def next_tab(self) -> Dict[str, Any]:
        phrase = "SWITCHING TO NEXT TAB"
        return self._run(phrase, lambda: self._switch_relative(1),
                         action=phrase)

    def prev_tab(self) -> Dict[str, Any]:
        phrase = "SWITCHING TO PREVIOUS TAB"
        return self._run(phrase, lambda: self._switch_relative(-1),
                         action=phrase)

    def switch_tab(self, index: int) -> Dict[str, Any]:
        phrase = f"SWITCHING TO TAB {index}"

        def _go() -> Dict[str, Any]:
            handles = list(self.driver.window_handles)
            if index < 1 or index > len(handles):
                return {"success": False,
                        "error": f"Only {len(handles)} tab(s) are open."}
            self.driver.switch_to.window(handles[index - 1])
            self.context.results = []
            self._sync_page()
            return {"success": True, "tab_index": self.context.tab_index,
                    "tab_count": self.context.tab_count}
        return self._run(phrase, _go, action=phrase)

    # -- results / links --------------------------------------------------

    def _collect_results(self) -> List[SearchResult]:
        cfg = _SITES.get(self.context.site or "") or {}
        specs = list(cfg.get("selectors") or []) + _GENERIC_SELECTORS
        seen: set = set()
        found: List[SearchResult] = []
        try:
            current = self.driver.current_url
        except Exception:
            current = ""

        for spec in specs:
            by, sel = _parse_selector(spec)
            try:
                elements = self.driver.find_elements(by, sel)
            except Exception:
                continue
            for el in elements:
                try:
                    href = (el.get_attribute("href") or "").strip()
                    text = (el.text or "").strip()
                    if not href or not href.startswith(("http://", "https://")):
                        continue
                    if href.startswith("javascript:") or href == current:
                        continue
                    if len(text) < 2:
                        # anchor wrapping a heading: use heading text
                        try:
                            h = el.find_element(By.CSS_SELECTOR, "h3")
                            text = (h.text or "").strip() or text
                        except Exception:
                            pass
                    if len(text) < 2 or href in seen:
                        continue
                    seen.add(href)
                    found.append(SearchResult(index=len(found) + 1,
                                              title=text[:140], url=href))
                except Exception:
                    continue
                if len(found) >= _MAX_RESULTS:
                    break
            if found:
                break

        self.context.results = found
        return found

    def open_result(self, index: int) -> Dict[str, Any]:
        phrase = f"OPENING SEARCH RESULT {index}"

        def _go() -> Dict[str, Any]:
            results = self.context.results or self._collect_results()
            if not results:
                return {"success": False,
                        "error": "I couldn't find any results on this page."}
            if index < 1 or index > len(results):
                return {"success": False,
                        "error": f"This page has {len(results)} result(s) — "
                                 f"number {index} doesn't exist."}
            target = results[index - 1]
            out = self._navigate(target.url, phrase)
            out.update({"index": index, "title": target.title,
                        "result_url": target.url})
            return out
        return self._run(phrase, _go, action=phrase)

    def click_link(self, name: str) -> Dict[str, Any]:
        name = (name or "").strip()
        phrase = f"CLICKING {name.upper()[:40]}" if name else "CLICKING LINK"

        def _find():
            attempts = [
                (By.LINK_TEXT, name),
                (By.PARTIAL_LINK_TEXT, name),
                (By.XPATH, f"//a[normalize-space(text())={_xpath_literal(name)}]"),
                (By.XPATH, f"//*[self::a or self::button]"
                           f"[contains(translate(normalize-space(.),"
                           f"'ABCDEFGHIJKLMNOPQRSTUVWXYZ',"
                           f"'abcdefghijklmnopqrstuvwxyz'),"
                           f"{_xpath_literal(name.lower())})]"),
            ]
            for by, sel in attempts:
                try:
                    els = self.driver.find_elements(by, sel)
                except WebDriverException:
                    raise  # dead window etc. → _run normalizes + recovery
                except Exception:
                    continue
                for el in els:
                    try:
                        tag = (el.tag_name or "").lower()
                        if tag == "input":
                            itype = (el.get_attribute("type") or "").lower()
                            if itype == "password":
                                continue  # never touch credentials
                        if (el.text or "").strip() or tag in ("a", "button"):
                            return el
                    except Exception:
                        continue
            return None

        def _go() -> Dict[str, Any]:
            if not name:
                return {"success": False, "error": "Tell me which link to click."}
            el = _find()
            if el is None:
                return {"success": False,
                        "error": f"I couldn't find a link or control called "
                                 f"'{name}' on this page."}
            try:
                href = el.get_attribute("href")
                el.click()
            except Exception:
                href = el.get_attribute("href") if href is None else href
                if href and href.startswith(("http://", "https://")):
                    self.driver.get(href)  # overlay-safe fallback
                else:
                    raise
            time.sleep(0.3)
            self.context.results = []
            self._sync_page()
            return {"success": True, "link": name,
                    "url": self.context.url, "title": self.context.title}
        return self._run(phrase, _go, action=phrase)

    # -- page interaction -------------------------------------------------

    def scroll(self, direction: str) -> Dict[str, Any]:
        direction = (direction or "down").lower()
        phrase = {"up": "SCROLLING UP", "down": "SCROLLING DOWN",
                  "top": "SCROLLING TO TOP", "bottom": "SCROLLING TO BOTTOM"
                  }.get(direction, "SCROLLING")

        def _go() -> Dict[str, Any]:
            if direction == "top":
                self.driver.execute_script("window.scrollTo(0, 0);")
            elif direction == "bottom":
                self.driver.execute_script(
                    "window.scrollTo(0, document.body.scrollHeight);")
            elif direction == "up":
                self.driver.execute_script("window.scrollBy(0, -650);")
            else:
                self.driver.execute_script("window.scrollBy(0, 650);")
            return {"success": True, "direction": direction}
        return self._run(phrase, _go, action=phrase)

    def read_page(self, max_chars: int = 1500) -> Dict[str, Any]:
        phrase = "READING PAGE"

        def _go() -> Dict[str, Any]:
            text = self.driver.execute_script(
                "var b = document.body; if (!b) return '';"
                "var t = b.innerText || '';"
                "return t.replace(/\\n{3,}/g, '\\n\\n').trim();"
            ) or ""
            text = str(text).strip()
            truncated = len(text) > max_chars
            if truncated:
                text = text[:max_chars].rsplit(" ", 1)[0] + "…"
            if not text:
                return {"success": False,
                        "error": "This page has no readable text."}
            return {"success": True, "text": text,
                    "title": self.context.title, "url": self.context.url,
                    "truncated": truncated}
        return self._run(phrase, _go, action=phrase)

    def screenshot(self) -> Dict[str, Any]:
        phrase = "TAKING SCREENSHOT"

        def _go() -> Dict[str, Any]:
            out_dir = self.screenshot_dir
            os.makedirs(out_dir, exist_ok=True)
            path = os.path.join(out_dir,
                                f"page_{int(time.time() * 1000)}.png")
            ok = self.driver.save_screenshot(path)
            if not ok or not os.path.exists(path):
                return {"success": False,
                        "error": "The browser could not capture the page."}
            return {"success": True, "path": path}
        return self._run(phrase, _go, action=phrase)

    def zoom(self, delta: int) -> Dict[str, Any]:
        phrase = "ZOOMING IN" if delta > 0 else "ZOOMING OUT"

        def _go() -> Dict[str, Any]:
            self._zoom_level = max(50, min(200, self._zoom_level + delta))
            self.driver.execute_script(
                "document.documentElement.style.zoom = arguments[0] + '%';",
                self._zoom_level)
            return {"success": True, "zoom": self._zoom_level}
        return self._run(phrase, _go, action=phrase)


def _xpath_literal(text: str) -> str:
    """Safe XPath string literal for arbitrary visible text."""
    if "'" not in text:
        return f"'{text}'"
    if '"' not in text:
        return f'"{text}"'
    parts = text.split("'")
    return "concat(" + ", \"'\", ".join(f"'{p}'" for p in parts) + ")"


# ---------------------------------------------------------------------------
# Manager (backend selection + dispatch)
# ---------------------------------------------------------------------------

SENSITIVE_ACTIONS = {
    "send_message": ("send_message", "send the message"),
    "submit_form": ("submit_form", "submit the form"),
    "download": ("download", "download the file"),
    "purchase": ("purchase", "make the purchase"),
    "delete": ("delete", "delete the item"),
    "change_settings": ("change_settings", "change the settings"),
}

# default control name used when a confirmed sensitive action has no explicit
# link name — best effort, never guesses credentials
_SENSITIVE_CONTROL = {
    "send_message": "Send",
    "submit_form": "Submit",
    "download": "Download",
    "purchase": "Buy",
    "delete": "Delete",
    "change_settings": "Save",
}


class BrowserManager:
    """Selects the backend (Selenium session vs default-browser fallback),
    executes validated browser actions and owns the shared context."""

    def __init__(self, settings: Any = None) -> None:
        self.settings = settings
        self.context = BrowserContext()
        self._session: Optional[BrowserSession] = None
        self._lock = threading.RLock()
        self._driver_factory: Optional[Callable[[], Any]] = None
        self._automation_override: Optional[bool] = None
        self._start_error: Optional[str] = None
        # relaunch + replay self-contained commands once when the Firefox
        # window died mid-command (enabled for the production singleton)
        self.auto_retry_dead: bool = False

    # -- settings / flags -------------------------------------------------

    @property
    def _cfg(self) -> Any:
        if self.settings is not None:
            return self.settings
        from app.core.config import settings as cfg
        return cfg

    @property
    def automation_enabled(self) -> bool:
        if self._automation_override is not None:
            return self._automation_override
        return bool(getattr(self._cfg, "browser_automation", True))

    @property
    def session(self) -> Optional[BrowserSession]:
        return self._session

    # -- test hooks -------------------------------------------------------

    def set_session(self, session: Optional[BrowserSession]) -> None:
        """Inject a session (tests) or clear it."""
        with self._lock:
            self._session = session
            if session is not None:
                self.context.backend = "selenium"
                self._start_error = None

    def set_driver_factory(self, factory: Optional[Callable[[], Any]]) -> None:
        self._driver_factory = factory

    def set_automation(self, enabled: Optional[bool]) -> None:
        self._automation_override = enabled

    def reset(self) -> None:
        with self._lock:
            session = self._session
            self._session = None
            self._start_error = None
            self.context = BrowserContext()
        if session is not None:
            try:
                session.driver.quit()
            except Exception:
                pass

    # -- session lifecycle ------------------------------------------------

    def _start_session(self) -> Optional[BrowserSession]:
        if not _SELENIUM:
            self._start_error = "selenium is not installed."
            return None
        try:
            from selenium import webdriver  # type: ignore
            from selenium.webdriver.firefox.options import Options  # type: ignore
            from selenium.webdriver.firefox.service import Service  # type: ignore
        except Exception as exc:
            self._start_error = f"selenium unavailable ({exc})."
            return None

        profile = str(getattr(self._cfg, "browser_profile_dir",
                              "data/browser_profile"))
        timeout = float(getattr(self._cfg, "browser_timeout", 10) or 10)
        shot_dir = str(getattr(self._cfg, "browser_screenshot_dir",
                               "data/screenshots"))
        try:
            os.makedirs(profile, exist_ok=True)
        except Exception:
            pass

        options = Options()
        try:
            options.profile = profile  # persistent visible profile
        except Exception:
            options.add_argument("-profile")
            options.add_argument(profile)
        options.set_preference("browser.shell.checkDefaultBrowser", False)
        options.set_preference("dom.disable_beforeunload", True)
        # reduce automation fingerprints — Google's reCAPTCHA "sorry" page
        # keys off navigator.webdriver and automation extensions
        options.set_preference("dom.webdriver.enabled", False)
        options.set_preference("useAutomationExtension", False)

        service_kwargs: Dict[str, Any] = {}
        driver_path = shutil.which("geckodriver")
        if driver_path:
            service_kwargs["executable_path"] = driver_path

        try:
            if self._driver_factory is not None:
                driver = self._driver_factory()
            else:
                service = Service(**service_kwargs) if service_kwargs else Service()
                driver = webdriver.Firefox(options=options, service=service)
            driver.set_page_load_timeout(timeout)
        except Exception as exc:
            self._start_error = str(exc)
            logger.warning("Could not start controlled Firefox: %s", exc)
            return None

        session = BrowserSession(driver, self.context, timeout=timeout,
                                 screenshot_dir=shot_dir)
        self._session = session
        self.context.backend = "selenium"
        self._start_error = None
        logger.info("Controlled Firefox session started (profile=%s)", profile)
        return session

    def ensure_session(self) -> tuple:
        """Return (session, error). Starts the session on first use."""
        with self._lock:
            if self._session is not None:
                return self._session, None
            if not self.automation_enabled:
                return None, "browser automation is turned off."
            session = self._start_session()
            if session is None:
                return None, (f"Browser automation unavailable: "
                              f"{self._start_error or 'unknown error'}")
            return session, None

    # -- fallback (default browser, no control) ---------------------------

    @staticmethod
    def _default_open(url: str) -> Dict[str, Any]:
        if not shutil.which("firefox"):
            return {"success": False, "error": "Firefox is not installed."}
        try:
            subprocess.Popen(["firefox", url])  # list args, no shell
        except Exception as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True, "url": url}

    def _fallback_open(self, url: str, phrase: str,
                       extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Open in the user's default browser; context tracked at URL level."""
        out = self._default_open(url)
        if out.get("success"):
            self.context.backend = "default"
            self.context.status = phrase
            self.context.state = "completed"
            self.context.last_action = phrase
            self.context.url = url
            self.context.site = detect_site(url)
            self.context.title = None
            self.context.updated_at = time.time()
            self.context.note_action(phrase, True, url)
            out["automated"] = False
            if extra:
                out.update(extra)
            audit_action("browser", f"{phrase} (default browser) -> {url}")
        else:
            self.context.state = "failed"
            self.context.last_error = out.get("error")
        return out

    # -- dispatch ---------------------------------------------------------

    def snapshot(self) -> Dict[str, Any]:
        data = self.context.to_dict()
        data["automation_enabled"] = self.automation_enabled
        data["session_active"] = self._session is not None
        if self._start_error and self._session is None:
            data["start_error"] = self._start_error
        return data

    def note_status(self, status: str, state: Optional[str] = None) -> None:
        """Publish a dashboard status phrase (thread-safe)."""
        with self._lock:
            self.context.status = status
            if state is not None:
                self.context.state = state
            self.context.updated_at = time.time()

    def execute(self, action: str, confirmed: bool = False,
                **params: Any) -> Dict[str, Any]:
        """Execute a validated browser action.

        Sensitive actions without confirmed=True return the standard
        requires_confirmation payload (same shape as the calendar tool).
        """
        action = (action or "").strip().lower()
        with self._lock:
            self.context.last_command = str(params.get("raw_text") or
                                             self.context.last_command or "")

            if action in SENSITIVE_ACTIONS and not confirmed:
                _, summary = SENSITIVE_ACTIONS[action]
                control = params.get("link_name") or _SENSITIVE_CONTROL[action]
                return {
                    "success": False,
                    "requires_confirmation": True,
                    "proposed_action": {
                        "arguments": {"action": action,
                                      "link_name": control,
                                      **({"site": params["site"]}
                                         if params.get("site") else {}),
                                      **({"query": params["query"]}
                                         if params.get("query") else {})},
                        "summary": f"{summary} (control '{control}')",
                    },
                }

            # status pipeline: UNDERSTANDING COMMAND → <phrase> → ACTION COMPLETED
            self.context.status = "UNDERSTANDING COMMAND"
            self.context.state = "running"
            self.context.updated_at = time.time()

            handler = getattr(self, f"_a_{action}", None)
            if handler is None:
                if action in SENSITIVE_ACTIONS:  # confirmed sensitive op
                    out = self._a_click_link(
                        {"link_name": params.get("link_name")
                         or _SENSITIVE_CONTROL[action]})
                else:
                    out = {"success": False,
                           "error": f"Unknown browser action: {action}"}
            else:
                out = handler(params)

            # window died mid-command → relaunch and replay once, so the
            # user sees success instead of "Search failed: Browser error…"
            if (self.auto_retry_dead and not out.get("success")
                    and not out.get("requires_confirmation")
                    and action in self._RETRY_ON_DEAD
                    and self._recover_if_dead(out)):
                logger.info("Browser window died during %r — "
                            "relaunching and retrying once", action)
                out = handler(params)

            if out.get("success") and not out.get("requires_confirmation"):
                self.context.status = "ACTION COMPLETED"
                self.context.state = "completed"
                self.context.last_error = None
                self.context.updated_at = time.time()
            elif not out.get("success"):
                # handlers that never touch the context still report honestly
                self.context.state = "failed"
                self.context.last_error = str(out.get("error", "unknown error"))
                self.context.updated_at = time.time()
                self._recover_if_dead(out)
            return out

    # dead WebDriver recovery -------------------------------------------

    _DEAD_SESSION_MARKERS = (
        "InvalidSessionIdException",
        "session deleted",
        "browser has been closed",
        "chrome not reachable",
        "Failed to decode response",
        "connection refused",
        "target window already closed",
        "page crash",
    )

    # actions that are self-contained (safe to replay on a fresh window)
    _RETRY_ON_DEAD = (
        "open_site", "open_url", "search", "open_result",
        "reload", "back", "forward",
    )

    def _recover_if_dead(self, out: Dict[str, Any]) -> bool:
        """Drop a dead WebDriver so the next command starts a fresh window.

        The Firefox window can be closed/crashed at any time (user, OOM,
        page crash). Without this, every later command would fail against
        the stale session forever.

        Returns True when a dead session was detected and dropped.
        """
        error = str(out.get("error", "") or "")
        if not any(marker in error for marker in self._DEAD_SESSION_MARKERS):
            return False
        session = self._session
        self._session = None
        self.context.backend = "none"
        self._start_error = None
        self.context.updated_at = time.time()
        if session is not None:
            try:
                session.driver.quit()  # best effort; already dead
            except Exception:
                pass
        logger.info("Controlled browser session was dead — recovered "
                    "(next command starts a new window)")
        return True

    # action handlers: each receives the params dict -----------------------

    def _need_session(self) -> tuple:
        session, err = self.ensure_session()
        if session is None:
            return None, (f"{err} I can open pages in Firefox, but I can't "
                          f"interact with them.")
        return session, None

    def _a_open_site(self, p: Dict[str, Any]) -> Dict[str, Any]:
        key = resolve_site(p.get("site")) or (p.get("site") or "")
        cfg = _SITES.get(key)
        if cfg is None:
            return {"success": False,
                    "error": f"Unknown site '{p.get('site')}'. Allowed: "
                             f"{', '.join(sorted(_SITES))}."}
        phrase = f"OPENING {key.upper()}"
        session, err = self._need_session()
        if session is None:
            return self._fallback_open(cfg["url"], phrase)
        return session.open_site(key)

    def _a_open_url(self, p: Dict[str, Any]) -> Dict[str, Any]:
        url = (p.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            return {"success": False,
                    "error": "Only http:// and https:// URLs are allowed."}
        parsed = urllib.parse.urlparse(url)
        if not parsed.netloc:
            return {"success": False,
                    "error": "Only http:// and https:// URLs are allowed."}
        phrase = "OPENING PAGE"
        session, err = self._need_session()
        if session is None:
            return self._fallback_open(url, phrase)
        return session.open_url(url, phrase=phrase)

    def _a_search(self, p: Dict[str, Any]) -> Dict[str, Any]:
        query = (p.get("query") or "").strip()
        if not query:
            return {"success": False, "error": "Missing search query."}
        site = resolve_site(p.get("site")) or p.get("site")
        engine = p.get("engine")
        # engine="google" is the tool default, not an explicit choice —
        # never let it override the retained current-site context.
        if not site and engine and str(engine).lower() != "google":
            site = resolve_site(engine) or engine
        if not site:
            site = self.context.site  # context retention: search where we are
        phrase_site = site or "google"
        phrase = f"SEARCHING {phrase_site.upper()}"
        session, err = self._need_session()
        if session is None:
            # default-browser fallback: build the search URL ourselves
            template = site_search_template(resolve_site(site) or "google") \
                or site_search_template("google")
            url = template.format(q=urllib.parse.quote_plus(query))
            used = detect_site(url) or "google"
            out = self._fallback_open(url, phrase,
                                      {"query": query, "engine": used,
                                       "used": used, "site": used})
            if out.get("success"):
                self.context.last_query = query
                self.context.last_engine = used
                self.context.results = []
            return out
        return session.search(query, site=site)

    def _a_repeat_search(self, p: Dict[str, Any]) -> Dict[str, Any]:
        session, err = self._need_session()
        if session is None:
            if not self.context.last_query:
                return {"success": False,
                        "error": "There is no previous search to repeat."}
            return self._a_search({"query": self.context.last_query,
                                   "site": self.context.last_engine})
        return session.repeat_search()

    def _simple(self, name: str, phrase: str):
        def _handler(p: Dict[str, Any]) -> Dict[str, Any]:
            session, err = self._need_session()
            if session is None:
                return {"success": False, "error": err}
            return getattr(session, name)()
        return _handler

    def _a_back(self, p): return self._simple("back", "GOING BACK")(p)
    def _a_forward(self, p): return self._simple("forward", "GOING FORWARD")(p)
    def _a_refresh(self, p): return self._simple("refresh", "REFRESHING PAGE")(p)
    def _a_home(self, p): return self._simple("home", "OPENING HOMEPAGE")(p)
    def _a_next_tab(self, p): return self._simple("next_tab", "NEXT TAB")(p)
    def _a_prev_tab(self, p): return self._simple("prev_tab", "PREVIOUS TAB")(p)

    def _a_new_tab(self, p: Dict[str, Any]) -> Dict[str, Any]:
        session, err = self._need_session()
        if session is None:
            return {"success": False, "error": err}
        return session.new_tab(p.get("url"))

    def _a_close_tab(self, p: Dict[str, Any]) -> Dict[str, Any]:
        session, err = self._need_session()
        if session is None:
            return {"success": False, "error": err}
        result = session.close_tab()
        if result.get("session_ended"):
            self._session = None
            self.context.backend = "none"
            self.context.status = "IDLE"
            self.context.state = "idle"
        return result

    def _a_switch_tab(self, p: Dict[str, Any]) -> Dict[str, Any]:
        session, err = self._need_session()
        if session is None:
            return {"success": False, "error": err}
        try:
            index = int(p.get("tab_index") or 0)
        except (TypeError, ValueError):
            return {"success": False, "error": "Invalid tab number."}
        return session.switch_tab(index)

    def _a_play(self, p: Dict[str, Any]) -> Dict[str, Any]:
        """"play believer on youtube": search YouTube, open the first video."""
        query = (p.get("query") or "").strip()
        if not query:
            return {"success": False, "error": "What should I play?"}
        found = self._a_search({"query": query, "site": "youtube"})
        if not found.get("success"):
            return found
        if self._session is None:
            # firefox <url> fallback: the results page is open, but nothing
            # can be clicked — say so instead of pretending it is playing
            return {**found, "success": True, "played": False, "query": query}
        out: Dict[str, Any] = {}
        for attempt in range(3):  # YouTube renders results a moment later
            out = self._a_open_result({"index": 1})
            if out.get("success"):
                break
            self.context.results = []
            time.sleep(1.5)
        if not out.get("success"):
            return {"success": False, "query": query,
                    "error": f"I searched YouTube for {query} but couldn't "
                             f"open a video: {out.get('error', 'no results')}"}
        title = str(out.get("title") or "").strip()
        if re.fullmatch(r"[\d:\s]*", title) or len(title) < 3:
            out["title"] = ""  # a thumbnail's duration ("3:25"), not a title
        return {**out, "played": True, "query": query}

    def _a_open_result(self, p: Dict[str, Any]) -> Dict[str, Any]:
        session, err = self._need_session()
        if session is None:
            return {"success": False, "error": err}
        try:
            index = int(p.get("index") or 1)
        except (TypeError, ValueError):
            return {"success": False, "error": "Invalid result number."}
        return session.open_result(index)

    def _a_click_link(self, p: Dict[str, Any]) -> Dict[str, Any]:
        session, err = self._need_session()
        if session is None:
            return {"success": False, "error": err}
        return session.click_link(str(p.get("link_name") or ""))

    def _a_scroll(self, p: Dict[str, Any]) -> Dict[str, Any]:
        session, err = self._need_session()
        if session is None:
            return {"success": False, "error": err}
        return session.scroll(str(p.get("direction") or "down"))

    def _a_read_page(self, p: Dict[str, Any]) -> Dict[str, Any]:
        session, err = self._need_session()
        if session is None:
            return {"success": False, "error": err}
        return session.read_page()

    def _a_screenshot(self, p: Dict[str, Any]) -> Dict[str, Any]:
        if (p.get("target") or "page") == "desktop":
            return self._desktop_screenshot()
        session, err = self._need_session()
        if session is None:
            return {"success": False, "error": err}
        return session.screenshot()

    def _a_zoom_in(self, p: Dict[str, Any]) -> Dict[str, Any]:
        session, err = self._need_session()
        if session is None:
            return {"success": False, "error": err}
        return session.zoom(+15)

    def _a_zoom_out(self, p: Dict[str, Any]) -> Dict[str, Any]:
        session, err = self._need_session()
        if session is None:
            return {"success": False, "error": err}
        return session.zoom(-15)

    def _desktop_screenshot(self) -> Dict[str, Any]:
        """Capture the Ubuntu desktop via an allowlisted screenshot tool."""
        import time as _time

        out_dir = str(getattr(self._cfg, "browser_screenshot_dir",
                              "data/screenshots"))
        os.makedirs(out_dir, exist_ok=True)
        path = os.path.join(out_dir, f"desktop_{int(_time.time() * 1000)}.png")
        candidates = [
            ["scrot", "-o", path],
            ["gnome-screenshot", "-f", path],
            ["xfce4-screenshooter", "-f", path],
        ]
        for cmd in candidates:
            if not shutil.which(cmd[0]):
                continue
            try:
                proc = subprocess.run(cmd, capture_output=True, timeout=15,
                                      shell=False)
                if os.path.exists(path):
                    audit_action("desktop_screenshot", path)
                    return {"success": True, "path": path,
                            "tool": cmd[0]}
                if proc.returncode != 0:
                    continue
            except Exception:
                continue
        return {"success": False,
                "error": "No screenshot tool available "
                         "(tried scrot, gnome-screenshot)."}


_manager: Optional[BrowserManager] = None
_manager_lock = threading.Lock()


def get_manager() -> BrowserManager:
    """Process-wide BrowserManager singleton."""
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = BrowserManager()
            _manager.auto_retry_dead = True  # self-heal in production
        return _manager
