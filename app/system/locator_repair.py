"""Self-healing browser actions — Gemini repairs failed locators.

Wrapper flow (execute_with_locator_repair):
1. run the browser action with the caller's locator
2. catch NoSuchElementException / TimeoutError
3. capture the live page DOM and the error stack trace
4. send both to Gemini for a corrected XPath / CSS selector
5. parse + validate the reply, update the script state
6. retry the action exactly once with the repaired locator
7. if the retry fails too, re-raise the original exception

Security (aligned with the rest of JARVIS):
- Gemini only ever sees read-only page HTML — no cookies, no keys.
- The reply must pass parse_repaired_locator (closed set: xpath /
  css selector only) before it is used; anything else is discarded
  and the original exception is re-raised.
- Any AI failure degrades to a plain re-raise — the wrapper never
  turns a locator error into a crash of its own.
"""

from __future__ import annotations

import json
import logging
import re
import time
import traceback
from typing import Any, Callable, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

try:  # selenium is a declared dependency, but degrade gracefully if missing
    from selenium.common.exceptions import (  # type: ignore
        NoSuchElementException,
        TimeoutException,
    )
    from selenium.webdriver.common.by import By  # type: ignore
except Exception:  # pragma: no cover - exercised only without selenium
    class NoSuchElementException(Exception):  # type: ignore
        pass

    class TimeoutException(Exception):  # type: ignore
        pass

    class By:  # type: ignore
        CSS_SELECTOR = "css selector"
        XPATH = "xpath"


# Only these two locator strategies may come back from Gemini.
# (values are By.XPATH / By.CSS_SELECTOR — xpath & css selector)
_ALLOWED_BY = {
    "xpath": By.XPATH,
    "css": By.CSS_SELECTOR,
    "css selector": By.CSS_SELECTOR,
}

# Errors that trigger the repair → retry cycle.
_REPAIRABLE = (NoSuchElementException, TimeoutException, TimeoutError)

# Cap what we ship to Gemini (page DOM can be megabytes).
DEFAULT_DOM_LIMIT = 8000
_MAX_VALUE_LEN = 1000


# ---------------------------------------------------------------------------
# Gemini round-trip
# ---------------------------------------------------------------------------

def build_repair_prompt(
    locator: Tuple[str, str],
    error: str,
    stack: str,
    dom: str,
) -> Tuple[str, str]:
    """Build (system, user) prompts for the locator-repair call."""
    system = (
        "You are a Selenium locator repair engine. You receive the locator "
        "that failed, the exception message, the Python stack trace and the "
        "current page DOM. Reply with ONLY one JSON object of the form "
        '{"by": "xpath", "value": "<selector>"} — no prose, no code fences.\n'
        "Rules:\n"
        '- "by" must be exactly "xpath" or "css selector".\n'
        "- The selector must match on THIS DOM and target the same element "
        "the original locator intended.\n"
        "- Prefer stable attributes (id, name, data-*, aria-label, visible "
        "text) over positional paths like /html/body/div[3].\n"
        "- Never invent elements that are absent from the DOM."
    )
    user = json.dumps(
        {
            "locator": {"by": locator[0], "value": locator[1]},
            "error": error,
            "stack_trace": stack,
            "page_dom": dom,
        },
        ensure_ascii=False,
    )
    return system, user


def _extract_json(content: str) -> Optional[Dict[str, Any]]:
    """Parse a JSON object from model output (fences/prose tolerated)."""
    if not content:
        return None
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip()).strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", text, re.S)
    if match:
        try:
            parsed = json.loads(match.group(0))
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None
    return None


def parse_repaired_locator(raw: Any) -> Optional[Tuple[str, str]]:
    """Validate Gemini output → (by, value) or None.

    Accepts either {"by": ..., "value": ...} or the nested
    {"locator": {"by": ..., "value": ...}} shape. Anything outside the
    closed xpath / css set is rejected (never executed).
    """
    if isinstance(raw, str):
        raw = _extract_json(raw)
    if not isinstance(raw, dict):
        return None
    if isinstance(raw.get("locator"), dict):
        raw = raw["locator"]
    by = _ALLOWED_BY.get(str(raw.get("by") or "").strip().lower())
    value = str(raw.get("value") or "").strip()
    if not by or not value or len(value) > _MAX_VALUE_LEN:
        return None
    return by, value


async def _ask_gemini(
    ai_client: Any,
    locator: Tuple[str, str],
    error: str,
    stack: str,
    dom: str,
) -> Optional[Tuple[str, str]]:
    """One-shot repair call. Returns None on any failure (never raises)."""
    if ai_client is None or not getattr(ai_client, "is_configured", False):
        return None
    system, user = build_repair_prompt(locator, error, stack, dom)
    try:
        raw = await ai_client.complete_json(
            system, user, max_tokens=300, user_limit=len(user) + 100)
    except Exception:
        logger.debug("Gemini locator-repair call failed", exc_info=True)
        return None
    return parse_repaired_locator(raw)


# ---------------------------------------------------------------------------
# Script state
# ---------------------------------------------------------------------------

def _record_repair(
    state: Optional[Dict[str, Any]],
    original: Tuple[str, str],
    repaired: Tuple[str, str],
    description: str,
) -> None:
    """Persist the fix into the caller-owned script state."""
    if state is None:
        return
    repairs = state.setdefault("repairs", {})
    repairs[f"{original[0]}={original[1]}"] = {
        "by": repaired[0],
        "value": repaired[1],
        "description": description,
        "at": time.time(),
    }
    state["last_repair"] = {
        "original": {"by": original[0], "value": original[1]},
        "repaired": {"by": repaired[0], "value": repaired[1]},
        "description": description,
        "at": time.time(),
    }


def _page_dom(driver: Any, limit: int) -> str:
    """Best-effort page HTML extraction (never raises)."""
    try:
        dom = driver.page_source or ""
    except Exception:
        return ""
    if len(dom) > limit:
        return dom[:limit] + "\n<!-- DOM truncated -->"
    return dom


# ---------------------------------------------------------------------------
# Wrapper
# ---------------------------------------------------------------------------

async def execute_with_locator_repair(
    driver: Any,
    action: Callable[[Any, str, str], Any],
    locator: Tuple[str, str],
    *,
    state: Optional[Dict[str, Any]] = None,
    ai_client: Any = None,
    description: str = "browser action",
    dom_limit: int = DEFAULT_DOM_LIMIT,
) -> Any:
    """Execute *action* with one Gemini-assisted locator repair.

    Args:
        driver: active Selenium WebDriver (or test double).
        action: callable(driver, by, value) performing the browser action
            (find + click, read text, …) with the given locator.
        locator: the (by, value) tuple the action should start with.
        state: optional caller-owned dict updated with every successful
            repair under state["repairs"] / state["last_repair"] so later
            runs can reuse the corrected locator.
        ai_client: object exposing async
            complete_json(system, user, max_tokens, user_limit) —
            typically app.ai.openai_client.OpenAIClient.
        description: short label used in logs and error notes.
        dom_limit: max chars of page HTML sent to Gemini.

    Returns:
        Whatever *action* returns.

    Raises:
        The original NoSuchElementException / TimeoutError when no repair
        is possible or when the single retry fails too (the retry failure
        is attached as an exception note). Non-repairable errors
        propagate untouched.
    """
    by, value = locator

    try:
        return action(driver, by, value)
    except _REPAIRABLE as exc:
        dom = _page_dom(driver, dom_limit)
        stack = "".join(
            traceback.format_exception(type(exc), exc, exc.__traceback__))
        error = f"{type(exc).__name__}: {exc}"

        repaired = await _ask_gemini(ai_client, (by, value), error, stack, dom)
        if repaired is None:
            logger.info(
                "locator repair unavailable for %s (%s)", description, error)
            raise

        # 5. update the script state, 6. retry once with the new locator
        _record_repair(state, (by, value), repaired, description)
        logger.warning(
            "locator repaired for %s: %s=%r -> %s=%r",
            description, by, value, repaired[0], repaired[1])

        try:
            return action(driver, repaired[0], repaired[1])
        except _REPAIRABLE as retry_exc:
            note = (
                f"locator repair for {description!r} also failed: "
                f"{type(retry_exc).__name__}: {retry_exc} "
                f"(repaired locator: {repaired[0]}={repaired[1]!r})"
            )
            try:
                exc.add_note(note)  # py3.11+
            except Exception:  # pragma: no cover
                logger.debug("add_note failed", exc_info=True)
            raise exc  # original first-attempt exception, retry noted above