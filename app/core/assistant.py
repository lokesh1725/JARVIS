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
from app.core.config import Settings, settings as default_settings
from app.core.intent_handler import IntentHandler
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


class Assistant:
    """Top-level JARVIS assistant pipeline."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        memory: Any = None,
        ai_client: Optional[OpenAIClient] = None,
    ) -> None:
        self.settings = settings or default_settings
        self.memory = memory
        self.intents = IntentHandler(self.settings)
        self.tools = ToolRegistry(self.settings, memory=memory)
        self.monitor = SystemMonitor()
        self.ai = ai_client or OpenAIClient(self.settings.openai_api_key, settings=self.settings)
        self.pending: Optional[PendingAction] = None

    # ------------------------------------------------------------------ api

    async def process(self, text: str) -> AssistantResponse:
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

        # 2) Classify intent
        intent, entities = self.intents.classify_intent(text)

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

        # 4) LLM path with tool calling
        resp = await self._llm_path(text, intent, entities)
        self._remember(resp.text)
        return resp

    # ---------------------------------------------------------- fast paths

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
        """Handle safe browser intents locally (no API key required)."""
        from app.system import browser as browser_mod

        action = str(entities.get("action", "") or "")
        if action == "search" and entities.get("query"):
            query = str(entities["query"])
            engine = "youtube" if "youtube" in query.lower() else "google"
            result = browser_mod.search(query, engine=engine)
            reply = f"Searching for {query}." if result.get("success") else (
                f"Search failed: {result.get('error', 'unknown error')}"
            )
        elif entities.get("site"):
            site = str(entities["site"])
            result = browser_mod.open_site(site)
            reply = f"Opening {site}." if result.get("success") else (
                f"Couldn't open {site}: {result.get('error', 'unknown error')}"
            )
        elif entities.get("url"):
            url = str(entities["url"])
            if not url.startswith(("http://", "https://")):
                url = "https://" + url
            result = browser_mod.open_url(url)
            reply = f"Opening {url}." if result.get("success") else (
                f"Couldn't open it: {result.get('error', 'unknown error')}"
            )
        else:
            return None

        return AssistantResponse(
            text=reply,
            intent="browser",
            entities=entities,
            tool_calls=[{"name": "browser_action",
                         "arguments": {"action": action or "navigate"}, "result": result}],
        )

    def _fast_system(self, entities: Dict[str, Any]) -> Optional[AssistantResponse]:
        """Answer system queries from live data without calling the model."""
        query = str(entities.get("query", "general")).lower()
        metric_map = {
            "ram": "ram",
            "cpu": "cpu",
            "disk": "disk",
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
