"""Tests for "play <song> on youtube" (parser, routing, engine, reply)."""

import subprocess

import pytest

from app.ai import browser_command as bc
from app.core.assistant import Assistant
from app.core.config import Settings
from app.core.intent_handler import IntentHandler
from app.system.browser_session import get_manager


# ------------------------------------------------------------ parser

@pytest.mark.parametrize("text,query", [
    ("play believer song on youtube", "believer"),
    ("play believer", "believer"),
    ("open youtube and play believer", "believer"),
    ("Jarvis, play arijit singh songs", "arijit singh"),
    ("put on lofi music on youtube", "lofi"),
    ("youtube la believer song podu", "believer"),
    ("believer paattu podu", "believer"),
    ("யூடியூப்ல ரஹ்மான் பாட்டு போடு", "ரஹ்மான்"),
])
def test_play_phrases(text, query) -> None:
    cmd = bc.parse(text)
    assert cmd is not None and cmd.action == "play"
    assert cmd.query == query and cmd.site == "youtube"


@pytest.mark.parametrize("text,action", [
    ("play the first video", "open_result"),
    ("play 2", "open_result"),
    ("play the second one", "open_result"),
    ("search for believer on youtube", "search"),
    ("open youtube", "open_site"),
])
def test_existing_commands_unchanged(text, action) -> None:
    assert bc.parse(text).action == action


@pytest.mark.parametrize("text", ["play it", "play video", "play", "play again"])
def test_play_without_a_song_is_not_a_play_command(text) -> None:
    cmd = bc.parse(text)
    assert cmd is None or cmd.action != "play"


def test_intent_routes_play_before_open_app() -> None:
    h = IntentHandler()
    intent, entities = h.classify_intent("open youtube and play believer")
    assert intent == "browser" and entities["action"] == "play"
    assert entities["query"] == "believer"
    assert h.classify_intent("open youtube")[0] == "open_app"  # unchanged


def test_gemini_play_needs_a_query() -> None:
    ok = bc.command_from_raw({"action": "play", "query": "believer"})
    assert ok.action == "play" and ok.site == "youtube"
    assert bc.command_from_raw({"action": "play"}) is None


# ------------------------------------------------------------ engine

class FakeSession:
    pass


@pytest.fixture
def manager(monkeypatch):
    m = get_manager()
    calls = []

    def fake_search(p):
        calls.append(("search", p))
        return {"success": True, "site": "youtube", "used": "youtube"}

    monkeypatch.setattr(m, "_a_search", fake_search)
    monkeypatch.setattr("app.system.browser_session.time.sleep", lambda s: None)
    m.calls = calls
    return m


def test_play_searches_youtube_then_opens_first_video(manager, monkeypatch) -> None:
    manager._session = FakeSession()
    monkeypatch.setattr(manager, "_a_open_result", lambda p: (
        manager.calls.append(("open_result", p)) or
        {"success": True, "title": "Imagine Dragons - Believer",
         "url": "https://www.youtube.com/watch?v=x"}))
    out = manager._a_play({"query": "believer"})
    assert manager.calls == [("search", {"query": "believer", "site": "youtube"}),
                             ("open_result", {"index": 1})]
    assert out["played"] is True and out["title"] == "Imagine Dragons - Believer"


def test_play_retries_while_results_load(manager, monkeypatch) -> None:
    manager._session = FakeSession()
    answers = iter([{"success": False, "error": "no results"},
                    {"success": True, "title": "3:25"}])
    monkeypatch.setattr(manager, "_a_open_result", lambda p: next(answers))
    out = manager._a_play({"query": "believer"})
    assert out["success"] is True and out["played"] is True
    assert out["title"] == ""  # a duration is not a title


def test_play_gives_up_honestly(manager, monkeypatch) -> None:
    manager._session = FakeSession()
    monkeypatch.setattr(manager, "_a_open_result",
                        lambda p: {"success": False, "error": "no results"})
    out = manager._a_play({"query": "believer"})
    assert out["success"] is False
    assert "couldn't open a video" in out["error"]


def test_play_without_browser_control_says_so(manager) -> None:
    manager._session = None  # firefox <url> fallback
    out = manager._a_play({"query": "believer"})
    assert out["success"] is True and out["played"] is False


def test_play_needs_a_query(manager) -> None:
    assert manager._a_play({"query": "  "})["success"] is False


# ------------------------------------------------------------ assistant reply

@pytest.fixture
def assistant(monkeypatch):
    monkeypatch.setattr(subprocess, "Popen",
                        lambda *a, **k: type("P", (), {"pid": 1})())
    s = Settings()
    s.openai_api_key = ""
    return Assistant(settings=s, memory=None)


@pytest.mark.asyncio
async def test_reply_when_playing(assistant, monkeypatch) -> None:
    monkeypatch.setattr(
        get_manager(), "execute",
        lambda action, confirmed=False, **p: {"success": True, "played": True,
                                              "title": "Believer", "query": "believer"})
    r = await assistant.process("play believer song on youtube")
    assert r.intent == "browser"
    assert r.text == "Playing Believer on YouTube."


@pytest.mark.asyncio
async def test_reply_without_browser_control(assistant) -> None:
    # tests run with BROWSER_AUTOMATION=False → plain firefox fallback
    r = await assistant.process("play believer song on youtube")
    assert r.text == ("I opened YouTube results for believer, but I can't "
                      "press play without browser control.")
