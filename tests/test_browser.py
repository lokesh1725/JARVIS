"""Tests for safe browser actions."""

import subprocess

import pytest

from app.system import browser


@pytest.fixture
def captured_popen(monkeypatch):
    calls = []

    def fake(cmd, *a, **k):
        calls.append(cmd)

        class P:
            pid = 1

        return P()

    monkeypatch.setattr(subprocess, "Popen", fake)
    return calls


def test_open_url_accepts_https(captured_popen) -> None:
    r = browser.open_url("https://example.com/page")
    assert r["success"] is True
    assert captured_popen[0] == ["firefox", "https://example.com/page"]


def test_open_url_rejects_dangerous_schemes() -> None:
    for url in ("file:///etc/passwd", "javascript:alert(1)", "ftp://x", "rm -rf /"):
        assert browser.open_url(url)["success"] is False


def test_open_url_requires_netloc() -> None:
    assert browser.open_url("https://")["success"] is False


def test_open_site_known(captured_popen) -> None:
    r = browser.open_site("GitHub")
    assert r["success"] is True
    assert "github.com" in captured_popen[0][1]


def test_open_site_unknown_rejected() -> None:
    r = browser.open_site("mysite")
    assert r["success"] is False
    assert "Unknown site" in r["error"]


def test_search_google_url(captured_popen) -> None:
    r = browser.search("FastAPI docs")
    assert r["success"] is True
    assert "google.com/search?q=FastAPI" in captured_popen[0][1]
    assert r["engine"] == "google"


def test_search_youtube_url(captured_popen) -> None:
    r = browser.search("react tutorial", engine="youtube")
    assert r["success"] is True
    assert "youtube.com/results?search_query=react" in captured_popen[0][1]


def test_search_empty_query_rejected() -> None:
    assert browser.search("  ")["success"] is False


def test_browser_action_dispatch(captured_popen) -> None:
    assert browser.browser_action("navigate", url="https://a.com")["success"] is True
    assert browser.browser_action("search", query="python")["success"] is True
    assert browser.browser_action("open_site", site="youtube")["success"] is True
    assert browser.browser_action("explode")["success"] is False


def test_advanced_automation_default_off() -> None:
    assert browser.advanced_automation_available() is False
