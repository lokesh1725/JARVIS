"""Phase 10: deterministic browser-command parser tests (EN / Tamil / Tanglish).

The parser is the first line of the NLU: fast, offline, zero API cost.
Anything it returns must already be validated against the action enum.
"""

from typing import Any, Dict, Optional

from app.ai.browser_command import (
    ALL_ACTIONS,
    BrowserCommand,
    command_from_raw,
    parse,
)


def p(text: str, ctx: Optional[Dict[str, Any]] = None) -> Optional[BrowserCommand]:
    return parse(text, ctx)


# ---------------------------------------------------------------------------
# Interruption / sensitive
# ---------------------------------------------------------------------------

def test_stop_reading() -> None:
    for text in ("stop reading", "stop", "halt", "stop speaking",
                 "நிறுத்து", "Jarvis stop reading the page"):
        cmd = p(text)
        assert cmd is not None, text
        assert cmd.action == "stop_reading"


def test_sensitive_actions_always_flagged() -> None:
    for text, action in (
        ("send the message", "send_message"),
        ("submit the form", "submit_form"),
        ("download the file", "download"),
        ("buy now", "purchase"),
        ("delete this item", "delete"),
        ("change my settings", "change_settings"),
    ):
        cmd = p(text)
        assert cmd is not None, text
        assert cmd.action == action, text
        assert cmd.requires_confirmation is True


# ---------------------------------------------------------------------------
# Tabs
# ---------------------------------------------------------------------------

def test_tab_commands() -> None:
    assert p("open a new tab").action == "new_tab"
    assert p("new tab").action == "new_tab"
    assert p("close the tab").action == "close_tab"
    assert p("close browser tab").action == "close_tab"
    assert p("close current tab").action == "close_tab"
    assert p("next tab").action == "next_tab"
    assert p("previous tab").action == "prev_tab"
    assert p("switch to tab 2").action == "switch_tab"
    assert p("switch to tab 2").tab_index == 2
    assert p("tab 3").tab_index == 3


# ---------------------------------------------------------------------------
# Navigation / page control
# ---------------------------------------------------------------------------

def test_navigation_commands() -> None:
    assert p("go back").action == "back"
    assert p("back").action == "back"
    assert p("go forward").action == "forward"
    assert p("refresh the page").action == "refresh"
    assert p("reload").action == "refresh"
    assert p("go home").action == "home"
    assert p("homepage").action == "home"


def test_zoom_commands() -> None:
    assert p("zoom in").action == "zoom_in"
    assert p("zoom out").action == "zoom_out"
    assert p("zoom in a bit").action == "zoom_in"


def test_scroll_commands() -> None:
    assert p("scroll down").direction == "down"
    assert p("scroll up").direction == "up"
    assert p("scroll to the top").direction == "top"
    assert p("scroll to the bottom").direction == "bottom"
    assert p("scroll").direction == "down"  # default


def test_read_page_commands() -> None:
    assert p("read the page").action == "read_page"
    assert p("read this").action == "read_page"
    assert p("show me the page").action == "read_page"


def test_screenshot_targets() -> None:
    assert p("take a screenshot").target == "desktop"
    assert p("screenshot").target == "desktop"
    assert p("take a page screenshot").target == "page"
    assert p("screenshot of the current page").target == "page"


def test_repeat_search() -> None:
    assert p("repeat the search").action == "repeat_search"
    assert p("search again").action == "repeat_search"
    assert p("மீண்டும் தேடு").action == "repeat_search"


# ---------------------------------------------------------------------------
# Search + context retention
# ---------------------------------------------------------------------------

def test_search_without_context_uses_google() -> None:
    cmd = p("search for fastapi docs")
    assert cmd.action == "search"
    assert cmd.query == "fastapi docs"
    assert cmd.site is None  # resolved at execution time (google default)


def test_search_inherits_context_site() -> None:
    cmd = p("search for react hooks", {"site": "youtube"})
    assert cmd.action == "search"
    assert cmd.query == "react hooks"
    assert cmd.site == "youtube"


def test_search_site_explicit_wins_over_context() -> None:
    cmd = p("search on github for flask", {"site": "youtube"})
    assert cmd.action == "search"
    assert cmd.site == "github"
    assert cmd.query == "flask"

    cmd2 = p("find react projects on youtube")
    assert cmd2.site == "youtube"
    assert cmd2.query == "react projects"


def test_search_tamil_and_tanglish() -> None:
    cmd = p("python thedu")
    assert cmd.action == "search"
    assert cmd.query == "python"

    cmd2 = p("youtube la react search pannu")
    assert cmd2.action == "search"
    assert cmd2.site == "youtube"
    assert cmd2.query == "react"

    cmd3 = p("wikipedia la india தேடு")
    assert cmd3.site == "wikipedia"
    assert cmd3.query == "india"


def test_bare_site_word_opens_not_searches() -> None:
    cmd = p("search youtube")  # bare registry word as the whole query
    assert cmd.action == "open_site"
    assert cmd.site == "youtube"


# ---------------------------------------------------------------------------
# Results / links
# ---------------------------------------------------------------------------

def test_open_result_variants() -> None:
    for text in ("open the first result", "click the second link",
                 "play the third video", "open 2nd result", "first result",
                 "முதல் result"):
        cmd = p(text)
        assert cmd is not None, text
        assert cmd.action == "open_result", text
        assert cmd.index >= 1


def test_open_result_rejects_non_numbers() -> None:
    assert p("open the banana") is None or p("open the banana").action != \
        "open_result"


def test_click_link() -> None:
    cmd = p("click subscribe button")
    assert cmd.action == "click_link"
    assert cmd.link_name == "subscribe button"
    assert cmd.requires_confirmation is False

    sensitive = p("click send")
    assert sensitive.action == "click_link"
    assert sensitive.requires_confirmation is True


# ---------------------------------------------------------------------------
# Open / go to
# ---------------------------------------------------------------------------

def test_open_known_sites() -> None:
    for text, key in (("open youtube", "youtube"), ("go to github", "github"),
                      ("visit wikipedia", "wikipedia"),
                      ("open the google", "google")):
        cmd = p(text)
        assert cmd is not None, text
        assert cmd.action == "open_site", text
        assert cmd.site == key, text


def test_open_urls() -> None:
    cmd = p("open example.com")
    assert cmd.action == "open_url"
    assert cmd.url == "https://example.com"

    cmd2 = p("open https://example.org/page")
    assert cmd2.action == "open_url"
    assert cmd2.url == "https://example.org/page"


def test_open_desktop_apps_returns_none() -> None:
    """Apps/folders belong to the launcher pipeline, not the browser."""
    assert p("open vscode") is None
    assert p("open my documents") is None
    assert p("open the terminal") is None


def test_open_tanglish() -> None:
    cmd = p("youtube open pannu")
    assert cmd.action == "open_site"
    assert cmd.site == "youtube"

    cmd2 = p("github திற")
    assert cmd2.action == "open_site"
    assert cmd2.site == "github"

    cmd3 = p("facebook open pannu")  # unknown single word → registry error
    assert cmd3.action == "open_site"
    assert cmd3.site == "facebook"


def test_wake_word_stripped() -> None:
    cmd = p("Jarvis, open youtube")
    assert cmd.action == "open_site"
    assert cmd.site == "youtube"


def test_unknown_text_returns_none() -> None:
    assert p("tell me a joke") is None
    assert p("") is None
    assert p("what is the meaning of life") is None


# ---------------------------------------------------------------------------
# Model output validation (shared with Gemini fallback)
# ---------------------------------------------------------------------------

def test_command_from_raw_valid() -> None:
    cmd = command_from_raw({"action": "search", "query": "python",
                            "site": "github"})
    assert cmd.action == "search"
    assert cmd.query == "python"
    assert cmd.site == "github"
    assert cmd.source == "gemini"


def test_command_from_raw_rejects_unknown_action() -> None:
    assert command_from_raw({"action": "rm_rf"}) is None
    assert command_from_raw({"action": "shell_exec"}) is None
    assert command_from_raw("not a dict") is None


def test_command_from_raw_rejects_unknown_site_for_search() -> None:
    assert command_from_raw({"action": "search", "query": "x",
                             "site": "myspace"}) is None


def test_command_from_raw_adds_https_and_validates() -> None:
    cmd = command_from_raw({"action": "open_url", "url": "example.com"})
    assert cmd.url == "https://example.com"
    assert command_from_raw({"action": "open_url",
                             "url": "javascript:alert(1)"}) is None


def test_command_from_raw_index_bounds() -> None:
    assert command_from_raw({"action": "open_result", "index": 0}) is None
    assert command_from_raw({"action": "open_result", "index": 999}) is None
    cmd = command_from_raw({"action": "open_result", "index": 3})
    assert cmd.index == 3
    assert command_from_raw({"action": "open_result"}).index == 1  # default


def test_command_from_raw_scroll_direction() -> None:
    assert command_from_raw({"action": "scroll",
                             "direction": "sideways"}) is None
    cmd = command_from_raw({"action": "scroll", "direction": "top"})
    assert cmd.direction == "top"


def test_command_from_raw_search_needs_query_or_context() -> None:
    assert command_from_raw({"action": "search"}) is None
    # context can supply the last query / site
    cmd = command_from_raw({"action": "search"},
                           context={"last_query": "hello", "site": "youtube"})
    assert cmd.query == "hello"
    assert cmd.site == "youtube"


def test_command_from_raw_marks_sensitive() -> None:
    cmd = command_from_raw({"action": "purchase"})
    assert cmd.requires_confirmation is True
    assert cmd.link_name  # default control name attached


def test_command_from_raw_click_needs_name() -> None:
    assert command_from_raw({"action": "click_link"}) is None
    cmd = command_from_raw({"action": "click_link", "link_name": "Save"})
    assert cmd.link_name == "Save"


def test_entities_roundtrip() -> None:
    cmd = BrowserCommand(action="open_result", index=2, source="regex",
                         raw="open the second result")
    again = BrowserCommand.from_entities(cmd.to_entities())
    assert again is not None
    assert again.action == "open_result"
    assert again.index == 2
    assert again.raw == "open the second result"


def test_action_enum_is_closed() -> None:
    assert "shell_exec" not in ALL_ACTIONS
    assert "exec" not in ALL_ACTIONS
    assert "search" in ALL_ACTIONS
    assert "screenshot" in ALL_ACTIONS
    # every parsed command is inside the enum
    for text in ("open youtube", "search for x", "scroll down",
                 "read the page", "send the message", "stop reading"):
        cmd = p(text)
        assert cmd is not None
        assert cmd.action in ALL_ACTIONS
