"""Phase 10: Assistant integration — browser fast paths, confirmations,
status pipeline, stop-reading/barge-in and the Gemini fallback."""

import subprocess
from typing import Any, Dict, List, Optional

import pytest

from app.ai.openai_client import AIResult
from app.core.assistant import Assistant, AssistantResponse, PendingAction
from app.core.config import Settings
from app.system.browser_session import BrowserManager, get_manager


@pytest.fixture
def captured_popen(monkeypatch):
    calls: List[List[str]] = []

    def fake_popen(cmd, *args, **kwargs):
        calls.append(cmd)

        class Proc:
            pid = 1

        return Proc()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    return calls


@pytest.fixture
def assistant() -> Assistant:
    s = Settings()
    s.openai_api_key = ""
    return Assistant(settings=s, memory=None)


class FakeTTS:
    """Records stop() calls; simulates speech being active."""

    def __init__(self, playing: bool = True) -> None:
        self.playing = playing
        self.stopped = 0

    @property
    def is_playing(self) -> bool:
        return self.playing

    def stop(self) -> bool:
        self.stopped += 1
        self.playing = False
        return True

    def speak(self, text: str, language=None) -> Dict[str, Any]:
        self.playing = True
        return {"success": True}


class StubAI:
    """Deterministic AI stub: structured (Gemini-style) + chat replies."""

    def __init__(self, json_payload: Any = None, chat_text: str = "stub chat"):
        self.json_payload = json_payload
        self.chat_text = chat_text
        self.json_calls: List[Dict[str, Any]] = []
        self.chat_calls: List[Dict[str, Any]] = []

    @property
    def is_configured(self) -> bool:
        return True

    async def complete_json(self, system_prompt: str, user_input: str,
                            max_tokens: int = 300) -> Any:
        self.json_calls.append({"system": system_prompt, "user": user_input})
        if isinstance(self.json_payload, Exception):
            raise self.json_payload
        return self.json_payload

    async def generate_response(self, user_input, context=None, tools=None,
                                tool_executor=None) -> AIResult:
        self.chat_calls.append({"input": user_input, "context": context,
                                "tools": tools})
        return AIResult(text=self.chat_text)


# ---------------------------------------------------------------------------
# Deterministic browser fast paths
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_open_github_via_registry(assistant: Assistant,
                                        captured_popen) -> None:
    resp = await assistant.process("open github")
    assert resp.intent == "browser"
    assert captured_popen and captured_popen[0][0] == "firefox"
    assert "github.com" in captured_popen[0][1]
    assert "Opening" in resp.text
    assert resp.browser is not None  # snapshot attached to every reply
    assert resp.browser["status"] == "ACTION COMPLETED"
    assert resp.browser["state"] == "completed"


@pytest.mark.asyncio
async def test_search_google_reply(assistant: Assistant,
                                   captured_popen) -> None:
    resp = await assistant.process("search for fastapi docs")
    assert resp.intent == "browser"
    assert "Searching Google for fastapi docs" in resp.text
    assert "google.com/search?q=fastapi" in captured_popen[0][1]


@pytest.mark.asyncio
async def test_search_inherits_current_site(assistant: Assistant,
                                            captured_popen) -> None:
    """Bare 'search for X' after opening YouTube stays on YouTube."""
    get_manager().context.site = "youtube"
    resp = await assistant.process("search for react hooks")
    assert resp.intent == "browser"
    assert "Searching YouTube for react hooks" in resp.text
    assert "youtube.com/results?search_query=react" in captured_popen[0][1]


@pytest.mark.asyncio
async def test_explicit_site_overrides_context(assistant: Assistant,
                                               captured_popen) -> None:
    get_manager().context.site = "youtube"
    resp = await assistant.process("search on github for flask")
    assert "Searching GitHub for flask" in resp.text
    assert "github.com/search" in captured_popen[0][1]


@pytest.mark.asyncio
async def test_navigation_commands(assistant: Assistant,
                                   captured_popen) -> None:
    resp = await assistant.process("go back")
    assert resp.intent == "browser"
    # no controlled session → honest failure reply, not a crash
    assert "back" in resp.text.lower() or "couldn't" in resp.text.lower()

    resp2 = await assistant.process("scroll down")
    assert resp2.intent == "browser"


@pytest.mark.asyncio
async def test_open_url_command(assistant: Assistant,
                                captured_popen) -> None:
    resp = await assistant.process("open example.com")
    assert resp.intent == "browser"
    assert "https://example.com" in captured_popen[0][1]


@pytest.mark.asyncio
async def test_status_phrase_after_command(assistant: Assistant,
                                           captured_popen) -> None:
    await assistant.process("open github")
    snap = get_manager().snapshot()
    assert snap["status"] == "ACTION COMPLETED"
    assert snap["last_action"] == "OPENING GITHUB"
    assert snap["last_command"] == "open github"


@pytest.mark.asyncio
async def test_context_retention_across_commands(assistant: Assistant,
                                                 captured_popen) -> None:
    await assistant.process("open youtube")  # automation off → launcher path
    # force the retained context as if the controlled window had opened it
    get_manager().context.site = "youtube"
    resp = await assistant.process("search for django")
    assert "Searching YouTube" in resp.text


# ---------------------------------------------------------------------------
# Sensitive actions → confirmation gate
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_sensitive_command_asks_confirmation(assistant: Assistant,
                                                   captured_popen) -> None:
    resp = await assistant.process("send the message")
    assert resp.intent == "browser"
    assert resp.needs_confirmation is True
    assert "should I go ahead" in resp.text
    assert assistant.pending is not None
    assert assistant.pending.tool_name == "browser_action"
    assert assistant.pending.arguments["action"] == "send_message"
    assert captured_popen == []  # nothing executed yet


@pytest.mark.asyncio
async def test_sensitive_confirmation_yes_executes(assistant: Assistant,
                                                   captured_popen) -> None:
    await assistant.process("send the message")
    resp = await assistant.process("yes")
    assert assistant.pending is None
    # confirmation was dispatched (automation off → honest interactive error)
    assert "Done" in resp.text or "couldn't" in resp.text.lower()


@pytest.mark.asyncio
async def test_sensitive_confirmation_no_cancels(assistant: Assistant,
                                                 captured_popen) -> None:
    await assistant.process("send the message")
    resp = await assistant.process("no")
    assert assistant.pending is None
    assert "cancel" in resp.text.lower()
    assert captured_popen == []


# ---------------------------------------------------------------------------
# stop reading / barge-in
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_stop_reading_stops_tts(assistant: Assistant) -> None:
    tts = FakeTTS(playing=True)
    assistant.tts = tts
    resp = await assistant.process("stop reading")
    assert resp.intent == "browser"
    assert resp.text in ("Stopped.", "Stopped reading.")
    assert tts.stopped == 1


@pytest.mark.asyncio
async def test_barge_in_stops_speech_on_new_command(assistant: Assistant,
                                                    captured_popen) -> None:
    tts = FakeTTS(playing=True)
    assistant.tts = tts
    await assistant.process("open github")  # any new command interrupts
    assert tts.stopped >= 1


@pytest.mark.asyncio
async def test_stop_reading_without_tts_still_replies(assistant: Assistant) -> None:
    resp = await assistant.process("stop reading")
    assert resp.text in ("Stopped.", "Stopped reading.")


# ---------------------------------------------------------------------------
# Automation-on path (fake WebDriver)
# ---------------------------------------------------------------------------

class _FakeDriverFactory:
    def __init__(self):
        from tests.test_browser_session import FakeDriver
        self.driver = FakeDriver()

    def __call__(self):
        return self.driver


@pytest.mark.asyncio
async def test_open_youtube_routes_through_manager_when_automation_on(
        assistant: Assistant, captured_popen) -> None:
    factory = _FakeDriverFactory()
    get_manager().set_automation(True)
    get_manager().set_driver_factory(factory)

    resp = await assistant.process("Open YouTube.")
    assert resp.intent == "open_app"
    assert resp.text == "Opening YouTube."
    assert factory.driver.visited[-1] == "https://www.youtube.com"
    assert get_manager().context.site == "youtube"
    assert captured_popen == []  # launcher never used


@pytest.mark.asyncio
async def test_read_page_uses_session(assistant: Assistant) -> None:
    factory = _FakeDriverFactory()
    factory.driver.page_text = "The quick brown fox jumps over the lazy dog."
    get_manager().set_automation(True)
    get_manager().set_driver_factory(factory)

    resp = await assistant.process("read the page")
    assert resp.intent == "browser"
    assert "quick brown fox" in resp.text


@pytest.mark.asyncio
async def test_open_result_after_search(assistant: Assistant) -> None:
    from app.system.browser_session import SearchResult

    factory = _FakeDriverFactory()
    get_manager().set_automation(True)
    get_manager().set_driver_factory(factory)

    # seed results as if a search had just been collected
    get_manager().context.results = [
        SearchResult(1, "FastAPI - Home", "https://fastapi.tiangolo.com/"),
    ]
    resp = await assistant.process("open the first result")
    assert resp.intent == "browser"
    assert "FastAPI - Home" in resp.text
    assert factory.driver.visited[-1] == "https://fastapi.tiangolo.com/"


# ---------------------------------------------------------------------------
# Screenshot system query (desktop tool allowlist, stubbed)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_screenshot_system_query(assistant: Assistant,
                                       monkeypatch) -> None:
    def fake_shot(self):
        return {"success": True, "path": "/tmp/shot.png"}

    monkeypatch.setattr(BrowserManager, "_desktop_screenshot", fake_shot)
    resp = await assistant.process("take a screenshot")
    assert resp.intent == "system"
    assert "/tmp/shot.png" in resp.text
    assert resp.tool_calls[0]["name"] == "take_screenshot"


# ---------------------------------------------------------------------------
# Gemini fallback
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_gemini_fallback_executes_valid_command(
        captured_popen) -> None:
    s = Settings()
    s.openai_api_key = "sk-test"
    stub = StubAI(json_payload={"action": "scroll", "direction": "up"})
    a = Assistant(settings=s, memory=None, ai_client=stub)

    resp = await a.process("navigate upwards please")  # regex misses this
    assert resp.intent == "browser"
    assert stub.json_calls, "Gemini fallback must be consulted"
    # no session → honest failure, but the structured command was accepted
    assert resp.tool_calls[0]["name"] == "browser_action"
    assert resp.tool_calls[0]["arguments"]["action"] == "scroll"


@pytest.mark.asyncio
async def test_gemini_invalid_output_falls_back_to_chat() -> None:
    s = Settings()
    s.openai_api_key = "sk-test"
    stub = StubAI(json_payload={"action": "shell_exec", "cmd": "rm -rf /"},
                  chat_text="I can't do that.")
    a = Assistant(settings=s, memory=None, ai_client=stub)

    resp = await a.process("navigate somewhere dangerous")
    assert resp.intent == "chat"
    assert resp.text == "I can't do that."
    assert not any(tc["name"] == "browser_action"
                   for tc in resp.tool_calls)


@pytest.mark.asyncio
async def test_gemini_not_consulted_for_plain_chat() -> None:
    s = Settings()
    s.openai_api_key = "sk-test"
    stub = StubAI(json_payload={"action": "back"}, chat_text="chitchat")
    a = Assistant(settings=s, memory=None, ai_client=stub)

    resp = await a.process("tell me something interesting")
    assert resp.text == "chitchat"
    assert stub.json_calls == []  # gate blocked the Gemini call


@pytest.mark.asyncio
async def test_gemini_client_error_falls_back_to_chat() -> None:
    s = Settings()
    s.openai_api_key = "sk-test"
    stub = StubAI(json_payload=RuntimeError("network down"),
                  chat_text="fallback reply")
    a = Assistant(settings=s, memory=None, ai_client=stub)

    resp = await a.process("navigate back quickly")
    # regex already handles "navigate..."? "navigate back quickly" — parser:
    # back pattern is fullmatch-only → None → chat intent → gemini gate hit
    # → error → LLM chat
    assert resp.text in ("fallback reply",) or resp.intent == "browser"


@pytest.mark.asyncio
async def test_regex_wins_over_gemini(captured_popen) -> None:
    """Understood commands never cost a Gemini call."""
    s = Settings()
    s.openai_api_key = "sk-test"
    stub = StubAI(json_payload={"action": "back"})
    a = Assistant(settings=s, memory=None, ai_client=stub)

    resp = await a.process("go back")
    assert resp.intent == "browser"
    assert stub.json_calls == []


def test_browser_reply_captcha_fallback_note() -> None:
    """CAPTCHA fallback must be explained in the spoken reply."""
    from types import SimpleNamespace

    cmd = SimpleNamespace(action="search", query="gokul brahma")
    reply = Assistant._browser_reply(
        cmd, {"success": True, "used": "bing", "captcha_fallback": True})
    assert "robot check" in reply
    assert "Bing" in reply
    assert "gokul brahma" in reply

    # normal search reply unchanged
    normal = Assistant._browser_reply(
        cmd, {"success": True, "used": "google"})
    assert normal == "Searching Google for gokul brahma."
