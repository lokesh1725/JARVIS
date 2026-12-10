"""JARVIS Gemini browser NLU — structured fallback layer.

Regex-first: app/ai/browser_command.py already understands every command
listed in the Phase 10 spec. This module is only consulted for *browser-like*
utterances the regex parser did not understand (paraphrases, code-mixing).

Gemini is asked for ONE JSON object (strict schema, action enum, site
registry) and the answer is validated by browser_command.command_from_raw
before anything can execute. Any failure (no key, network, bad JSON, unknown
action/site) returns None and the caller falls back to the normal LLM chat
path — invalid model output is never executed.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, Optional

from app.ai.browser_command import (
    BrowserCommand,
    command_from_raw,
    describe_actions,
    describe_sites,
)

logger = logging.getLogger(__name__)

# Heuristic gate: only spend a Gemini call on browser-flavoured utterances.
_VERBS = re.compile(
    r"\b(open|go\s+to|launch|visit|navigate|take\s+me\s+to|bring\s+up|"
    r"search|find|look\s+up|google|"
    r"click|tap|scroll|back|forward|refresh|reload|homepage|tab|result|"
    r"link|video|read\s+(?:the\s+|this\s+)?page|stop\s+reading|zoom|"
    r"screenshot|repeat\s+the\s+search|play\s+the)\b", re.I)

_TAMIL = re.compile(
    r"(திற|தேடு|பண்ணு|பண்ணுங்க|நிறுத்து|போ|முதல்|படி|படிக்க|"
    r"pannu|pannunga|thedu|thiru|pinnaadi)", re.I)

# site names also signal browser intent ("facebook open pannu" style)
_SITE_HINT = re.compile(
    r"\b(youtube|google|github|gmail|wikipedia|reddit|twitter|linkedin|"
    r"spotify|chatgpt|stackoverflow|maps|calendar)\b", re.I)


def looks_like_browser_command(text: str) -> bool:
    """Cheap pre-filter before calling Gemini."""
    text = (text or "").strip()
    if not text or len(text) > 300:
        return False
    return bool(_VERBS.search(text) or _TAMIL.search(text)
                or _SITE_HINT.search(text))


def build_system_prompt(context: Optional[Dict[str, Any]] = None) -> str:
    """Strict JSON-only prompt with the live browser context."""
    ctx = context or {}
    site = ctx.get("site") or "none (no site open yet)"
    last_query = ctx.get("last_query") or "none"
    return (
        "You convert a voice command into ONE JSON object for a browser "
        "assistant. Reply with ONLY the JSON object, no prose, no code "
        "fences.\n"
        f"Allowed action values: {describe_actions()}.\n"
        f"Allowed site values: {describe_sites()} (omit site when the "
        "command does not name one).\n"
        "JSON fields (include only what applies): action, site, query, "
        "url, index, direction (up|down|top|bottom), link_name, tab_index, "
        "target (page|desktop).\n"
        "Rules:\n"
        "- 'search for X' without a named site uses the current site: "
        "omit site when the current site should be used.\n"
        "- index is the 1-based result number (first result → 1).\n"
        "- Never invent fields. Never output shell commands.\n"
        "- Sensitive actions (send_message, submit_form, download, "
        "purchase, delete, change_settings) are allowed as action values.\n"
        "- If the text is NOT a browser command, reply exactly: "
        '{"action":"none"}\n'
        f"Current browser site: {site}. Last search: {last_query}."
    )


def _extract_json(content: str) -> Optional[Dict[str, Any]]:
    """Parse a JSON object from model output (fences/prose tolerated)."""
    if not content:
        return None
    text = content.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text).strip()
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


async def parse_with_gemini(
    text: str,
    context: Optional[Dict[str, Any]] = None,
    ai_client: Any = None,
) -> Optional[BrowserCommand]:
    """Ask Gemini for a structured command; validate; or return None."""
    if ai_client is None or not getattr(ai_client, "is_configured", False):
        return None
    try:
        raw = await ai_client.complete_json(
            build_system_prompt(context), text, max_tokens=300)
    except Exception:
        logger.debug("Gemini browser NLU call failed", exc_info=True)
        return None
    if not isinstance(raw, dict):
        return None
    action = str(raw.get("action") or "").lower()
    if action in ("none", "", "chat", "unknown"):
        return None
    command = command_from_raw(raw, source="gemini", context=context)
    if command is None:
        logger.info("Gemini browser NLU rejected output: %s",
                    json.dumps(raw, ensure_ascii=False)[:200])
        return None
    command.raw = text
    return command
