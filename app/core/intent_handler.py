"""JARVIS Intent Handler.

Parses user input into intents and extracts entities for action mapping.
Supports English, Tamil, and Tanglish code-mixing.
"""

import re
from typing import Optional, Dict, Any, Tuple


# ---- long-term memory phrases (English, Tamil, Tanglish) ----
_MEMORY_PREFIX = re.compile(r"^(hey\s+)?(jarvis[\s,]+)?(please\s+)?", re.IGNORECASE)
_REMEMBER_EN = re.compile(
    r"^(can you\s+|could you\s+)?(remember|note down|make a note)"
    r"(\s+(that|this|:))?\s*(?P<fact>.*)$", re.IGNORECASE)
_REMEMBER_TA = re.compile(
    r"^(?P<fact>.+?)[\s,]*(?:ஞாபகம்|நினைவு|nyabagam|gnabagam|nyabhagam|"
    r"nyaabagam)\s*(?:வச்சுக்கோ|வைத்துக்கொள்|வெச்சுக்கோ|vechiko|vechuko|"
    r"vachuko|vachiko|vechukko|vachukko)$", re.IGNORECASE)
_FORGET_EN = re.compile(
    r"^(forget|delete the fact|remove the fact)(\s+(that|about))?\s+(?P<query>.+)$",
    re.IGNORECASE)
_MEMORY_LIST = re.compile(
    r"^(what do you (know|remember) about me|what have you remembered|"
    r"what (facts|things) (do you|have you) (know|remember|saved?)( about me)?|"
    r"(list|show)( me)? (my|all)( saved)? (facts|memories)|"
    r"என்னைப் ?பற்றி என்ன தெரியும்|enna pathi enna theriyum)$",
    re.IGNORECASE)
_EMPTY_FACTS = {"", "it", "this", "that", "me", "everything"}

# ---- to-do list ----
_LIST_WORD = r"(?:my\s+)?(?:to-?\s?do(?:\s+list)?|list|tasks?)"
_TODO_LIST = re.compile(
    r"^(what'?s|what\s+is|what\s+are)\s+(on\s+|in\s+)?(my\s+)?"
    r"(to-?\s?do(\s+list)?|list|tasks|to-?dos)$|"
    r"^(show|read|list|tell)\s+(me\s+)?(my\s+)?(to-?\s?do(\s+list)?|to-?dos|tasks)$|"
    r"^my\s+(to-?\s?do(\s+list)?|to-?dos)$",
    re.IGNORECASE)
_TODO_PATTERNS = (
    ("add", (
        re.compile(rf"^(add|put|write)\s+(?P<item>.+?)\s+(to|on|in|into)\s+{_LIST_WORD}$",
                   re.IGNORECASE),
        re.compile(r"^remember\s+to\s+(?P<item>.+)$", re.IGNORECASE),
        re.compile(r"^(?P<item>.+?)\s+(list|to-?do)\s*(la|le|il|-la|-le)\s+"
                   r"(podu|poadu|add\s+pannu|sethu|serthu|sei)$", re.IGNORECASE),
    )),
    ("done", (
        re.compile(r"^(mark|tick|check\s+off)\s+(?P<item>.+?)\s+(as\s+)?"
                   r"(done|complete|completed|finished)$", re.IGNORECASE),
        # "loose": everyday talk — only a to-do if it matches the list
        re.compile(r"^(i\s+)?(finished|completed|did)\s+(?P<item>.+)$(?#loose)",
                   re.IGNORECASE),
        re.compile(r"^done\s+with\s+(?P<item>.+)$", re.IGNORECASE),
    )),
    ("remove", (
        re.compile(rf"^(remove|delete|take)\s+(?P<item>.+?)\s+(from|off)\s+{_LIST_WORD}$",
                   re.IGNORECASE),
    )),
)

# ---- morning briefing (whole message only) ----
_BRIEFING = re.compile(
    r"^(hey\s+)?(good\s+morning|morning|(my\s+)?(morning|daily)\s+briefing|"
    r"brief\s+me|give\s+me\s+(my|the)\s+briefing|what'?s\s+my\s+day|"
    r"how\s+does\s+my\s+day\s+look|காலை\s*வணக்கம்|kaalai\s+vanakkam|"
    r"kalai\s+vanakkam)([\s,]+jarvis)?$",
    re.IGNORECASE)


class IntentHandler:
    """Handles natural language intent classification and entity extraction."""
    
    def __init__(self, settings=None):
        self.settings = settings or type('obj', (), {'get_voice_languages': lambda self: {}})()
        
        # Command patterns for Ubuntu desktop actions
        self.patterns = {
            "open_app": [
                r"\b(open|launch|start)\s+(youtube|google|firefox|vscode|code|terminal|gedit)\b",
                r"\b(open|launch)\s+(my\s+)?(downloads|workspace|documents|home)\b",
            ],
            "system_query": [
                r"\b(how much|what|check|get|show)\s+(my\s+)?(ram|memory|cpu|disk|space|usage|battery)\b",
                r"\b(get|show|check)\s+(my\s+)?(available\s+)?(ram|memory|cpu|disk|battery|charge)\b",
                r"\b(check\s+)?(processes|running)\b",
                r"\b(uptime|temperature)\b",
                r"\b(take|capture)\s+(a\s+)?(desktop\s+)?screenshot\b",
                r"\b(desktop\s+|screen\s+)?screenshot\b",
                r"\bbattery\b",
            ],
            "calendar": [
                r"\b(add|create|schedule|remind)\w*\s+(a\s+)?(event|reminder|meeting|appointment)\b",
                r"\bremind\s+(me|me to)\b",
                r"\b(what|show|list)\b[^.]*\b(events|meetings|appointments|schedule|calendar)\b",
                r"\bwhat do i have\b",
                r"\b(show|check)\b[^.]*\b(meetings|events|calendar)\b",
            ],
            "browser": [
                r"\bsearch\s+for\s+(.+)",
                r"\b(open|go to)\s+(youtube|github|twitter|gmail|maps)\b",
                r"\b(open|go to)\s+(my\s+)?calend[ae]r\b",
            ],
            "exit": [r"\b(exit|quit|goodbye|stop)\b"],
            "close_website": [
                r"^(please\s+)?(close|shut)\b.*\b(website|site|page|tab|dashboard|jarvis)\b",
            ],
            # "stop reading" interrupts page reading (Phase 10 barge-in)
            "stop_reading": [
                r"^(stop|halt|cancel)(\s+(reading|speaking|talking|"
                r"reading the page|the page|the audio))$",
            ],
            # browser-controlled tab close (distinct from closing JARVIS tab)
            "close_browser_tab": [
                r"^(please\s+)?(close|shut)\s+(the\s+)?"
                r"(current|active|browser|controlled)\s+tab$",
            ],
        }

    def classify_intent(self, text: str,
                        browser_context: Optional[Dict[str, Any]] = None
                        ) -> Tuple[str, Dict[str, Any]]:
        """Classify user text into an intent and extract entities.

        Args:
            text: User utterance.
            browser_context: Optional browser state ({"site": ...,
                "last_query": ...}) used to resolve implicit commands
                such as a bare "search for X" after "open YouTube".

        Returns:
            Tuple of (intent_name, entities_dict)
        """
        text_lower = text.lower().strip()

        # Interrupt page reading / speech before the generic "stop" exit
        if any(re.search(p, text_lower) for p in self.patterns["stop_reading"]):
            return "browser", {"action": "stop_reading", "source": "regex"}

        # Morning briefing: the whole message must be the greeting/request
        if _BRIEFING.match(text.strip().rstrip("?.!").strip()):
            return "briefing", {"action": "briefing"}

        # Long-term memory: remember / forget / list facts. Checked before
        # "exit" so "remember I stop work at 6" is not read as "stop".
        memory = self._extract_memory_entities(text)
        if memory is not None:
            return "memory", memory

        # To-do list: add / show / done / remove
        todo = self._extract_todo_entities(text)
        if todo is not None:
            return "todo", todo

        # Check for exit intent first
        if re.search(self.patterns["exit"][0], text_lower):
            return "exit", {}

        # Close the tab JARVIS is controlling (not the dashboard itself)
        if any(re.search(p, text_lower)
               for p in self.patterns["close_browser_tab"]):
            return "browser", {"action": "close_tab", "source": "regex"}

        # Close the JARVIS website/tab (handled by the browser frontend)
        if any(re.search(p, text_lower) for p in self.patterns["close_website"]):
            return "close_website", {"action": "close_website"}

        # Check calendar intents (Tamil/English mixed support)
        if any(re.search(p, text_lower) for p in self.patterns["calendar"]):
            return self._extract_calendar_entities(text_lower)

        # Check system queries
        if any(re.search(p, text_lower) for p in self.patterns["system_query"]):
            return self._extract_system_entities(text_lower)

        # "open youtube and play believer" is a play command, not just "open"
        from app.ai import browser_command as _bc

        play = _bc.parse(text, context=browser_context)
        if play is not None and play.action == "play":
            return "browser", play.to_entities()

        # Check app opening patterns
        if any(re.search(p, text_lower) for p in self.patterns["open_app"]):
            return self._extract_app_entities(text_lower)

        # Phase 10: deterministic browser-command parser (EN/TA/Tanglish)
        from app.ai import browser_command

        command = browser_command.parse(text, context=browser_context)
        if command is not None:
            return "browser", command.to_entities()

        # Legacy browser patterns (kept for compatibility)
        if any(re.search(p, text_lower) for p in self.patterns["browser"]):
            return self._extract_browser_entities(text_lower)

        # Default: AI-assisted interpretation
        return "chat", {"text": text}
    
    def _extract_memory_entities(self, text: str) -> Optional[Dict[str, Any]]:
        """Parse remember / forget / "what do you know about me".

        Returns {"action": "remember"|"forget"|"list", "fact"/"query": ...}
        or None when the text is not a memory command.
        """
        t = text.strip().rstrip("?.!").strip()
        t = _MEMORY_PREFIX.sub("", t)

        if _MEMORY_LIST.match(t):
            return {"action": "list"}

        m = _REMEMBER_EN.match(t) or _REMEMBER_TA.match(t)
        if m:
            fact = m.group("fact").strip(" ,:-")
            if re.match(r"(to|me to)\s", fact, re.IGNORECASE):
                return None  # "remember to buy milk" is a to-do, not a fact
            if fact.lower() in _EMPTY_FACTS:
                fact = ""
            return {"action": "remember", "fact": fact}

        m = _FORGET_EN.match(t)
        if m:
            query = m.group("query").strip(" ,:-")
            if query.lower() in _EMPTY_FACTS:
                return None  # "forget it" = never mind, not a delete
            return {"action": "forget", "query": query}
        return None

    def _extract_todo_entities(self, text: str) -> Optional[Dict[str, Any]]:
        """Parse to-do commands → {"action": add|list|done|remove, "item"}."""
        t = _MEMORY_PREFIX.sub("", text.strip().rstrip("?.!").strip())
        if _TODO_LIST.match(t):
            return {"action": "list"}
        for action, patterns in _TODO_PATTERNS:
            for pattern in patterns:
                m = pattern.match(t)
                if m:
                    item = m.group("item").strip(" ,:-\"'")
                    if item and item.lower() not in _EMPTY_FACTS:
                        entities = {"action": action, "item": item}
                        if "(?#loose)" in pattern.pattern:
                            entities["loose"] = True
                        return entities
        return None

    def _extract_calendar_entities(self, text: str) -> Tuple[str, Dict[str, Any]]:
        """Extract calendar-related entities from text."""
        entities = {"action": "calendar_query"}
        
        # Try to extract date/time
        date_patterns = [
            r"\b(tomorrow)\b",
            r"\b(friday)\b",
            r"\b(this week)\b",
            r"\b(next week)\b",
        ]
        
        for pattern in date_patterns:
            match = re.search(pattern, text)
            if match:
                entities["time_reference"] = match.group(1)
                break
        
        # Extract event/task name
        # Remove common words to get the task
        cleaned = re.sub(r"\b(add|create|schedule|remind|me|my)\b", "", text)
        cleaned = re.sub(r"\b(event|reminder|meeting)\b", "", cleaned)
        # Remove time references
        cleaned = re.sub(r"\b(tomorrow|friday|this week|next week|at|pm|am)\b", "", cleaned)
        cleaned = cleaned.strip()
        
        if cleaned:
            entities["event_name"] = cleaned
        
        return "calendar", entities
    
    def _extract_system_entities(self, text: str) -> Tuple[str, Dict[str, Any]]:
        """Extract system monitoring entities."""
        entities = {"action": "system_query"}

        # Extract what to check
        if re.search(r"\bscreenshot\b", text):
            entities["query"] = "screenshot"
        elif re.search(r"\b(battery|charge|charging)\b", text):
            entities["query"] = "battery"
        elif re.search(r"\b(ram|memory)\b", text):
            entities["query"] = "ram"
        elif re.search(r"\bcpu\b", text):
            entities["query"] = "cpu"
        elif re.search(r"\bdisk\b", text):
            entities["query"] = "disk"
        elif re.search(r"\b(processes|running)\b", text):
            entities["query"] = "processes"
        elif re.search(r"\buptime\b", text):
            entities["query"] = "uptime"
        elif re.search(r"\btemperature\b", text):
            entities["query"] = "temperature"
        else:
            entities["query"] = "general"

        return "system", entities
    
    def _extract_app_entities(self, text: str) -> Tuple[str, Dict[str, Any]]:
        """Extract application launch entities."""
        entities = {"action": "open_app"}
        
        app_map = {
            "youtube": "YouTube",
            "google": "Browser",
            "firefox": "Firefox",
            "vscode": "VS Code",
            "code": "VS Code",
            "terminal": "Terminal",
            "downloads": "Downloads",
            "workspace": "Workspace",
        }
        
        for key, app_name in app_map.items():
            if key in text:
                entities["app_name"] = app_name
                entities["app_key"] = key
                break
        
        return "open_app", entities
    
    def _extract_browser_entities(self, text: str) -> Tuple[str, Dict[str, Any]]:
        """Extract browser/search entities."""
        entities = {"action": "browser_action"}
        
        # Search for pattern
        search_match = re.search(r"\bsearch\s+for\s+(.+)", text)
        if search_match:
            entities["query"] = search_match.group(1).strip()
            entities["action"] = "search"
            return "browser", entities

        # Open the calendar view (shows dates even with no events)
        if re.search(r"\b(?:open|go to)\s+(?:my\s+)?calend[ae]r\b", text):
            entities["url"] = "https://calendar.google.com"
            entities["site"] = "calendar"
            return "browser", entities

        # Open specific site
        site_map = {
            "youtube": "youtube.com",
            "github": "github.com",
        }
        
        for site, url in site_map.items():
            if f"open {site}" in text or f"go to {site}" in text:
                entities["url"] = url
                entities["site"] = site
                break
        
        return "browser", entities
    
    def extract_tamil_entities(self, text: str) -> Dict[str, Any]:
        """Extract entities from Tamil/Tanglish text.

        Handles code-mixed Tamil-English phrases such as
        "naalai kaalai 10 maniku" (tomorrow morning at 10 o'clock).
        """
        entities = {}

        # Common Tamil words (Tanglish transliteration) in code-mixed context
        tamil_keywords = {
            "naalai": "tomorrow",
            "indru": "today",
            "kaalai": "morning",
            "maalai": "evening",
            "iravu": "night",
            "manniku": "minute",
            "mani": "o'clock",
            "naal": "day",
            "week": "week",
        }

        text_lower = text.lower()
        for tamil_word, english_equiv in tamil_keywords.items():
            if re.search(rf"\b{re.escape(tamil_word)}\b", text_lower):
                entities[f"tamil_{tamil_word}"] = english_equiv

        return entities