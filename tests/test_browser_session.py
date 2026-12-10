"""Phase 10: browser registry, context, session and manager tests.

A fake WebDriver is injected everywhere — no real browser is ever started
(conftest forces BROWSER_AUTOMATION=False and these tests inject fakes).
"""

import time
from typing import Any, Dict, List, Optional

import pytest

from app.system import browser
from app.system.browser_session import (
    BrowserContext,
    BrowserManager,
    BrowserSession,
    SearchResult,
    detect_site,
    get_manager,
    resolve_site,
    site_display,
    site_search_template,
    site_url,
)


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

def test_resolve_site_aliases() -> None:
    assert resolve_site("YouTube") == "youtube"
    assert resolve_site("you tube") == "youtube"
    assert resolve_site("yt") == "youtube"
    assert resolve_site("git hub") == "github"
    assert resolve_site("the google") == "google"
    assert resolve_site("கூகிள்") == "google"
    assert resolve_site("விக்கிபீடியா") == "wikipedia"
    assert resolve_site("mysite") is None
    assert resolve_site(None) is None


def test_site_helpers() -> None:
    assert site_url("github") == "https://github.com"
    assert site_url("nope") is None
    assert "{q}" in site_search_template("youtube")
    assert site_search_template("calendar") is None  # no search template
    assert site_display("youtube") == "YouTube"
    assert site_display("stackoverflow") == "Stack Overflow"
    assert site_display(None) == ""


def test_detect_site_ordering() -> None:
    assert detect_site("https://mail.google.com/mail/u/0/") == "gmail"
    assert detect_site("https://www.google.com/search?q=x") == "google"
    assert detect_site("https://www.youtube.com/watch?v=1") == "youtube"
    assert detect_site("https://example.com") is None
    assert detect_site(None) is None


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------

def test_context_note_action_caps_history() -> None:
    ctx = BrowserContext()
    for i in range(20):
        ctx.note_action(f"ACT {i}", True)
    assert len(ctx.recent_actions) == 12
    assert ctx.recent_actions[0]["action"] == "ACT 19"


def test_context_to_dict_shape() -> None:
    ctx = BrowserContext(status="OPENING GOOGLE", state="running")
    data = ctx.to_dict()
    for key in ("status", "state", "site", "url", "title", "tab_count",
                "last_action", "last_error", "results", "recent_actions"):
        assert key in data
    assert data["status"] == "OPENING GOOGLE"


# ---------------------------------------------------------------------------
# Fake WebDriver + session
# ---------------------------------------------------------------------------

class FakeSwitch:
    def __init__(self, driver: "FakeDriver") -> None:
        self._d = driver

    def window(self, handle: str) -> None:
        self._d.current_window_handle = handle
        self._d.current_url = f"https://example.com/{handle}"

    def new_window(self, kind: str = "tab") -> None:
        handle = f"h{len(self._d.window_handles) + 1}"
        self._d.window_handles.append(handle)
        self._d.current_window_handle = handle
        self._d.current_url = "about:blank"


class FakeDriver:
    """Minimal WebDriver double covering BrowserSession needs."""

    def __init__(self) -> None:
        self.current_url = "about:blank"
        self.title = ""
        self.window_handles: List[str] = ["h1"]
        self.current_window_handle = "h1"
        self.visited: List[str] = []
        self.scripts: List[Any] = []
        self.quit_called = False
        self.page_text = "Welcome to the fake page."
        self._switch = FakeSwitch(self)
        self.clickable: List[Dict[str, Any]] = []

    # navigation
    def get(self, url: str) -> None:
        self.visited.append(url)
        self.current_url = url
        self.title = "T " + url

    def back(self) -> None:
        self.current_url = "https://example.com/back"

    def forward(self) -> None:
        self.current_url = "https://example.com/forward"

    def refresh(self) -> None:
        self.scripts.append("refresh")

    def quit(self) -> None:
        self.quit_called = True

    def set_page_load_timeout(self, seconds: float) -> None:
        self.page_load_timeout = seconds

    def close(self) -> None:
        self.window_handles.remove(self.current_window_handle)
        if self.window_handles:
            self.current_window_handle = self.window_handles[0]

    @property
    def switch_to(self) -> FakeSwitch:
        return self._switch

    def execute_script(self, script: str, *args: Any) -> Any:
        self.scripts.append(script)
        if "innerText" in script:
            return self.page_text
        return None

    def save_screenshot(self, path: str) -> bool:
        with open(path, "wb") as fh:
            fh.write(b"\x89PNG fake")
        return True

    # elements
    def find_elements(self, by: str, sel: str) -> List[Any]:
        return []


def make_session(driver: Optional[FakeDriver] = None,
                 context: Optional[BrowserContext] = None,
                 screenshot_dir: Optional[str] = None) -> BrowserSession:
    return BrowserSession(driver or FakeDriver(),
                          context or BrowserContext(),
                          timeout=2.0,
                          screenshot_dir=screenshot_dir or "data/screenshots")


def test_session_open_site_updates_context() -> None:
    s = make_session()
    out = s.open_site("youtube")
    assert out["success"] is True
    assert s.driver.visited[-1] == "https://www.youtube.com"
    assert s.context.site == "youtube"
    assert s.context.state == "completed"
    # session-level status is the action phrase; ACTION COMPLETED is added
    # by the manager after dispatch
    assert s.context.status == "OPENING YOUTUBE"
    assert s.context.last_action == "OPENING YOUTUBE"


def test_session_search_tracks_query_and_results() -> None:
    s = make_session()
    out = s.search("fastapi", site="github")
    assert out["success"] is True
    assert out["used"] == "github"
    assert s.context.last_query == "fastapi"
    assert "github.com/search?q=fastapi" in s.driver.visited[-1]
    assert s.context.state == "completed"


def test_session_search_without_template_falls_back_to_google() -> None:
    s = make_session()
    out = s.search("javis", site="calendar")  # calendar has no search URL
    assert out["success"] is True
    assert out["used"] == "google"
    assert "google.com/search?q=javis" in s.driver.visited[-1]


def test_session_search_uses_context_site_when_bare() -> None:
    ctx = BrowserContext(site="youtube")
    s = make_session(context=ctx)
    out = s.search("react hooks")
    assert out["used"] == "youtube"
    assert "search_query=react" in s.driver.visited[-1]


def test_bing_in_site_registry() -> None:
    assert resolve_site("bing") == "bing"
    assert "bing.com/search" in (site_search_template("bing") or "")
    assert site_display("bing") == "Bing"


def test_search_falls_back_to_bing_when_google_serves_captcha() -> None:
    """Google's reCAPTCHA /sorry page must not swallow the search —
    the same query re-runs on Bing and the reply says why."""
    import urllib.parse as _up

    class SorryDriver(FakeDriver):
        def get(self, url: str) -> None:
            super().get(url)
            if "google.com/search" in url:
                # Google redirects automated browsers to /sorry/ CAPTCHA
                self.current_url = (
                    "https://www.google.com/sorry/index?continue="
                    + _up.quote(url, safe=""))

    s = make_session(driver=SorryDriver())
    out = s.search("gokul brahma")
    assert out["success"] is True
    assert out["used"] == "bing"
    assert out["captcha_fallback"] is True
    assert "robot check" in out["note"]
    assert "bing.com/search?q=gokul" in s.driver.visited[-1]
    assert s.context.last_engine == "bing"
    assert s.context.site == "bing"

    # repeat goes straight to Bing — no CAPTCHA loop
    out2 = s.repeat_search()
    assert out2["success"] is True
    assert out2["used"] == "bing"
    assert "bing.com/search?q=gokul" in s.driver.visited[-1]


def test_search_no_fallback_when_google_works() -> None:
    s = make_session()
    out = s.search("fastapi docs")
    assert out["success"] is True
    assert out["used"] == "google"
    assert "captcha_fallback" not in out
    assert "google.com/search?q=fastapi" in s.driver.visited[-1]


def test_session_back_forward_refresh_home() -> None:
    s = make_session()
    assert s.back()["success"] is True
    assert s.forward()["success"] is True
    assert s.refresh()["success"] is True
    home = s.home()
    assert home["success"] is True
    assert s.context.site in (None, "google") or "google" in s.driver.visited[-1]


def test_session_scroll_directions() -> None:
    s = make_session()
    for direction in ("up", "down", "top", "bottom"):
        out = s.scroll(direction)
        assert out["success"] is True
        assert out["direction"] == direction
    assert any("scrollBy" in str(x) or "scrollTo" in str(x)
               for x in s.driver.scripts)


def test_session_read_page_returns_text() -> None:
    s = make_session()
    s.driver.page_text = "Line one\n\nLine two"
    out = s.read_page()
    assert out["success"] is True
    assert out["text"] == "Line one\n\nLine two"
    assert out["truncated"] is False


def test_session_read_page_empty_is_honest_error() -> None:
    s = make_session()
    s.driver.page_text = ""
    out = s.read_page()
    assert out["success"] is False
    assert "no readable text" in out["error"]


def test_session_screenshot_writes_file(tmp_path) -> None:
    s = make_session(screenshot_dir=str(tmp_path))
    out = s.screenshot()
    assert out["success"] is True
    assert out["path"].startswith(str(tmp_path))


def test_session_zoom_bounds() -> None:
    s = make_session()
    assert s.zoom(10)["zoom"] == 110
    for _ in range(30):
        s.zoom(10)
    assert s.zoom(10)["zoom"] == 200  # capped
    for _ in range(40):
        s.zoom(-10)
    assert s.zoom(-10)["zoom"] == 50  # floored


def test_session_tabs_lifecycle() -> None:
    s = make_session()
    out = s.new_tab()
    assert out["success"] is True
    assert s.context.tab_count == 2
    assert s.context.tab_index == 2

    nxt = s.next_tab()
    assert nxt["success"] is True

    sw = s.switch_tab(1)
    assert sw["success"] is True
    assert s.context.tab_index == 1

    bad = s.switch_tab(9)
    assert bad["success"] is False

    closed = s.close_tab()
    assert closed["success"] is True
    assert s.context.tab_count == 1


def test_session_open_result_without_results_is_honest() -> None:
    s = make_session()
    out = s.open_result(1)
    assert out["success"] is False
    assert "couldn't find any results" in out["error"]


def test_session_open_result_navigates() -> None:
    s = make_session()
    s.context.results = [
        SearchResult(1, "First result", "https://example.com/1"),
        SearchResult(2, "Second result", "https://example.com/2"),
    ]
    out = s.open_result(2)
    assert out["success"] is True
    assert s.driver.visited[-1] == "https://example.com/2"
    assert out["title"] == "Second result"


def test_session_open_result_bad_index() -> None:
    s = make_session()
    s.context.results = [SearchResult(1, "Only", "https://example.com/1")]
    out = s.open_result(5)
    assert out["success"] is False
    assert "doesn't exist" in out["error"]


def test_session_timeout_normalized() -> None:
    class BoomDriver(FakeDriver):
        def get(self, url: str) -> None:
            from selenium.common.exceptions import TimeoutException
            raise TimeoutException("slow")

    s = make_session(driver=BoomDriver())
    out = s.open_url("https://example.com/slow")
    assert out["success"] is False
    assert "Timed out" in out["error"]
    assert s.context.state == "failed"
    assert s.context.last_error


# ---------------------------------------------------------------------------
# Manager: fallback, confirmation, status pipeline, injection
# ---------------------------------------------------------------------------

def test_manager_fallback_opens_firefox(monkeypatch) -> None:
    calls: List[List[str]] = []

    def fake_popen(cmd, *a, **k):
        calls.append(cmd)

        class P:
            pid = 1

        return P()

    import subprocess
    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    mgr = BrowserManager()
    mgr.set_automation(False)
    out = mgr.execute("open_site", site="google")
    assert out["success"] is True
    assert calls and calls[0][0] == "firefox"
    assert mgr.context.backend == "default"
    assert mgr.context.state == "completed"
    assert mgr.context.status == "ACTION COMPLETED"


def test_manager_sensitive_requires_confirmation() -> None:
    mgr = BrowserManager()
    mgr.set_automation(False)
    out = mgr.execute("send_message")
    assert out["success"] is False
    assert out["requires_confirmation"] is True
    assert out["proposed_action"]["summary"]
    # nothing executed
    assert mgr.context.state == "idle"


def test_manager_confirmed_sensitive_runs_click() -> None:
    mgr = BrowserManager()
    mgr.set_automation(False)
    out = mgr.execute("send_message", confirmed=True, link_name="Send")
    # no session → honest interactive error (not a crash, not silent)
    assert out["success"] is False
    assert mgr.context.state == "failed"
    assert mgr.context.last_error


def test_manager_status_pipeline() -> None:
    mgr = BrowserManager()
    mgr.set_automation(False)
    mgr.execute("open_site", site="github")
    assert mgr.context.status == "ACTION COMPLETED"
    assert mgr.context.state == "completed"
    assert mgr.context.last_action == "OPENING GITHUB"
    mgr.note_status("UNDERSTANDING COMMAND", "running")
    assert mgr.context.status == "UNDERSTANDING COMMAND"
    assert mgr.context.state == "running"


def test_manager_rejects_unknown_action() -> None:
    mgr = BrowserManager()
    out = mgr.execute("format_c")
    assert out["success"] is False
    assert "Unknown browser action" in out["error"]


def test_manager_driver_factory_injection() -> None:
    mgr = BrowserManager()
    mgr.set_automation(True)
    mgr.set_driver_factory(FakeDriver)
    session, err = mgr.ensure_session()
    assert err is None
    assert session is not None
    assert mgr.context.backend == "selenium"

    out = mgr.execute("open_site", site="wikipedia")
    assert out["success"] is True
    assert mgr.context.site == "wikipedia"
    assert mgr.context.status == "ACTION COMPLETED"

    # second call reuses the same window (no new driver)
    factory_calls = []
    mgr.set_driver_factory(lambda: factory_calls.append(1) or FakeDriver())
    session2, _ = mgr.ensure_session()
    assert session2 is session
    assert factory_calls == []

    snap = mgr.snapshot()
    assert snap["automation_enabled"] is True
    assert snap["session_active"] is True
    assert snap["backend"] == "selenium"

    driver = session.driver
    mgr.reset()
    assert driver.quit_called is True
    assert mgr.snapshot()["session_active"] is False


def test_manager_session_start_failure_falls_back() -> None:
    def broken_factory():
        raise RuntimeError("no display")

    mgr = BrowserManager()
    mgr.set_automation(True)
    mgr.set_driver_factory(broken_factory)
    session, err = mgr.ensure_session()
    assert session is None
    assert "unavailable" in err

    # with a monkeypatched default open we can still complete actions
    mgr._default_open = lambda url: {"success": True, "url": url}
    out = mgr.execute("open_site", site="google")
    assert out["success"] is True
    assert out.get("automated") is False


def test_manager_url_scheme_rejection() -> None:
    mgr = BrowserManager()
    mgr.set_automation(False)
    assert mgr.execute("open_url", url="javascript:alert(1)")["success"] is False
    assert mgr.execute("open_url", url="file:///etc/passwd")["success"] is False
    assert mgr.execute("open_url", url="https://")["success"] is False


def test_manager_recovers_from_dead_session() -> None:
    """A closed/crashed Firefox window must not brick later commands."""
    from selenium.common.exceptions import InvalidSessionIdException

    class DeadDriver(FakeDriver):
        def get(self, url: str) -> None:
            raise InvalidSessionIdException("session deleted")

    mgr = BrowserManager()
    mgr.set_automation(True)
    session = BrowserSession(DeadDriver(), mgr.context, timeout=2.0)
    mgr.set_session(session)

    out = mgr.execute("open_site", site="google")
    assert out["success"] is False
    assert "InvalidSessionId" in out["error"]
    # dead session dropped → dashboard shows no session, next command restarts
    assert mgr.snapshot()["session_active"] is False
    assert mgr.context.backend == "none"

    # next command with a healthy factory → fresh window, success
    mgr.set_driver_factory(FakeDriver)
    out2 = mgr.execute("open_site", site="google")
    assert out2["success"] is True
    assert mgr.snapshot()["session_active"] is True
    assert mgr.context.status == "ACTION COMPLETED"


def test_webdriver_error_keeps_detail_and_recovers_immediately() -> None:
    """The first dead-window failure must keep its real cause (not just
    the exception class) and trigger recovery right away."""
    from selenium.common.exceptions import WebDriverException

    class CrashDriver(FakeDriver):
        def get(self, url: str) -> None:
            raise WebDriverException(
                "Failed to decode response from marionette")

    mgr = BrowserManager()
    mgr.set_automation(True)
    mgr.set_session(BrowserSession(CrashDriver(), mgr.context, timeout=2.0))

    out = mgr.execute("open_site", site="google")
    assert out["success"] is False
    assert "Failed to decode response" in out["error"]
    # dead session dropped on the FIRST failure (not the next command)
    assert mgr.snapshot()["session_active"] is False
    assert mgr.context.backend == "none"


def test_manager_retries_nav_once_on_dead_window() -> None:
    """A window that dies mid-search relaunches and replays the command,
    so the user sees success instead of 'Search failed: Browser error'."""
    from selenium.common.exceptions import WebDriverException

    class CrashDriver(FakeDriver):
        def get(self, url: str) -> None:
            raise WebDriverException("The browser has been closed")

    mgr = BrowserManager()
    mgr.set_automation(True)
    mgr.auto_retry_dead = True
    mgr.set_session(BrowserSession(CrashDriver(), mgr.context, timeout=2.0))
    launches: list = []

    def factory() -> FakeDriver:
        launches.append(1)
        return FakeDriver()

    mgr.set_driver_factory(factory)

    out = mgr.execute("search", query="karuppu songs", engine="youtube")
    assert out["success"] is True
    assert len(launches) == 1  # exactly one relaunch + replay
    assert mgr.snapshot()["session_active"] is True
    assert mgr.context.status == "ACTION COMPLETED"
    assert mgr.context.last_error is None


def test_manager_no_retry_for_non_nav_action() -> None:
    """Click-type actions are not replayed on a fresh blank window."""
    from selenium.common.exceptions import InvalidSessionIdException

    class DeadDriver(FakeDriver):
        def get(self, url: str) -> None:
            raise InvalidSessionIdException("session deleted")

        def find_elements(self, by: str, sel: str) -> list:
            raise InvalidSessionIdException("session deleted")

    mgr = BrowserManager()
    mgr.set_automation(True)
    mgr.auto_retry_dead = True
    mgr.set_session(BrowserSession(DeadDriver(), mgr.context, timeout=2.0))
    launches: list = []
    mgr.set_driver_factory(lambda: launches.append(1) or FakeDriver())

    out = mgr.execute("click_link", link_name="some link")
    # not in the retry set → honest failure, no relaunch attempt
    assert out["success"] is False
    assert "InvalidSessionId" in out["error"]
    assert launches == []
    assert mgr.snapshot()["session_active"] is False


def test_singleton_manager_is_shared() -> None:
    assert get_manager() is get_manager()


# ---------------------------------------------------------------------------
# Public API delegation (browser.py)
# ---------------------------------------------------------------------------

def test_browser_action_extended_params(monkeypatch) -> None:
    import subprocess

    def fake_popen(cmd, *a, **k):
        class P:
            pid = 1

        return P()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    # legacy shapes still work
    assert browser.browser_action("navigate", url="https://a.com")["success"]
    # interactive-only action without a session → honest error, no crash
    scroll_out = browser.browser_action("scroll", direction="up")
    assert isinstance(scroll_out, dict) and "success" in scroll_out
    r = browser.browser_action("search", query="python", site="github")
    assert r["success"] is True
    assert "github.com/search" in r["url"]


def test_browser_search_engine_google_is_neutral(monkeypatch) -> None:
    """engine='google' (tool default) must not override retained context."""
    import subprocess

    calls: List[List[str]] = []

    def fake_popen(cmd, *a, **k):
        calls.append(cmd)

        class P:
            pid = 1

        return P()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    mgr = get_manager()
    mgr.set_automation(False)
    mgr.context.site = "youtube"  # retained context from an earlier command

    r = browser.search("some query")  # default engine="google"
    assert r["success"] is True
    assert "youtube.com/results" in calls[0][1]
