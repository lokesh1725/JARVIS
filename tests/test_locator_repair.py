"""Tests for the Gemini locator-repair wrapper.

No real browser and no network: a fake driver exposes page_source, and a
stub AI client stands in for Gemini (same pattern as test_browser_nlu.py).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import pytest
from selenium.common.exceptions import (
    NoSuchElementException,
    TimeoutException,
    WebDriverException,
)

from app.system.locator_repair import (
    build_repair_prompt,
    execute_with_locator_repair,
    parse_repaired_locator,
)

# ---------------------------------------------------------------------------
# Doubles
# ---------------------------------------------------------------------------

ORIGINAL: Tuple[str, str] = ("css selector", "#missing-button")
REPAIRED: Tuple[str, str] = ("css selector", "#save")


class FakeDriver:
    """Minimal WebDriver double — the wrapper only reads page_source."""

    def __init__(self, page_source: str = "<html><body><button id='save'>"
                                          "Save</button></body></html>") -> None:
        self.page_source = page_source


class FlakyAction:
    """Action that fails with `error` until it sees the repaired locator."""

    def __init__(self, error: BaseException, wanted: Tuple[str, str],
                 error2: Optional[BaseException] = None) -> None:
        self.error = error
        self.error2 = error2  # raised from the 2nd call onward, if given
        self.wanted = wanted
        self.calls: List[Tuple[str, str]] = []

    def __call__(self, driver: Any, by: str, value: str) -> str:
        self.calls.append((by, value))
        if (by, value) == self.wanted:
            return "element-found"
        if self.error2 is not None and len(self.calls) > 1:
            raise self.error2
        raise self.error


class StubAI:
    """OpenAI-compatible stub exposing the bits the wrapper uses."""

    def __init__(self, payload: Any) -> None:
        self.payload = payload
        self.calls: List[Dict[str, Any]] = []

    @property
    def is_configured(self) -> bool:
        return True

    async def complete_json(self, system_prompt: str, user_input: str,
                            max_tokens: int = 300,
                            user_limit: int = 500) -> Any:
        self.calls.append({"system": system_prompt, "user": user_input,
                           "max_tokens": max_tokens,
                           "user_limit": user_limit})
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


def _repair_payload(by: str = "css selector", value: str = "#save") -> Dict[str, Any]:
    return {"locator": {"by": by, "value": value}}


# ---------------------------------------------------------------------------
# parse_repaired_locator (validation gate)
# ---------------------------------------------------------------------------

def test_parse_accepts_nested_and_flat_shapes() -> None:
    assert parse_repaired_locator(_repair_payload()) == ("css selector", "#save")
    assert parse_repaired_locator({"by": "xpath", "value": "//button[@id='s']"}) \
        == ("xpath", "//button[@id='s']")


def test_parse_rejects_disallowed_strategies() -> None:
    # only xpath / css selector may come back from Gemini
    assert parse_repaired_locator({"by": "link text", "value": "Save"}) is None
    assert parse_repaired_locator({"by": "id", "value": "save"}) is None
    assert parse_repaired_locator({"by": "javascript", "value": "x()"}) is None


def test_parse_rejects_garbage() -> None:
    assert parse_repaired_locator(None) is None
    assert parse_repaired_locator({"action": "none"}) is None
    assert parse_repaired_locator({"by": "xpath"}) is None          # no value
    assert parse_repaired_locator({"by": "", "value": "x"}) is None  # no by
    assert parse_repaired_locator("not json at all") is None
    # fenced / prose-wrapped JSON still parses
    assert parse_repaired_locator('```json\n{"by":"css","value":"#a"}\n```') \
        == ("css selector", "#a")


def test_parse_rejects_oversized_value() -> None:
    assert parse_repaired_locator({"by": "xpath", "value": "//x" * 500}) is None


# ---------------------------------------------------------------------------
# Wrapper: happy paths
# ---------------------------------------------------------------------------

async def test_action_succeeds_without_touching_gemini() -> None:
    ai = StubAI(_repair_payload())
    action = FlakyAction(NoSuchElementException("nope"), wanted=ORIGINAL)
    state: Dict[str, Any] = {}

    out = await execute_with_locator_repair(
        FakeDriver(), action, ORIGINAL, state=state, ai_client=ai)

    assert out == "element-found"
    assert action.calls == [ORIGINAL]          # only the first attempt
    assert ai.calls == []                      # no Gemini call needed
    assert state == {}                         # state untouched


async def test_repair_updates_state_and_retries_once() -> None:
    ai = StubAI(_repair_payload())
    action = FlakyAction(NoSuchElementException("button gone"), wanted=REPAIRED)
    state: Dict[str, Any] = {}

    out = await execute_with_locator_repair(
        FakeDriver(), action, ORIGINAL, state=state, ai_client=ai,
        description="click save")

    assert out == "element-found"
    assert action.calls == [ORIGINAL, REPAIRED]  # original + exactly one retry
    assert len(ai.calls) == 1

    # script state holds the corrected locator for future runs
    entry = state["repairs"]["css selector=#missing-button"]
    assert (entry["by"], entry["value"]) == REPAIRED
    assert entry["description"] == "click save"
    last = state["last_repair"]
    assert last["original"]["value"] == "#missing-button"
    assert last["repaired"]["value"] == "#save"


async def test_prompt_carries_dom_and_stack_trace() -> None:
    ai = StubAI(_repair_payload())
    action = FlakyAction(TimeoutException("page load timed out"), wanted=REPAIRED)
    driver = FakeDriver(page_source="<html><body>DOM-MARKER-42</body></html>")

    await execute_with_locator_repair(
        driver, action, ORIGINAL, state={}, ai_client=ai)

    sent = ai.calls[0]
    assert "DOM-MARKER-42" in sent["user"]          # page DOM shipped
    assert "Traceback (most recent call last)" in sent["user"]  # stack trace
    assert "TimeoutException" in sent["user"]       # error message
    assert "#missing-button" in sent["user"]        # failing locator
    assert "xpath" in sent["system"] and "css selector" in sent["system"]
    # DOM cap respected (payload grew past the default 500-char client cap)
    assert sent["user_limit"] > 500


async def test_timeout_exception_also_triggers_repair() -> None:
    ai = StubAI({"by": "xpath", "value": "//button[@id='save']"})
    action = FlakyAction(TimeoutException("timed out"),
                         wanted=("xpath", "//button[@id='save']"))

    out = await execute_with_locator_repair(
        FakeDriver(), action, ORIGINAL, state={}, ai_client=ai)

    assert out == "element-found"
    assert action.calls[-1] == ("xpath", "//button[@id='save']")


async def test_state_is_optional() -> None:
    ai = StubAI(_repair_payload())
    action = FlakyAction(NoSuchElementException("x"), wanted=REPAIRED)

    out = await execute_with_locator_repair(
        FakeDriver(), action, ORIGINAL, ai_client=ai)  # no state kwarg

    assert out == "element-found"
    assert len(action.calls) == 2


# ---------------------------------------------------------------------------
# Wrapper: failure paths — always the original exception
# ---------------------------------------------------------------------------

async def test_retry_failure_reraises_original_with_note() -> None:
    ai = StubAI(_repair_payload())
    # first failure: original locator; second failure: repaired locator
    action = FlakyAction(
        NoSuchElementException("first failure: button gone"),
        wanted=("css selector", "#never-matches"),
        error2=NoSuchElementException("second failure: still missing"),
    )
    state: Dict[str, Any] = {}

    with pytest.raises(NoSuchElementException) as excinfo:
        await execute_with_locator_repair(
            FakeDriver(), action, ORIGINAL, state=state, ai_client=ai,
            description="click save")

    # the ORIGINAL first-attempt exception is what gets raised
    assert "first failure" in str(excinfo.value)
    assert "second failure" not in str(excinfo.value)
    notes = getattr(excinfo.value, "__notes__", [])
    assert notes and "also failed" in notes[0]
    assert "second failure" in notes[0]      # retry detail lives in the note
    assert "#save" in notes[0]
    assert len(action.calls) == 2            # one retry only
    # the repair itself was still recorded for inspection
    assert state["last_repair"]["repaired"]["value"] == "#save"


async def test_unconfigured_client_reraises_without_retry() -> None:
    class Unconfigured:
        is_configured = False

        async def complete_json(self, *a: Any, **k: Any) -> None:
            raise AssertionError("must not be called")

    action = FlakyAction(NoSuchElementException("gone"), wanted=REPAIRED)

    with pytest.raises(NoSuchElementException):
        await execute_with_locator_repair(
            FakeDriver(), action, ORIGINAL, ai_client=Unconfigured())

    assert action.calls == [ORIGINAL]   # no retry without a repaired locator


async def test_gemini_failure_reraises_without_retry() -> None:
    ai = StubAI(RuntimeError("network down"))
    action = FlakyAction(NoSuchElementException("gone"), wanted=REPAIRED)

    with pytest.raises(NoSuchElementException):
        await execute_with_locator_repair(
            FakeDriver(), action, ORIGINAL, ai_client=ai)

    assert action.calls == [ORIGINAL]


async def test_invalid_gemini_output_is_never_executed() -> None:
    # closed action set: "link text" is outside xpath/css → discarded
    ai = StubAI({"by": "link text", "value": "Save"})
    action = FlakyAction(NoSuchElementException("gone"), wanted=REPAIRED)

    with pytest.raises(NoSuchElementException):
        await execute_with_locator_repair(
            FakeDriver(), action, ORIGINAL, ai_client=ai)

    assert action.calls == [ORIGINAL]   # second locator never attempted


async def test_non_repairable_errors_propagate_untouched() -> None:
    ai = StubAI(_repair_payload())
    action = FlakyAction(WebDriverException("browser died"), wanted=REPAIRED)

    with pytest.raises(WebDriverException):
        await execute_with_locator_repair(
            FakeDriver(), action, ORIGINAL, ai_client=ai)

    assert action.calls == [ORIGINAL]
    assert ai.calls == []   # no Gemini call outside the repairable set


# ---------------------------------------------------------------------------
# Prompt builder
# ---------------------------------------------------------------------------

def test_build_repair_prompt_is_json_with_all_evidence() -> None:
    import json as _json

    system, user = build_repair_prompt(
        ("xpath", "//div[@id='x']"),
        "NoSuchElementException: message",
        "Traceback (most recent call last): ...",
        "<html>...</html>",
    )
    assert "ONLY one JSON object" in system
    payload = _json.loads(user)
    assert payload["locator"] == {"by": "xpath", "value": "//div[@id='x']"}
    assert payload["error"].startswith("NoSuchElementException")
    assert "Traceback" in payload["stack_trace"]
    assert payload["page_dom"].startswith("<html>")
