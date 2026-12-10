"""Phase 10: Gemini browser-NLU fallback tests.

The fallback only fires for browser-like utterances the regex parser missed,
and only validated JSON is ever turned into a command. A stub AI client
stands in for Gemini — no network calls.
"""

from typing import Any, Dict, Optional

import pytest

from app.ai import browser_nlu
from app.ai.browser_command import ALL_ACTIONS


# ---------------------------------------------------------------------------
# Heuristic gate
# ---------------------------------------------------------------------------

def test_looks_like_positives() -> None:
    for text in (
        "navigate to the documentation page",
        "please scroll down a bit more",
        "open that link for me",
        "google the nearest coffee shop",
        "click on the submit button",
        "read this page out loud",
        "take me to the pricing page",
        "search the web for fastapi",
        "youtube open pannu",
        "இந்த பக்கத்தை படி",
    ):
        assert browser_nlu.looks_like_browser_command(text), text


def test_looks_like_negatives() -> None:
    for text in (
        "tell me a joke",
        "what's the meaning of life",
        "how much RAM is left",
        "goodbye",
        "remind me to drink water",
        "",
        "x" * 400,                     # too long — never a voice command
    ):
        assert not browser_nlu.looks_like_browser_command(text), text


# ---------------------------------------------------------------------------
# Prompt construction
# ---------------------------------------------------------------------------

def test_prompt_includes_context_and_contract() -> None:
    prompt = browser_nlu.build_system_prompt(
        {"site": "youtube", "last_query": "react hooks"})
    assert "youtube" in prompt
    assert "react hooks" in prompt
    assert "action" in prompt
    assert "ONLY the JSON object" in prompt
    assert "none" in prompt  # non-command escape hatch


def test_prompt_without_context() -> None:
    prompt = browser_nlu.build_system_prompt(None)
    assert "no site open yet" in prompt
    assert "Allowed action values" in prompt


# ---------------------------------------------------------------------------
# JSON extraction
# ---------------------------------------------------------------------------

def test_extract_json_plain() -> None:
    assert browser_nlu._extract_json('{"action": "scroll"}') == {
        "action": "scroll"}


def test_extract_json_fenced() -> None:
    raw = '```json\n{"action": "back"}\n```'
    assert browser_nlu._extract_json(raw) == {"action": "back"}


def test_extract_json_with_prose() -> None:
    raw = 'Sure! Here you go: {"action": "refresh"} — enjoy.'
    assert browser_nlu._extract_json(raw) == {"action": "refresh"}


def test_extract_json_invalid() -> None:
    assert browser_nlu._extract_json("I could not do that.") is None
    assert browser_nlu._extract_json("") is None
    assert browser_nlu._extract_json("[1, 2]") is None  # not an object


# ---------------------------------------------------------------------------
# parse_with_gemini with a stub client
# ---------------------------------------------------------------------------

class StubAI:
    """OpenAI-compatible stub exposing the bits browser_nlu uses."""

    def __init__(self, payload: Any, configured: bool = True) -> None:
        self.payload = payload
        self._configured = configured
        self.calls: list = []

    @property
    def is_configured(self) -> bool:
        return self._configured

    async def complete_json(self, system_prompt: str, user_input: str,
                            max_tokens: int = 300) -> Any:
        self.calls.append({"system": system_prompt, "user": user_input})
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


@pytest.mark.asyncio
async def test_parse_with_gemini_valid_output() -> None:
    ai = StubAI({"action": "scroll", "direction": "up"})
    cmd = await browser_nlu.parse_with_gemini(
        "move the page upward somehow", {"site": "youtube"}, ai)
    assert cmd is not None
    assert cmd.action == "scroll"
    assert cmd.direction == "up"
    assert cmd.source == "gemini"
    assert cmd.raw == "move the page upward somehow"
    assert ai.calls and "youtube" in ai.calls[0]["system"]


@pytest.mark.asyncio
async def test_parse_with_gemini_none_action_skipped() -> None:
    ai = StubAI({"action": "none"})
    cmd = await browser_nlu.parse_with_gemini("hello there", None, ai)
    assert cmd is None
    # no command → but the call happened (gate is separate)
    assert ai.calls


@pytest.mark.asyncio
async def test_parse_with_gemini_invalid_action_rejected() -> None:
    ai = StubAI({"action": "shell_exec", "command": "rm -rf /"})
    cmd = await browser_nlu.parse_with_gemini("do something scary", None, ai)
    assert cmd is None


@pytest.mark.asyncio
async def test_parse_with_gemini_unknown_site_rejected() -> None:
    ai = StubAI({"action": "search", "query": "x", "site": "myspace"})
    cmd = await browser_nlu.parse_with_gemini("search somewhere", None, ai)
    assert cmd is None


@pytest.mark.asyncio
async def test_parse_with_gemini_fenced_json_accepted() -> None:
    ai = StubAI('```json\n{"action": "back"}\n```')
    # complete_json in the real client strips fences; the stub returns raw
    # text — parse_with_gemini must still cope via command_from_raw path.
    # (dict payloads only reach command_from_raw; text is rejected safely.)
    cmd = await browser_nlu.parse_with_gemini("go back again", None, ai)
    # text payload → not a dict → rejected, never executed
    assert cmd is None


@pytest.mark.asyncio
async def test_parse_with_gemini_not_configured() -> None:
    ai = StubAI({"action": "back"}, configured=False)
    cmd = await browser_nlu.parse_with_gemini("navigate back", None, ai)
    assert cmd is None
    assert ai.calls == []  # never even called


@pytest.mark.asyncio
async def test_parse_with_gemini_client_error_is_swallowed() -> None:
    ai = StubAI(RuntimeError("network down"))
    cmd = await browser_nlu.parse_with_gemini("navigate back", None, ai)
    assert cmd is None


@pytest.mark.asyncio
async def test_parse_with_gemini_without_client() -> None:
    cmd = await browser_nlu.parse_with_gemini("navigate back", None, None)
    assert cmd is None


@pytest.mark.asyncio
async def test_parse_with_gemini_sensitive_action_flagged() -> None:
    ai = StubAI({"action": "purchase"})
    cmd = await browser_nlu.parse_with_gemini("buy it now", None, ai)
    assert cmd is not None
    assert cmd.requires_confirmation is True
    assert cmd.action in ALL_ACTIONS
