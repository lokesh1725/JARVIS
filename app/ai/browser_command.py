"""JARVIS browser command model and deterministic voice-command parser.

Regex-first: every command listed in the Phase 10 spec (English, Tamil and
Tanglish) is recognized here instantly, offline and without API cost.
Gemini (app/ai/browser_nlu.py) is only consulted for browser-like utterances
this parser does not understand.

The parser never executes anything: it produces a validated BrowserCommand
against a fixed action enum. Unknown text returns None (caller falls back
to the LLM chat path).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from app.system.browser_session import (
    SENSITIVE_ACTIONS,
    resolve_site,
    site_aliases,
    site_list,
    site_search_template,
)

# ---------------------------------------------------------------------------
# Action enum
# ---------------------------------------------------------------------------

SAFE_ACTIONS = {
    "open_site", "open_url", "search", "repeat_search",
    "new_tab", "close_tab", "next_tab", "prev_tab", "switch_tab",
    "back", "forward", "refresh", "home",
    "open_result", "click_link", "scroll", "play",
    "read_page", "stop_reading", "zoom_in", "zoom_out",
    "screenshot",
}

CONFIRM_ACTIONS = set(SENSITIVE_ACTIONS)  # send/submit/download/purchase/...

ALL_ACTIONS = SAFE_ACTIONS | CONFIRM_ACTIONS

# visible control names that always require confirmation before clicking
SENSITIVE_CONTROL_NAMES = {
    "send", "submit", "post", "publish", "buy", "purchase", "pay",
    "checkout", "check out", "place order", "delete", "remove",
    "confirm", "transfer", "send message", "send email",
}

_NUMBERS = {
    "first": 1, "1st": 1, "1": 1,
    "second": 2, "2nd": 2, "2": 2,
    "third": 3, "3rd": 3, "3": 3,
    "fourth": 4, "4th": 4, "4": 4,
    "fifth": 5, "5th": 5, "5": 5,
    "sixth": 6, "6th": 6, "6": 6,
    "seventh": 7, "7th": 7, "7": 7,
    "eighth": 8, "8th": 8, "8": 8,
    "ninth": 9, "9th": 9, "9": 9,
    "tenth": 10, "10th": 10, "10": 10,
    "முதல்": 1, "இரண்டாவது": 2, "மூன்றாவது": 3,
}

_WAKE = re.compile(r"^(?:hey\s+|ok\s+|okay\s+|அரே\s+)*jarvis[,\s]*", re.I)

_PATTERNS_OPEN_PANNU = re.compile(
    r"^(?P<target>.+?)\s+(?:open\s+)?(?:pannu|pannunga|pannunga|பண்ணு|"
    r"பண்ணுங்க|திற|podu)$", re.I)


@dataclass
class BrowserCommand:
    """One validated, structured browser action."""

    action: str
    site: Optional[str] = None
    query: Optional[str] = None
    url: Optional[str] = None
    index: Optional[int] = None
    direction: Optional[str] = None
    link_name: Optional[str] = None
    tab_index: Optional[int] = None
    target: Optional[str] = None          # screenshot: page | desktop
    requires_confirmation: bool = False
    source: str = "regex"
    raw: str = ""
    notes: Dict[str, Any] = field(default_factory=dict)

    # -- serialization ----------------------------------------------------

    def to_params(self) -> Dict[str, Any]:
        params: Dict[str, Any] = {"action": self.action}
        for key in ("site", "query", "url", "index", "direction",
                    "link_name", "tab_index", "target"):
            value = getattr(self, key)
            if value is not None:
                params[key] = value
        if self.requires_confirmation:
            params["confirmed"] = False
        params["raw_text"] = self.raw
        return params

    def to_entities(self) -> Dict[str, Any]:
        entities: Dict[str, Any] = {"action": self.action,
                                    "source": self.source}
        for key in ("site", "query", "url", "index", "direction",
                    "link_name", "tab_index", "target"):
            value = getattr(self, key)
            if value is not None:
                entities[key] = value
        if self.requires_confirmation:
            entities["requires_confirmation"] = True
        if self.raw:
            entities["raw_text"] = self.raw
        return entities

    @classmethod
    def from_entities(cls, entities: Optional[Dict[str, Any]]) -> Optional[
            "BrowserCommand"]:
        """Rebuild a command from the JSON-safe entities dict."""
        if not isinstance(entities, dict):
            return None
        action = str(entities.get("action") or "").strip().lower()
        if action in ("browser_action", ""):
            # legacy shapes: infer from whichever field is present
            if entities.get("query"):
                action = "search"
            elif entities.get("site"):
                action = "open_site"
            elif entities.get("url"):
                action = "open_url"
            else:
                return None
        if action not in ALL_ACTIONS:
            return None
        cmd = cls(action=action, source=str(entities.get("source") or "regex"))
        cmd.site = entities.get("site")
        cmd.query = entities.get("query")
        cmd.url = entities.get("url")
        cmd.link_name = entities.get("link_name")
        cmd.direction = entities.get("direction")
        cmd.target = entities.get("target")
        cmd.raw = str(entities.get("raw_text") or "")
        for key in ("index", "tab_index"):
            try:
                if entities.get(key) is not None:
                    setattr(cmd, key, int(entities[key]))
            except (TypeError, ValueError):
                pass
        cmd.requires_confirmation = bool(entities.get("requires_confirmation"))
        return cmd

    def summary(self) -> str:
        """Human-readable confirmation summary for sensitive actions."""
        labels = {
            "send_message": "send the message",
            "submit_form": "submit the form",
            "download": "download the file",
            "purchase": "make the purchase",
            "delete": "delete the item",
            "change_settings": "change the settings",
        }
        base = labels.get(self.action, f"run {self.action}")
        if self.link_name:
            base += f" (control '{self.link_name}')"
        if self.site:
            base += f" on {self.site}"
        return base


# ---------------------------------------------------------------------------
# Normalization helpers
# ---------------------------------------------------------------------------

def _normalize(text: str) -> str:
    text = (text or "").strip()
    text = _WAKE.sub("", text)
    text = text.strip(" \t\"'")
    text = text.rstrip(".!?。")
    return text.strip()


def _clean_query(raw: str) -> str:
    query = re.sub(r"\s+", " ", (raw or "").strip()).strip(" \t\"'.!?")
    query = query[:200]
    return query


def _looks_like_url(token: str) -> bool:
    token = token.strip()
    if token.startswith(("http://", "https://")):
        return True
    return bool(re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+(:\d+)?(/.*)?", token,
                             re.I))


def _site_url(key: str) -> str:
    from app.system.browser_session import site_url
    return site_url(key) or ""


def _bare_host(url: str) -> str:
    """github.com style host (legacy entities['url'] contract)."""
    try:
        return urlparse(url).netloc or url
    except Exception:
        return url


def _site_token_ok(token: str) -> Optional[str]:
    return resolve_site(token)


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

def parse(text: str, context: Optional[Dict[str, Any]] = None) -> Optional[
        BrowserCommand]:
    """Parse a voice/text command into a BrowserCommand, or None.

    Args:
        context: browser state — {"site": ..., "last_query": ...} used to
            resolve implicit targets ("search for X" after "open YouTube").
    """
    original = (text or "").strip()
    t = _normalize(original)
    if not t:
        return None
    ctx = context or {}
    low = t.lower()

    def cmd(action: str, **kw) -> BrowserCommand:
        return BrowserCommand(action=action, raw=original, **kw)

    # ---- interruption / reading ----------------------------------------
    if re.fullmatch(r"(?:stop|halt|cancel|நிறுத்து)"
                    r"(?:\s+(?:reading|speaking|talking|reading the page|"
                    r"the page|the audio))?", low):
        return cmd("stop_reading")

    # ---- sensitive operations (always confirm) --------------------------
    if re.fullmatch(r"(?:send|mail|இடு)\s+(?:the\s+)?"
                    r"(?:message|email|mail|msg|reply|it|this)", low):
        return cmd("send_message", requires_confirmation=True)
    if re.fullmatch(r"(?:submit|confirm)\s+(?:the\s+)?(?:form|it|this)", low):
        return cmd("submit_form", requires_confirmation=True)
    if re.match(r"^(?:download|save)\s+(?:the\s+)?"
                r"(?:file|attachment|this|it)\b", low):
        return cmd("download", requires_confirmation=True)
    if re.match(r"^(?:buy|purchase|pay|order)\b", low):
        return cmd("purchase", requires_confirmation=True)
    if re.match(r"^(?:delete|remove)\s+(?:the\s+)?"
                r"(?:file|item|record|this|it|page)\b", low):
        return cmd("delete", requires_confirmation=True)
    if re.match(r"^(?:change|update|modify)\s+(?:my\s+)?"
                r"(?:account\s+|profile\s+|privacy\s+|browser\s+)?settings\b",
                low):
        return cmd("change_settings", requires_confirmation=True)

    # ---- tabs -----------------------------------------------------------
    if re.fullmatch(r"(?:open|start)?\s*(?:a\s+|another\s+|the\s+)?"
                    r"new\s+(?:browser\s+)?tab", low):
        return cmd("new_tab")
    if re.fullmatch(r"(?:close|shut)\s+(?:the\s+)?"
                    r"(?:current\s+|active\s+|controlled\s+|browser\s+)?tab",
                    low):
        return cmd("close_tab")
    if re.fullmatch(r"(?:go\s+to\s+|switch(?:\s+to)?\s+)?(?:the\s+)?next\s+tab",
                    low):
        return cmd("next_tab")
    if re.fullmatch(r"(?:go\s+to\s+|switch(?:\s+to)?\s+)?"
                    r"(?:the\s+)?(?:previous|prev|last)\s+tab", low):
        return cmd("prev_tab")
    m = re.fullmatch(r"(?:switch(?:\s+to)?|go\s+to)\s+tab\s+(\d{1,2})", low)
    if m:
        return cmd("switch_tab", tab_index=int(m.group(1)))
    m = re.fullmatch(r"tab\s+(\d{1,2})", low)
    if m:
        return cmd("switch_tab", tab_index=int(m.group(1)))

    # ---- history navigation --------------------------------------------
    if (re.fullmatch(r"(?:go\s+|move\s+)?back(?:\s+(?:one|a)\s+page)?", low)
            or re.fullmatch(r"back\s+(?:pannu|pannunga|பண்ணு)", low)
            or re.fullmatch(r"pinnaadi\s+po(?:ttu)?", low)
            or re.fullmatch(r"பின்னாடி\s*போ", low)):
        return cmd("back")
    if re.fullmatch(r"(?:go\s+)?forward(?:\s+a\s+page)?", low):
        return cmd("forward")
    if re.fullmatch(r"(?:refresh|reload|புதுப்பி)"
                    r"(?:\s+the)?(?:\s+(?:page|site|tab))?", low):
        return cmd("refresh")
    if re.fullmatch(r"(?:go\s+)?(?:home|homepage)(?:\s+page)?", low):
        return cmd("home")

    # ---- zoom -----------------------------------------------------------
    m = re.fullmatch(r"zoom\s+(in|out)(?:\s+(?:a\s+)?bit)?", low)
    if m:
        return cmd("zoom_in" if m.group(1) == "in" else "zoom_out")

    # ---- scroll ---------------------------------------------------------
    m = re.fullmatch(r"scroll\s+(?:the\s+page\s+)?(?:by\s+)?(up|down)", low)
    if m:
        return cmd("scroll", direction=m.group(1))
    m = re.fullmatch(r"scroll\s+to\s+the\s+(top|bottom)", low)
    if m:
        return cmd("scroll", direction=m.group(1))
    m = re.fullmatch(r"scroll(?:\s+(?:pannu|pannunga|பண்ணு))?"
                     r"(?:\s+(up|down))?", low)
    if m and "scroll" in low:
        return cmd("scroll", direction=m.group(1) or "down")

    # ---- reading --------------------------------------------------------
    if re.fullmatch(r"(?:read|read\s+out|show\s+me)(?:\s+me)?"
                    r"(?:\s+(?:the\s+|this\s+|current\s+|whole\s+))*"
                    r"page(?:\s+content)?", low):
        return cmd("read_page")
    if re.fullmatch(r"read\s+(?:this|it)", low):
        return cmd("read_page")

    # ---- screenshot -----------------------------------------------------
    m = re.fullmatch(
        r"(?:take|capture)?\s*(?:a\s+)?"
        r"(?:(?P<pre>desktop|screen|page|current\s+page|browser|window)\s+)?"
        r"screenshot"
        r"(?:\s+(?:of\s+)?(?:the\s+)?"
        r"(?P<post>page|current\s+page|screen|desktop|window|browser))?",
        t, re.I)
    if m:
        what = (m.group("post") or m.group("pre") or "desktop")
        what = what.replace("current ", "")
        target = "page" if what in ("page", "browser") else "desktop"
        return cmd("screenshot", target=target)

    # ---- repeat search --------------------------------------------------
    if (re.fullmatch(r"(?:repeat|redo)(?:\s+the)?\s+"
                     r"(?:previous|last|same)?\s*search(?:\s+again)?", low)
            or re.fullmatch(r"search\s+(?:it|that|again)\s+again", low)
            or re.fullmatch(r"search\s+again", low)
            or re.fullmatch(r"மீண்டும்\s*தேடு", low)):
        return cmd("repeat_search")

    # ---- play a song / video on YouTube ---------------------------------
    play_cmd = _parse_play(t, low)
    if play_cmd is not None:
        return play_cmd

    # ---- search (site-explicit first) -----------------------------------
    search_cmd = _parse_search(t, low, ctx)
    if search_cmd is not None:
        return search_cmd

    # ---- nth result / play ----------------------------------------------
    result_cmd = _parse_result(t, low)
    if result_cmd is not None:
        return result_cmd

    # ---- click a visible link/control -----------------------------------
    m = re.fullmatch(
        r"(?:click|tap|press)\s+(?:on\s+)?(?:the\s+)?"
        r"(?:link\s+)?(?:called\s+|named\s+|titled\s+)?[\"']?(.+?)[\"']?$",
        t, re.I)
    if m:
        name = m.group(1).strip().strip("\"'")
        sensitive = name.lower() in SENSITIVE_CONTROL_NAMES
        return cmd("click_link", link_name=name,
                   requires_confirmation=sensitive)

    # ---- open / go to ---------------------------------------------------
    open_cmd = _parse_open(t, low, original)
    if open_cmd is not None:
        return open_cmd

    return None


def _parse_search(t: str, low: str, ctx: Dict[str, Any]) -> Optional[
        BrowserCommand]:
    original = t

    def make(query: str, site: Optional[str]) -> Optional[BrowserCommand]:
        # bare "youtube"/"maps" etc. as the whole query → open, don't search
        if site is None and resolve_site(query):
            return BrowserCommand(action="open_site",
                                  site=resolve_site(query), raw=original)
        query = _clean_query(query)
        if not query:
            return None
        return BrowserCommand(action="search", query=query, site=site,
                              raw=original)

    # "search/find ... <site> for <query>"
    m = re.fullmatch(
        r"(?:search|find|look\s+up|google)\s+"
        r"(?:on|in|from|within|through)?\s*"
        r"(?P<site>[a-z0-9. ]+?)\s+(?:for|la|ல|இல்)\s+(?P<query>.+)", t, re.I)
    if m:
        key = _site_token_ok(m.group("site"))
        if key:
            return make(m.group("query"), key)

    # "<site> la <query> search pannu" / "<site> la <query> thedu"
    m = re.fullmatch(
        r"(?P<site>[a-z0-9. ]+?)\s+(?:la|ல|இல்)\s+(?P<query>.+?)\s+"
        r"(?:search\s*(?:pannu|pannunga|பண்ணு|பண்ணுங்க)?|"
        r"the\s*du|thedu|தேடு)", t, re.I)
    if m:
        key = _site_token_ok(m.group("site"))
        if key:
            return make(m.group("query"), key)

    # "<query> thedu" / "<query> search pannu" (trailing Tamil verb)
    m = re.fullmatch(
        r"(?P<query>.+?)\s+(?:search\s+(?:pannu|pannunga|பண்ணு|"
        r"பண்ணுங்க)|the\s*du|thedu|தேடு)", t, re.I)
    if m:
        site = ctx.get("site") if isinstance(ctx.get("site"), str) else None
        if site and resolve_site(site) is None:
            site = None
        return make(m.group("query"), site)

    # "<query> on <site>"  (e.g. "Find React projects on YouTube")
    m = re.fullmatch(r"(?:find|search\s+for|look\s+up|google)\s+(?P<query>.+?)"
                     r"\s+on\s+(?P<site>[a-z0-9. ]+)", t, re.I)
    if m:
        key = _site_token_ok(m.group("site"))
        if key:
            return make(m.group("query"), key)

    # "search <query>" / "search for <query>" / "find <query>"
    m = re.fullmatch(r"(?:search|find|look\s+up|google|the\s+du|தேடு)"
                     r"(?:\s+for)?\s+(?P<query>.+)", t, re.I)
    if m:
        site = ctx.get("site") if isinstance(ctx.get("site"), str) else None
        if site and resolve_site(site) is None:
            site = None
        return make(m.group("query"), site)

    return None


_PLAY_EN = re.compile(
    r"^(?:(?:open|go\s+to)\s+youtube\s+(?:and\s+|then\s+)?)?"
    r"(?:play|put\s+on)\s+(?:the\s+|a\s+|me\s+)?(?P<q>.+?)"
    r"(?:\s+(?:song|songs|video|music|track))?"
    r"(?:\s+(?:on|in|from)\s+youtube)?$", re.I)
_PLAY_TA = re.compile(
    r"^(?:(?:youtube|யூடியூப்)\s*(?:la|le|il|ல|-la)\s+)?(?P<q>.+?)\s+"
    r"(?:song|paattu|pattu|paatu|பாட்டு|பாடல்)\s+"
    r"(?:podu|poadu|play\s+pannu|போடு|பாடு)$", re.I)
# "play the first video" / "play 2" are results, not songs
_NOT_A_SONG = re.compile(
    r"^(?:the\s+)?(?:first|second|third|fourth|fifth|next|last|\d{1,2}"
    r"(?:st|nd|rd|th)?)(?:\s+(?:one|result|video|link))?$|"
    r"^(?:it|this|that|video|music|something|again|pause)$", re.I)


def _parse_play(t: str, low: str) -> Optional[BrowserCommand]:
    """"play believer song on youtube", "open youtube and play believer",
    "youtube la believer song podu" → search YouTube + open first video."""
    m = _PLAY_EN.match(t) or _PLAY_TA.match(t)
    if not m:
        return None
    query = _clean_query(m.group("q"))
    if not query or _NOT_A_SONG.match(query):
        return None
    return BrowserCommand(action="play", site="youtube", query=query, raw=t)


def _parse_result(t: str, low: str) -> Optional[BrowserCommand]:
    original = t
    m = re.fullmatch(
        r"(?:open|click|play|show|goto|go\s+to)?\s*"
        r"(?:the\s+)?(?P<num>[^\s]+)\s*"
        r"(?:one|result|results|link|video|entry|hit|match)?", low)
    if not m:
        return None
    num = m.group("num")
    index = _NUMBERS.get(num)
    if index is None:
        m2 = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?", num)
        if m2:
            index = int(m2.group(1))
    if index is None or index < 1 or index > 50:
        return None
    # require an actual result-ish command, not random numbers
    if not re.search(r"(result|link|video|one|first|second|third|fourth|"
                     r"fifth|sixth|seventh|eighth|ninth|tenth|open|click|"
                     r"play|show|goto|go\s+to|\d+(?:st|nd|rd|th)?|முதல்|"
                     r"இரண்டாவது|மூன்றாவது)", low):
        return None
    return BrowserCommand(action="open_result", index=index, raw=original)


def _parse_open(t: str, low: str, original: str) -> Optional[BrowserCommand]:
    # Tanglish: "<target> open pannu" / "<target> திற"
    m = _PATTERNS_OPEN_PANNU.fullmatch(t)
    if m:
        target = m.group("target").strip()
        target_low = target.lower()
        if target_low in ("search", "scroll", "read", "click"):
            return None  # handled by dedicated patterns; don't misroute
        return _open_target(target, original)

    m = re.fullmatch(
        r"(?:open|go\s+to|launch|visit|navigate\s+to|take\s+me\s+to|"
        r"bring\s+up|கொண்டு\s+போ)\s+(?:the\s+|up\s+)?(?P<target>.+)",
        t, re.I)
    if m:
        return _open_target(m.group("target"), original)
    return None


def _is_desktop_target(target_low: str) -> bool:
    """True when the target is an app/folder handled by the launcher."""
    try:
        from app.system.app_launcher import APP_ALLOWLIST
        from app.system.file_manager import FOLDER_ALLOWLIST
    except Exception:
        return False
    key = target_low.strip()
    for prefix in ("my ", "the "):
        if key.startswith(prefix):
            key = key[len(prefix):]
    if key in FOLDER_ALLOWLIST or key in APP_ALLOWLIST:
        return True
    return key in {"file manager", "filemanager", "files", "text editor",
                   "code editor", "my files", "my folders", "terminal"}


def _open_target(target: str, original: str) -> Optional[BrowserCommand]:
    target = target.strip().strip("\"'")
    target_low = target.lower()
    if not target:
        return None
    if re.fullmatch(r"(?:a\s+|another\s+|the\s+)?new\s+(?:browser\s+)?tab",
                    target_low):
        return BrowserCommand(action="new_tab", raw=original)

    key = resolve_site(target)
    if key:
        return BrowserCommand(action="open_site", site=key,
                              url=_bare_host(_site_url(key)),
                              raw=original)

    if _looks_like_url(target):
        url = target if target.startswith(("http://", "https://")) \
            else "https://" + target
        return BrowserCommand(action="open_url", url=url, raw=original)

    if _is_desktop_target(target_low):
        # apps/folders are handled by the existing launch pipeline, not here
        return None

    if " " not in target and not target_low.startswith(("the ", "my ")):
        # single unknown word → registry lookup gives the honest error
        return BrowserCommand(action="open_site", site=target, raw=original)

    # multi-word non-site → click a visible link by name
    sensitive = any(w in SENSITIVE_CONTROL_NAMES for w in target_low.split())
    return BrowserCommand(action="click_link", link_name=target,
                          requires_confirmation=sensitive, raw=original)


# ---------------------------------------------------------------------------
# Raw-dict validation (shared with the Gemini fallback)
# ---------------------------------------------------------------------------

def command_from_raw(raw: Any, source: str = "gemini",
                     context: Optional[Dict[str, Any]] = None) -> Optional[
        BrowserCommand]:
    """Validate an untrusted dict (e.g. model JSON) into a command.

    Returns None for anything outside the action enum, site registry or
    sane parameter ranges — invalid output is dropped, never executed.
    """
    if not isinstance(raw, dict):
        return None
    action = str(raw.get("action") or "").strip().lower()
    if action not in ALL_ACTIONS:
        return None

    ctx = context or {}
    cmd = BrowserCommand(action=action, source=source,
                         raw=str(raw.get("raw") or ""))

    site = raw.get("site")
    if site:
        key = resolve_site(str(site))
        if key is None:
            # unknown site only allowed for open_site error reporting
            if action == "open_site":
                key = str(site).strip().lower()[:60]
            else:
                return None
        cmd.site = key

    query = raw.get("query")
    if action in ("search", "repeat_search"):
        if action == "search":
            if not query:
                query = ctx.get("last_query")
            query = _clean_query(str(query or ""))
            if not query:
                return None
            cmd.query = query
        if not cmd.site:
            site_ctx = ctx.get("site")
            if isinstance(site_ctx, str) and resolve_site(site_ctx):
                cmd.site = site_ctx
    elif action == "play":
        query = _clean_query(str(query or ""))
        if not query:
            return None  # "play" needs a song / video name
        cmd.query = query
        cmd.site = "youtube"
    elif query:
        cmd.query = _clean_query(str(query))[:200]

    url = raw.get("url")
    if action == "open_url":
        url = str(url or "").strip()
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return None
        # host must look like a host — blocks "https://javascript:alert(1)"
        if not re.fullmatch(r"[A-Za-z0-9.-]+(:\d+)?", parsed.netloc):
            return None
        cmd.url = url

    for key_name in ("index", "tab_index"):
        value = raw.get(key_name)
        if value is not None:
            try:
                number = int(value)
            except (TypeError, ValueError):
                return None
            if number < 1 or number > 50:
                return None
            setattr(cmd, key_name, number)

    if action == "open_result" and cmd.index is None:
        cmd.index = 1

    direction = raw.get("direction")
    if action == "scroll":
        direction = str(direction or "down").lower()
        if direction not in ("up", "down", "top", "bottom"):
            return None
        cmd.direction = direction

    link_name = raw.get("link_name") or raw.get("link") or raw.get("name")
    if action == "click_link":
        link_name = _clean_query(str(link_name or ""))[:80]
        if not link_name:
            return None
        cmd.link_name = link_name
        if link_name.lower() in SENSITIVE_CONTROL_NAMES:
            cmd.requires_confirmation = True
    elif link_name:
        cmd.link_name = str(link_name)[:80]

    if action == "screenshot":
        target = str(raw.get("target") or "desktop").lower()
        cmd.target = "page" if target in ("page", "browser", "current page") \
            else "desktop"

    if action in CONFIRM_ACTIONS:
        cmd.requires_confirmation = True
        if not cmd.link_name:
            from app.system.browser_session import _SENSITIVE_CONTROL
            cmd.link_name = _SENSITIVE_CONTROL.get(action)

    if not cmd.raw:
        cmd.raw = str(raw.get("text") or "")
    return cmd


def describe_actions() -> str:
    """Compact action list for prompts/tests."""
    return ", ".join(sorted(ALL_ACTIONS))


def describe_sites() -> str:
    return ", ".join(site_list())


def known_aliases() -> list:
    return site_aliases()


def site_has_search(key: Optional[str]) -> bool:
    return bool(key and site_search_template(key))
