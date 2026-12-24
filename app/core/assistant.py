"""JARVIS Assistant Orchestrator.

Ties together intent classification, safe tool execution, the OpenAI
Responses brain and SQLite memory into a single conversational pipeline.

Flow for every user message:
  1. record in SQLite history
  2. resolve any pending confirmation (yes/no)
  3. classify intent
  4. deterministic fast-path for safe actions (launch app, system stats)
  5. otherwise: OpenAI Responses API with tool calling
  6. record assistant reply, return structured response
"""

import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.ai.openai_client import AIResult, OpenAIClient
from app.ai.tools import ToolRegistry
from app.core.briefing import collect_briefing
from app.core.config import Settings, settings as default_settings
from app.core.intent_handler import IntentHandler
from app.memory import facts as fact_rules
from app.system.system_monitor import SystemMonitor

logger = logging.getLogger(__name__)

_CONFIRM_PAT = re.compile(
    r"^(yes|yeah|yep|ok|okay|sure|confirm|do it|please|proceed|ஆம்|சரி|sari)\b",
    re.IGNORECASE,
)
_DENY_PAT = re.compile(
    r"^(no|nope|cancel|stop|don'?t|do not|இல்லை|வேண்டாம்)\b",
    re.IGNORECASE,
)


@dataclass
class PendingAction:
    """A tool result that requires explicit user confirmation."""

    id: str
    tool_name: str
    arguments: Dict[str, Any]
    summary: str


@dataclass
class AssistantResponse:
    """Structured reply returned to the API/UI layer."""

    text: str
    intent: str = "chat"
    entities: Dict[str, Any] = field(default_factory=dict)
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    needs_confirmation: bool = False
    confirmation: Optional[Dict[str, Any]] = None
    browser: Optional[Dict[str, Any]] = None  # Phase 10 browser snapshot


class Assistant:
    """Top-level JARVIS assistant pipeline."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        memory: Any = None,
        ai_client: Optional[OpenAIClient] = None,
        tts: Any = None,
    ) -> None:
        self.settings = settings or default_settings
        self.memory = memory
        self.intents = IntentHandler(self.settings)
        self.tools = ToolRegistry(self.settings, memory=memory)
        self.monitor = SystemMonitor()
        self.ai = ai_client or OpenAIClient(self.settings.openai_api_key, settings=self.settings)
        self.tts = tts  # optional: enables "stop reading" + barge-in
        self.pending: Optional[PendingAction] = None

    # ------------------------------------------------------------------ api

    async def process(self, text: str) -> AssistantResponse:
        """Process one user message and return the assistant's reply."""
        # Barge-in: a new command always interrupts current speech
        # (page reading, spoken replies) before anything else happens.
        if self.tts is not None:
            try:
                if getattr(self.tts, "is_playing", False):
                    self.tts.stop()
            except Exception:
                logger.debug("TTS barge-in stop failed", exc_info=True)

        resp = await self._process_inner(text)
        try:
            from app.system.browser_session import get_manager

            resp.browser = get_manager().snapshot()
        except Exception:
            logger.debug("Browser snapshot unavailable", exc_info=True)
        return resp

    async def _process_inner(self, text: str) -> AssistantResponse:
        """Process one user message and return the assistant's reply."""
        text = (text or "").strip()
        if not text:
            return AssistantResponse(text="I didn't catch that. Could you repeat?")

        if self.memory:
            try:
                self.memory.record_user_input(text)
            except Exception:
                logger.debug("Failed to record user input", exc_info=True)

        # 1) Resolve a pending confirmation first
        if self.pending is not None:
            resp = self._handle_confirmation(text)
            if resp is not None:
                self._remember(resp.text)
                return resp

        # 2) Classify intent (browser context resolves implicit commands)
        intent, entities = self.intents.classify_intent(
            text, browser_context=self._browser_context())

        # 3) Deterministic fast-paths (no API cost, instant)
        if intent == "open_app":
            resp = self._fast_open_app(entities)
            if resp is not None:
                self._remember(resp.text)
                return resp

        if intent == "system":
            resp = self._fast_system(entities)
            if resp is not None:
                self._remember(resp.text)
                return resp

        if intent == "browser":
            resp = self._fast_browser(entities)
            if resp is not None:
                self._remember(resp.text)
                return resp

        if intent == "briefing":
            resp = self._fast_briefing(entities)
            self._remember(resp.text)
            return resp

        if intent == "todo":
            resp = self._fast_todo(entities)
            if resp is not None:
                self._remember(resp.text)
                return resp
            intent, entities = "chat", {"text": text}  # loose phrase, no match

        if intent == "memory":
            resp = self._fast_memory(entities)
            self._remember(resp.text)
            return resp

        if intent == "exit":
            resp = AssistantResponse(text="Goodbye. Have a great day!", intent="exit")
            self._remember(resp.text)
            return resp

        if intent == "close_website":
            resp = AssistantResponse(
                text="Closing the JARVIS website.",
                intent="close_website",
                entities=entities,
            )
            self._remember(resp.text)
            return resp

        # 3b) Gemini structured fallback for browser-like utterances the
        #     regex parser did not understand (validated before execution).
        if intent in ("chat", "browser"):
            resp = await self._browser_nlu_fallback(text, intent, entities)
            if resp is not None:
                self._remember(resp.text)
                return resp

        # 4) LLM path with tool calling
        resp = await self._llm_path(text, intent, entities)
        self._remember(resp.text)
        return resp

    # ---------------------------------------------------------- fast paths

    def briefing(self) -> Dict[str, Any]:
        """Today's briefing: {"text", "sections"} — no AI call."""
        return collect_briefing(
            self.tools, self.memory, self.monitor,
            timezone=getattr(self.settings, "timezone", "Asia/Kolkata"))

    def _fast_briefing(self, entities: Dict[str, Any]) -> AssistantResponse:
        data = self.briefing()
        return AssistantResponse(
            text=data["text"], intent="briefing",
            entities={**entities, "sections": data["sections"]})

    def _fast_todo(self, entities: Dict[str, Any]) -> Optional[AssistantResponse]:
        """add / show / done / remove to-dos — local, no AI call.

        Returns None for a "loose" phrase ("I finished the book") that
        matches nothing on the list, so it goes to the normal chat path.
        """
        action = entities.get("action")
        item = entities.get("item", "")
        if (entities.get("loose") and self.memory is not None
                and not self.memory.find_todos(item)):
            return None

        def reply(text: str, name: Optional[str] = None,
                  args: Optional[Dict[str, Any]] = None,
                  result: Optional[Dict[str, Any]] = None) -> AssistantResponse:
            calls = [{"name": name, "arguments": args, "result": result}] if name else []
            return AssistantResponse(text=text, intent="todo", entities=entities,
                                     tool_calls=calls)

        if self.memory is None:
            return reply("Memory is not available right now.")

        if action == "list":
            todos = [t["text"] for t in self.memory.list_todos()]
            if not todos:
                return reply("Your to-do list is empty.")
            word = "thing" if len(todos) == 1 else "things"
            return reply(f"You have {len(todos)} {word} on your list: "
                         f"{fact_rules.spoken_list(todos)}.")

        if action == "add":
            args = {"text": item}
            result = self.tools.execute("add_todo", args)
            if not result.get("success"):
                text = result.get("error", "I couldn't add that.")
            elif result.get("created"):
                text = f"Added to your list: {result['text']}."
            else:
                text = f"That's already on your list: {result['text']}."
            return reply(text, "add_todo", args, result)

        if action == "done":
            args = {"query": item}
            result = self.tools.execute("complete_todo", args)
            text = (f"Nice! Marked done: {result['text']}." if result.get("success")
                    else result.get("error", "I couldn't find that."))
            return reply(text, "complete_todo", args, result)

        # remove: ask yes/no first (deletes only on "yes")
        args = {"query": item}
        result = json.loads(self._tool_executor("remove_todo", json.dumps(args)))
        if result.get("requires_confirmation") and self.pending is not None:
            resp = reply(f"Should I {self.pending.summary}? (yes/no)",
                         "remove_todo", args, result)
            resp.needs_confirmation = True
            resp.confirmation = self._pending_payload()
            return resp
        return reply(result.get("error", "I couldn't find that."))

    def _fast_memory(self, entities: Dict[str, Any]) -> AssistantResponse:
        """remember / forget / list facts — local, no AI call."""
        action = entities.get("action")

        if self.memory is None:
            return AssistantResponse(text="Memory is not available right now.",
                                     intent="memory", entities=entities)

        if action == "list":
            facts = [f["fact"] for f in self.memory.list_facts()]
            text = (f"Here's what I know about you: {fact_rules.spoken_list(facts)}."
                    if facts else
                    "I don't have any facts about you yet. Say "
                    "\"remember that ...\" to teach me.")
            return AssistantResponse(text=text, intent="memory", entities=entities)

        if action == "remember":
            if not entities.get("fact"):
                return AssistantResponse(
                    text="What should I remember? For example: "
                         "\"remember that my manager is Ravi\".",
                    intent="memory", entities=entities)
            args = {"fact": entities["fact"], "source": "voice"}
            result = self.tools.execute("remember_fact", args)
            if not result.get("success"):
                text = result.get("error", "I couldn't save that.")
            elif result.get("created"):
                text = f"Got it. I'll remember: {result['fact']}."
            else:
                text = f"I already know that: {result['fact']}."
            return AssistantResponse(
                text=text, intent="memory", entities=entities,
                tool_calls=[{"name": "remember_fact", "arguments": args,
                             "result": result}])

        # forget: find matches, then ask yes/no (deletes only on "yes")
        args = {"query": entities.get("query", "")}
        result = json.loads(self._tool_executor("forget_fact", json.dumps(args)))
        if result.get("requires_confirmation") and self.pending is not None:
            return AssistantResponse(
                text=f"Should I {self.pending.summary}? (yes/no)",
                intent="memory", entities=entities,
                tool_calls=[{"name": "forget_fact", "arguments": args,
                             "result": result}],
                needs_confirmation=True, confirmation=self._pending_payload())
        return AssistantResponse(
            text=result.get("error", "I couldn't find that."),
            intent="memory", entities=entities)

    def _fast_open_app(self, entities: Dict[str, Any]) -> Optional[AssistantResponse]:
        """Launch allowlisted apps/folders directly without calling the model."""
        app_key = str(entities.get("app_key", "")).strip().lower()
        if app_key == "code":
            app_key = "vscode"
        if not app_key:
            return None

        # Folder keys (downloads, workspace, ...) go through the safe folder opener
        from app.system.file_manager import FOLDER_ALLOWLIST

        if app_key in FOLDER_ALLOWLIST:
            result = self.tools.execute("open_folder", {"folder": app_key})
            label = entities.get("app_name") or app_key.title()
            if result.get("success"):
                return AssistantResponse(
                    text=f"Opening your {label} folder.",
                    intent="open_app",
                    entities=entities,
                    tool_calls=[{"name": "open_folder", "arguments": {"folder": app_key},
                                 "result": result}],
                )
            return AssistantResponse(
                text=f"I couldn't open {label}: {result.get('error', 'unknown error')}",
                intent="open_app",
                entities=entities,
                tool_calls=[{"name": "open_folder", "arguments": {"folder": app_key},
                             "result": result}],
            )

        # Only fast-path when the launcher can validate it; otherwise fall
        # through to the LLM (which will answer honestly).
        if self.tools.launcher.validate_app(app_key) is None:
            return None

        # Site-type apps go through the browser manager so the controlled
        # window + context are maintained (falls back to the launcher when
        # automation is off or unavailable → identical legacy behavior).
        if app_key in ("youtube", "google"):
            from app.system import browser as browser_mod
            from app.system.browser_session import get_manager

            manager = get_manager()
            if manager.automation_enabled or manager.session is not None:
                result = browser_mod.open_site(app_key)
                if result.get("success"):
                    from app.system.browser_session import site_display

                    label = site_display(app_key)
                    return AssistantResponse(
                        text=f"Opening {label}.",
                        intent="open_app",
                        entities=entities,
                        tool_calls=[{"name": "browser_action",
                                     "arguments": {"action": "open_site",
                                                   "site": app_key},
                                     "result": result}],
                    )

        result = self.tools.execute("launch_application", {"app": app_key})
        label = entities.get("app_name") or app_key
        if result.get("success"):
            return AssistantResponse(
                text=f"Opening {label}.",
                intent="open_app",
                entities=entities,
                tool_calls=[{"name": "launch_application", "arguments": {"app": app_key},
                             "result": result}],
            )
        return AssistantResponse(
            text=f"I couldn't open {label}: {result.get('error', 'unknown error')}",
            intent="open_app",
            entities=entities,
            tool_calls=[{"name": "launch_application", "arguments": {"app": app_key},
                         "result": result}],
        )

    def _fast_browser(self, entities: Dict[str, Any]) -> Optional[AssistantResponse]:
        """Execute a validated browser command locally (no API key needed)."""
        from app.ai.browser_command import BrowserCommand

        command = BrowserCommand.from_entities(entities)
        if command is None:
            # Legacy entity shapes from older extraction paths
            action = str(entities.get("action", "") or "")
            if action == "search" and entities.get("query"):
                command = BrowserCommand(action="search",
                                         query=str(entities["query"]),
                                         source="legacy")
            elif entities.get("site"):
                command = BrowserCommand(action="open_site",
                                         site=str(entities["site"]),
                                         source="legacy")
            elif entities.get("url"):
                command = BrowserCommand(action="open_url",
                                         url=str(entities["url"]),
                                         source="legacy")
            else:
                return None
        return self._run_browser_command(command)

    async def _browser_nlu_fallback(
        self, text: str, intent: str, entities: Dict[str, Any]
    ) -> Optional[AssistantResponse]:
        """Gemini structured parse for browser-like text regex didn't get."""
        from app.ai import browser_nlu

        if not browser_nlu.looks_like_browser_command(text):
            return None
        # Gemini round-trip takes ~1s: tell the dashboard what's happening
        try:
            from app.system.browser_session import get_manager

            get_manager().note_status("UNDERSTANDING COMMAND", "running")
        except Exception:
            logger.debug("status update failed", exc_info=True)
        command = await browser_nlu.parse_with_gemini(
            text, context=self._browser_context(), ai_client=self.ai)
        if command is None:
            return None
        return self._run_browser_command(command)

    def _run_browser_command(self, command: Any) -> Optional[AssistantResponse]:
        """Run one BrowserCommand: confirmation gate → manager → reply."""
        from app.system import browser as browser_mod
        from app.system.browser_session import get_manager

        # "stop reading" interrupts spoken page content / replies
        if command.action == "stop_reading":
            stopped = False
            if self.tts is not None:
                try:
                    # barge-in in process() may have already stopped it
                    if getattr(self.tts, "is_playing", False):
                        stopped = bool(self.tts.stop())
                    else:
                        stopped = True
                except Exception:
                    logger.debug("tts stop failed", exc_info=True)
            reply = "Stopped reading." if stopped else "Stopped."
            return AssistantResponse(text=reply, intent="browser",
                                     entities=command.to_entities(),
                                     tool_calls=[])

        # Sensitive operations always go through the confirmation gate
        if command.requires_confirmation:
            self.pending = PendingAction(
                id=uuid.uuid4().hex[:8],
                tool_name="browser_action",
                arguments=self._browser_action_kwargs(command),
                summary=command.summary(),
            )
            return AssistantResponse(
                text=f"{command.summary()} — should I go ahead? (yes/no)",
                intent="browser",
                entities=command.to_entities(),
                needs_confirmation=True,
                confirmation=self._pending_payload(),
            )

        kwargs = self._browser_action_kwargs(command)
        result = browser_mod.browser_action(**kwargs)
        reply = self._browser_reply(command, result)
        return AssistantResponse(
            text=reply,
            intent="browser",
            entities=command.to_entities(),
            tool_calls=[{"name": "browser_action", "arguments": kwargs,
                         "result": result}],
        )

    @staticmethod
    def _browser_action_kwargs(command: Any) -> Dict[str, Any]:
        kwargs: Dict[str, Any] = {"action": command.action}
        for key in ("url", "query", "site", "index", "direction",
                    "link_name", "tab_index", "target"):
            value = getattr(command, key, None)
            if value is not None:
                kwargs[key] = value
        if getattr(command, "raw", ""):
            kwargs["raw_text"] = command.raw
        return kwargs

    @staticmethod
    def _browser_reply(command: Any, result: Dict[str, Any]) -> str:
        """Spoken confirmation for a completed browser action."""
        from app.system.browser_session import site_display

        if not result.get("success"):
            error = str(result.get("error", "unknown error"))
            if command.action == "search":
                return f"Search failed: {error}"
            if command.action == "open_site":
                return f"Couldn't open {command.site}: {error}"
            if command.action == "open_url":
                return f"Couldn't open it: {error}"
            return f"I couldn't do that: {error}"

        action = command.action
        if action == "open_site":
            return f"Opening {site_display(str(command.site))}."
        if action == "open_url":
            return f"Opening {result.get('url', command.url)}."
        if action == "search":
            used = str(result.get("used") or result.get("site") or "google")
            if result.get("captcha_fallback"):
                return (f"Google asked for a robot check, so I searched "
                        f"{site_display(used)} for {command.query} instead.")
            return (f"Searching {site_display(used)} for "
                    f"{command.query}.")
        if action == "repeat_search":
            return f"Repeating the search for {result.get('query', '')}."
        if action == "play":
            if not result.get("played"):
                return (f"I opened YouTube results for {command.query}, but I "
                        f"can't press play without browser control.")
            title = str(result.get("title") or "").strip()
            return f"Playing {title} on YouTube." if title else \
                f"Playing {command.query} on YouTube."
        if action == "open_result":
            title = str(result.get("title") or "").strip()
            return (f"Opened result {result.get('index', command.index)}: "
                    f"{title}." if title else
                    f"Opened result {result.get('index', command.index)}.")
        if action == "click_link":
            return f"Clicked {command.link_name}."
        if action == "back":
            return "Going back."
        if action == "forward":
            return "Going forward."
        if action == "refresh":
            return "Page refreshed."
        if action == "home":
            return "Opened the homepage."
        if action == "new_tab":
            return "New tab opened."
        if action == "close_tab":
            return "Tab closed."
        if action in ("next_tab", "prev_tab", "switch_tab"):
            return f"Switched to tab {result.get('tab_index', '?')}."
        if action == "scroll":
            direction = str(command.direction or "down")
            labels = {"up": "up", "down": "down", "top": "the top",
                      "bottom": "the bottom"}
            return f"Scrolled to {labels.get(direction, direction)}."
        if action == "read_page":
            title = str(result.get("title") or "").strip()
            body = str(result.get("text") or "").strip()
            prefix = f"Reading {title}. " if title else "Here's the page. "
            return (prefix + body)[:1800]
        if action == "screenshot":
            if (command.target or "page") == "desktop":
                return f"Desktop screenshot saved to {result.get('path')}."
            return f"Screenshot saved to {result.get('path')}."
        if action == "zoom_in":
            return f"Zoomed in to {result.get('zoom', '?')} percent."
        if action == "zoom_out":
            return f"Zoomed out to {result.get('zoom', '?')} percent."
        if action in ("send_message", "submit_form", "download",
                      "purchase", "delete", "change_settings"):
            return f"Done — {command.summary()}."
        return "Done."

    @staticmethod
    def _browser_context() -> Dict[str, Any]:
        try:
            from app.system.browser_session import get_manager

            ctx = get_manager().context
            return {"site": ctx.site, "last_query": ctx.last_query,
                    "last_engine": ctx.last_engine,
                    "url": ctx.url, "title": ctx.title}
        except Exception:
            return {}

    def _fast_system(self, entities: Dict[str, Any]) -> Optional[AssistantResponse]:
        """Answer system queries from live data without calling the model."""
        query = str(entities.get("query", "general")).lower()

        # Desktop screenshot (Phase 10)
        if query == "screenshot":
            result = self.tools.execute("take_screenshot", {})
            if result.get("success"):
                reply = f"Screenshot saved to {result.get('path')}."
            else:
                reply = f"I couldn't take a screenshot: " \
                        f"{result.get('error', 'unknown error')}"
            return AssistantResponse(
                text=reply,
                intent="system",
                entities=entities,
                tool_calls=[{"name": "take_screenshot", "arguments": {},
                             "result": result}],
            )

        metric_map = {
            "ram": "ram",
            "cpu": "cpu",
            "disk": "disk",
            "battery": "battery",
            "processes": "processes",
            "uptime": "uptime",
            "temperature": "temperature",
            "general": "all",
        }
        metric = metric_map.get(query, "all")
        result = self.tools.execute("get_system_info", {"metric": metric})
        if not result.get("success"):
            return None

        reply = self._format_system_reply(metric, result.get("data"))
        return AssistantResponse(
            text=reply,
            intent="system",
            entities=entities,
            tool_calls=[{"name": "get_system_info", "arguments": {"metric": metric},
                         "result": {"success": True}}],
        )

    @staticmethod
    def _format_system_reply(metric: str, data: Any) -> str:
        """Render system metrics as a short spoken-friendly sentence."""
        if not isinstance(data, dict):
            return f"Here is the data: {data}"

        if metric == "ram":
            return (
                f"RAM: {data.get('available_gb')} GB free of {data.get('total_gb')} GB "
                f"({data.get('percent_used')}% used)."
            )
        if metric == "cpu":
            freq = data.get("cpu_freq_mhz")
            extra = f" at {freq} GHz" if freq else ""
            return f"CPU usage: {data.get('cpu_percent')}% across {data.get('cpu_count')} cores{extra}."
        if metric == "disk":
            return (
                f"Disk: {data.get('free_gb')} GB free of {data.get('total_gb')} GB "
                f"({data.get('percent_used')}% used)."
            )
        if metric == "battery":
            if not data:
                return "No battery detected — this looks like a desktop or the sensor is unavailable."
            state = "charging" if data.get("power_plugged") else "on battery"
            return f"Battery at {data.get('percent')}%, {state}."
        if metric == "uptime":
            return f"System uptime: {data.get('uptime')}."
        if metric == "temperature":
            sensors = data.get("sensors") or {}
            if not sensors:
                return "I couldn't read any temperature sensors on this hardware."
            parts = [f"{k}: {v}°C" for k, v in list(sensors.items())[:3]]
            return "Temperature — " + ", ".join(sensors and parts) + "."
        if metric == "processes":
            top = data.get("top") or []
            if not top:
                return "I couldn't read the process list."
            lines = [f"{p['name']} ({p['memory_mb']} MB)" for p in top[:5]]
            return "Top processes by memory: " + ", ".join(lines) + "."
        if metric == "network":
            recv = round(data.get("bytes_recv", 0) / (1024 * 1024), 1)
            sent = round(data.get("bytes_sent", 0) / (1024 * 1024), 1)
            return f"Network has transferred {recv} MB in and {sent} MB out since boot."
        # 'all'
        ram = data.get("ram", {})
        cpu = data.get("cpu", {})
        disk = data.get("disk", {})
        return (
            f"CPU at {cpu.get('cpu_percent')}%, RAM {ram.get('available_gb')} GB free "
            f"of {ram.get('total_gb')} GB, disk {disk.get('free_gb')} GB free, "
            f"uptime {data.get('uptime')}."
        )

    # ------------------------------------------------------- confirmations

    def _handle_confirmation(self, text: str) -> Optional[AssistantResponse]:
        """Handle yes/no for the pending confirmed action."""
        pending = self.pending
        if _CONFIRM_PAT.match(text):
            self.pending = None
            args = dict(pending.arguments)
            args["confirmed"] = True
            result = self.tools.execute(pending.tool_name, args)
            if result.get("success"):
                reply = f"Done — {pending.summary}."
            else:
                reply = f"I couldn't complete it: {result.get('error', 'unknown error')}"
            return AssistantResponse(
                text=reply,
                intent="confirm",
                tool_calls=[{"name": pending.tool_name, "arguments": args, "result": result}],
            )

        if _DENY_PAT.match(text):
            self.pending = None
            return AssistantResponse(text="Okay, cancelled. Nothing was changed.",
                                     intent="confirm")

        # Not a clear yes/no → ask again
        return AssistantResponse(
            text=f"{pending.summary} — should I go ahead? (yes/no)",
            intent="confirm",
            needs_confirmation=True,
            confirmation=self._pending_payload(),
        )

    def _pending_payload(self) -> Optional[Dict[str, Any]]:
        if not self.pending:
            return None
        return {
            "id": self.pending.id,
            "tool": self.pending.tool_name,
            "summary": self.pending.summary,
            "arguments": self.pending.arguments,
        }

    # ------------------------------------------------------------ LLM path

    async def _llm_path(self, text: str, intent: str, entities: Dict[str, Any]) -> AssistantResponse:
        context: Dict[str, Any] = {"intent": intent, "entities": entities}
        try:
            context["system_state"] = {"ram": self.monitor.get_ram_info()}
        except Exception:
            logger.debug("Could not read RAM for context", exc_info=True)
        if self.memory is not None:
            try:  # saved facts ride along with this call — no extra AI call
                context["user_facts"] = self.memory.facts_for_prompt(text)
            except Exception:
                logger.debug("Could not read user facts", exc_info=True)

        result: AIResult = await self.ai.generate_response(
            text,
            context=context,
            tools=self.tools.schemas,
            tool_executor=self._tool_executor,
        )

        reply_text = result.text
        confirmation = self._pending_payload()
        if result.error == "not_configured" and intent == "chat":
            # Give a useful local fallback when no API key is present.
            reply_text = (
                "I can still open apps and report system stats without an API key "
                f"({result.text})"
            )

        return AssistantResponse(
            text=reply_text,
            intent=intent,
            entities=entities,
            tool_calls=result.tool_calls,
            needs_confirmation=self.pending is not None,
            confirmation=confirmation,
        )

    def _tool_executor(self, name: str, arguments_json: str) -> str:
        """Wrapped tool executor used inside the model's tool loop."""
        result_json = self.tools.execute_json(name, arguments_json)
        try:
            result = json.loads(result_json)
        except json.JSONDecodeError:
            return result_json

        if result.get("requires_confirmation") and self.pending is None:
            proposed = result.get("proposed_action") or {}
            self.pending = PendingAction(
                id=uuid.uuid4().hex[:8],
                tool_name=name,
                arguments=proposed.get("arguments") or self._safe_args(arguments_json),
                summary=str(proposed.get("summary") or f"run {name}"),
            )
        return result_json

    @staticmethod
    def _safe_args(arguments_json: str) -> Dict[str, Any]:
        try:
            parsed = json.loads(arguments_json)
            return parsed if isinstance(parsed, dict) else {}
        except (json.JSONDecodeError, TypeError):
            return {}

    # -------------------------------------------------------------- memory

    def _remember(self, reply_text: str) -> None:
        if not self.memory:
            return
        try:
            self.memory.record_assistant_response(reply_text)
        except Exception:
            logger.debug("Failed to record assistant response", exc_info=True)
