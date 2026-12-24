"""JARVIS FastAPI Application.

Serves the REST API for the dashboard frontend and external clients.

Run with:  python -m app.main   (preferred)
      or:  uvicorn app.api.main:app --host 127.0.0.1 --port 8000
"""

import logging
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import __version__
from app.api.schemas import (
    BrowserStateResponse,
    ChatRequest,
    ChatResponse,
    HealthResponse,
    ToolCallOut,
)
from app.core.config import settings
from app.core.logging_config import setup_logging

logger = logging.getLogger(__name__)

_SAFE_TTS_NAME = re.compile(r"^tts_\d+\.wav$")


class SpeakRequest(BaseModel):
    """POST /voice/speak payload."""

    text: str = Field(..., min_length=1, max_length=2000)
    language: Optional[str] = None


def create_app(assistant: Optional[Any] = None, memory: Optional[Any] = None) -> FastAPI:
    """Application factory.

    Args:
        assistant: Pre-built Assistant instance (used by tests). When None,
            a real Assistant is created during startup.
        memory: Pre-built MemoryManager (used by tests). When None, a real
            SQLite-backed manager is created during startup.

    Returns:
        Configured FastAPI instance.
    """
    setup_logging(settings.logs_dir)
    state: dict[str, Any] = {"assistant": assistant, "memory": memory,
                             "_owns_memory": False}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        import asyncio

        # Voice stack is always available (lazy OpenAI clients, no side effects)
        from app.voice.audio_manager import AudioManager
        from app.voice.speech_to_text import SpeechToText
        from app.voice.text_to_speech import TextToSpeech

        audio = AudioManager()
        state["audio"] = audio
        state["stt"] = SpeechToText.from_settings(settings)
        state["tts"] = TextToSpeech.from_settings(settings, audio=audio)

        if state.get("memory") is None:
            from app.memory.memory_manager import MemoryManager

            state["memory"] = MemoryManager(str(settings.db_path))
            state["memory"].initialize()
            state["_owns_memory"] = True

        if state["assistant"] is None:
            from app.core.assistant import Assistant

            # tts enables "stop reading"/barge-in inside the assistant
            state["assistant"] = Assistant(
                settings=settings, memory=state["memory"],
                tts=state.get("tts"),
            )
            logger.info(
                "JARVIS started | model=%s | ai_configured=%s",
                settings.openai_model,
                settings.is_configured(),
            )

        loop = asyncio.get_running_loop()
        wake = None
        notifier = None

        # --- Phase 8: always-on wake word (opt-in via WAKE_WORD_ENABLED) ---
        if settings.wake_word_enabled and audio.available:
            from app.voice.wake_word import WakeService

            async def voice_turn() -> None:
                """Full voice turn: listen → transcribe → think → speak."""
                import anyio

                from app.core.logging_config import audit_action

                try:
                    wav = await anyio.to_thread.run_sync(audio.record_until_silence, 8.0)
                    if not wav:
                        return
                    stt = state.get("stt")
                    result = await anyio.to_thread.run_sync(
                        stt.transcribe, wav, "wake.wav"
                    )
                    text = (result or {}).get("text", "").strip()
                    if not text:
                        return
                    audit_action("voice_turn", f"heard: {text[:80]}")
                    asst = state.get("assistant")
                    resp = await asst.process(text)
                    tts = state.get("tts")
                    if tts is not None and resp.text:
                        await anyio.to_thread.run_sync(tts.speak, resp.text, None)
                except Exception:
                    logger.exception("Voice turn failed")

            def on_wake() -> None:
                from app.core.notifier import notify

                notify("JARVIS", "Listening…")
                asyncio.run_coroutine_threadsafe(voice_turn(), loop)

            wake = WakeService(
                on_wake, sensitivity=settings.wake_sensitivity
            )
            if not wake.start():
                wake = None
        state["wake"] = wake

        # --- Phase 8: reminder notifications -------------------------------
        if settings.notifications_enabled and state.get("memory") is not None:
            from app.core.notifier import ReminderNotifier

            notifier = ReminderNotifier(
                get_reminders=state["memory"].get_upcoming_reminders
            )
            notifier.start()
        state["notifier"] = notifier

        # --- proactive alerts: battery / disk / meeting in 10 minutes ------
        alerts = None
        if settings.notifications_enabled and settings.alerts_enabled:
            from app.calendar.calendar_manager import CalendarManager
            from app.core.notifier import SystemAlertWatcher
            from app.system.system_monitor import SystemMonitor

            def todays_events() -> dict:
                manager = CalendarManager(settings)
                if not manager.is_configured():
                    return {"success": False, "available": False}
                return manager.list_events("today")

            alerts = SystemAlertWatcher(
                SystemMonitor(), get_events=todays_events,
                timezone=getattr(settings, "timezone", "Asia/Kolkata"))
            alerts.start()
        state["alerts"] = alerts

        yield
        # Shutdown: stop background services, audio, memory
        if wake is not None:
            wake.stop()
        if notifier is not None:
            notifier.stop()
        if alerts is not None:
            alerts.stop()
        audio.stop()
        if state["_owns_memory"] and state.get("memory") is not None:
            state["memory"].close()

    app = FastAPI(title="JARVIS AI Assistant", version=__version__, lifespan=lifespan)

    # ---------------------------------------------------------------- routes

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(
            status="healthy",
            ai_configured=settings.is_configured(),
            version=__version__,
        )

    @app.post("/chat", response_model=ChatResponse)
    async def chat(req: ChatRequest) -> ChatResponse:
        asst = state.get("assistant")
        if asst is None:
            raise HTTPException(status_code=503, detail="Assistant not initialized yet")

        result = await asst.process(req.message)
        return ChatResponse(
            reply=result.text,
            intent=result.intent,
            entities=result.entities,
            tool_calls=[ToolCallOut(**tc) for tc in result.tool_calls],
            needs_confirmation=result.needs_confirmation,
            confirmation=result.confirmation,
            browser=result.browser,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )

    @app.get("/api/browser", response_model=BrowserStateResponse)
    async def browser_state() -> BrowserStateResponse:
        """Controlled-browser status for the dashboard Browser panel."""
        from app.system.browser_session import get_manager

        return BrowserStateResponse(**get_manager().snapshot())

    @app.get("/api/system")
    async def system_stats() -> dict:
        """Live system stats for the dashboard cards."""
        from app.system.system_monitor import SystemMonitor

        return SystemMonitor().get_system_stats()

    @app.get("/api/conversation")
    async def conversation(limit: int = 30) -> dict:
        """Recent conversation history from SQLite."""
        memory = state.get("memory")
        if memory is None:
            return {"history": []}
        history = memory.get_recent_conversation(limit=min(max(limit, 1), 200))
        # Return oldest-first for natural display
        history.reverse()
        return {"history": history}

    @app.get("/api/reminders")
    async def reminders() -> dict:
        """Upcoming local reminders from SQLite."""
        memory = state.get("memory")
        if memory is None:
            return {"reminders": []}
        return {"reminders": memory.get_upcoming_reminders(limit=20)}

    # ---------------------------------------------------------- memory API

    @app.get("/api/apps")
    async def allowed_apps() -> dict:
        """Allowlisted apps + folders for the dashboard launcher grid."""
        from app.system.app_launcher import APP_ALLOWLIST
        from app.system.file_manager import FOLDER_ALLOWLIST

        return {
            "apps": [
                {"key": k, "description": v["description"], "command": v["command"]}
                for k, v in sorted(APP_ALLOWLIST.items())
            ],
            "folders": sorted(FOLDER_ALLOWLIST.keys()),
        }

    @app.get("/api/briefing")
    async def briefing() -> dict:
        """Today's briefing (calendar, reminders, health, facts) — no AI call."""
        import anyio

        from app.ai.tools import ToolRegistry
        from app.core.briefing import collect_briefing
        from app.system.system_monitor import SystemMonitor

        memory = state.get("memory")
        return await anyio.to_thread.run_sync(
            lambda: collect_briefing(
                ToolRegistry(settings, memory=memory), memory, SystemMonitor(),
                timezone=getattr(settings, "timezone", "Asia/Kolkata")))

    @app.get("/api/memories")
    async def memories() -> dict:
        """Everything JARVIS remembers (preferences, apps, projects, ...)."""
        memory = state.get("memory")
        if memory is None:
            return {"available": False}
        return {
            "available": True,
            "facts": memory.list_facts(),
            "preferences": memory.list_preferences(),
            "frequently_used_apps": memory.get_tracked_apps(limit=20),
            "projects": memory.get_all_projects(),
            "reminders": memory.list_all_reminders(limit=50),
            "conversation_count": len(memory.get_recent_conversation(limit=200)),
        }

    @app.get("/api/memories/preferences/{key}")
    async def get_preference(key: str) -> dict:
        memory = state.get("memory")
        if memory is None:
            raise HTTPException(status_code=503, detail="Memory not initialized")
        value = memory.get_user_preference(key)
        if value is None:
            raise HTTPException(status_code=404, detail="Preference not found")
        return {"key": key, "value": value}

    @app.put("/api/memories/preferences/{key}")
    async def put_preference(key: str, payload: dict) -> dict:
        if "value" not in payload:
            raise HTTPException(status_code=422, detail="Missing 'value'")
        memory = state.get("memory")
        if memory is None:
            raise HTTPException(status_code=503, detail="Memory not initialized")
        memory.set_user_preference(key, payload["value"])
        return {"key": key, "value": payload["value"], "updated": True}

    @app.delete("/api/memories/preferences/{key}")
    async def delete_preference(key: str) -> dict:
        memory = state.get("memory")
        if memory is None:
            raise HTTPException(status_code=503, detail="Memory not initialized")
        removed = memory.delete_user_preference(key)
        if not removed:
            raise HTTPException(status_code=404, detail="Preference not found")
        return {"deleted": key}

    @app.post("/api/memories/facts")
    async def add_fact(payload: dict) -> dict:
        """Save one fact about the user (same rules as voice)."""
        memory = state.get("memory")
        if memory is None:
            raise HTTPException(status_code=503, detail="Memory not initialized")
        fact = payload.get("fact")
        if not isinstance(fact, str):
            raise HTTPException(status_code=422, detail="Missing 'fact'")
        category = payload.get("category")
        result = memory.add_fact(
            fact, category=category if isinstance(category, str) else None,
            source="api")
        if not result.get("success"):
            raise HTTPException(status_code=422, detail=result.get("error"))
        return result

    @app.delete("/api/memories/facts/{fact_id}")
    async def delete_fact(fact_id: int) -> dict:
        memory = state.get("memory")
        if memory is None:
            raise HTTPException(status_code=503, detail="Memory not initialized")
        if not memory.delete_facts([fact_id]):
            raise HTTPException(status_code=404, detail="Fact not found")
        return {"deleted": fact_id}

    @app.get("/api/todos")
    async def list_todos(include_done: bool = False) -> dict:
        memory = state.get("memory")
        if memory is None:
            raise HTTPException(status_code=503, detail="Memory not initialized")
        return {"todos": memory.list_todos(include_done=include_done)}

    @app.post("/api/todos")
    async def add_todo(payload: dict) -> dict:
        memory = state.get("memory")
        if memory is None:
            raise HTTPException(status_code=503, detail="Memory not initialized")
        text = payload.get("text")
        if not isinstance(text, str):
            raise HTTPException(status_code=422, detail="Missing 'text'")
        result = memory.add_todo(text)
        if not result.get("success"):
            raise HTTPException(status_code=422, detail=result.get("error"))
        return result

    @app.patch("/api/todos/{todo_id}")
    async def update_todo(todo_id: int, payload: dict) -> dict:
        memory = state.get("memory")
        if memory is None:
            raise HTTPException(status_code=503, detail="Memory not initialized")
        if not isinstance(payload.get("done"), bool):
            raise HTTPException(status_code=422, detail="Missing 'done' (true/false)")
        changed = (memory.complete_todos([todo_id]) if payload["done"]
                   else memory.reopen_todos([todo_id]))
        if not changed:
            raise HTTPException(status_code=404, detail="To-do not found")
        return {"id": todo_id, "done": payload["done"]}

    @app.delete("/api/todos/{todo_id}")
    async def delete_todo(todo_id: int) -> dict:
        memory = state.get("memory")
        if memory is None:
            raise HTTPException(status_code=503, detail="Memory not initialized")
        if not memory.delete_todos([todo_id]):
            raise HTTPException(status_code=404, detail="To-do not found")
        return {"deleted": todo_id}

    @app.delete("/api/conversation")
    async def clear_conversation() -> dict:
        memory = state.get("memory")
        if memory is None:
            raise HTTPException(status_code=503, detail="Memory not initialized")
        count = memory.clear_conversation()
        return {"cleared": count}

    @app.delete("/api/reminders/{reminder_id}")
    async def delete_reminder(reminder_id: int) -> dict:
        memory = state.get("memory")
        if memory is None:
            raise HTTPException(status_code=503, detail="Memory not initialized")
        removed = memory.delete_reminder(reminder_id)
        if not removed:
            raise HTTPException(status_code=404, detail="Reminder not found")
        return {"deleted": reminder_id}

    # ------------------------------------------------------------- voice API

    @app.get("/voice/status")
    async def voice_status() -> dict:
        """Microphone / playback / wake-word status for the UI."""
        audio = state.get("audio")
        status = audio.status() if audio else {}
        stt = state.get("stt")
        tts = state.get("tts")
        status["stt_configured"] = bool(stt and stt.is_configured)
        status["tts_configured"] = bool(tts and tts.is_configured)
        status["tts_voice"] = getattr(tts, "edge_voice", None)
        wake = state.get("wake")
        status["wake_word"] = wake.status() if wake else {"enabled": False}
        return status

    @app.post("/voice/transcribe")
    async def transcribe(file: UploadFile = File(...)) -> dict:
        """Upload recorded audio (wav/webm/mp3...) → text via Whisper."""
        stt = state.get("stt")
        if stt is None:
            return {"success": False, "error": "STT not initialized."}
        data = await file.read()
        if not data:
            return {"success": False, "error": "Empty audio upload."}
        filename = file.filename or "audio.wav"
        # Run blocking API call off the event loop
        import anyio

        result = await anyio.to_thread.run_sync(stt.transcribe, data, filename)
        if result.get("success") and result.get("text"):
            logger.info("Transcribed %s chars from %s", len(result["text"]), filename)
        return result

    @app.post("/voice/speak")
    async def speak(req: SpeakRequest) -> dict:
        """Speak text through the system speakers (interruptible)."""
        tts = state.get("tts")
        if tts is None:
            return {"success": False, "error": "TTS not initialized."}
        import anyio

        result = await anyio.to_thread.run_sync(tts.speak, req.text, req.language)
        return result

    @app.post("/voice/stop")
    async def voice_stop() -> dict:
        """Interrupt current speech playback."""
        tts = state.get("tts")
        audio = state.get("audio")
        stopped = False
        if tts is not None:
            stopped = tts.stop()
        elif audio is not None:
            stopped = audio.stop()
        return {"success": True, "interrupted": stopped}

    @app.get("/voice/audio/{name}")
    async def voice_audio(name: str) -> Response:
        """Serve generated TTS audio saved for browser playback."""
        if not _SAFE_TTS_NAME.match(name):
            raise HTTPException(status_code=400, detail="Invalid audio name")
        path = settings.db_path.parent / "tts" / name
        if not path.exists():
            raise HTTPException(status_code=404, detail="Audio not found")
        return Response(content=path.read_bytes(), media_type="audio/wav")

    @app.get("/")
    async def index() -> FileResponse:
        page = settings.frontend_dir / "index.html"
        if not page.exists():
            return JSONResponse({"message": "JARVIS is running", "frontend": "missing"})
        return FileResponse(page)

    # Frontend assets: /static/css/..., /static/js/...
    if settings.frontend_dir.exists():
        app.mount("/static", StaticFiles(directory=str(settings.frontend_dir)), name="static")

    return app


# Module-level app for `uvicorn app.api.main:app`
app = create_app()


def main() -> None:
    """Run the JARVIS server with uvicorn."""
    import uvicorn

    if not settings.is_configured():
        logger.warning(
            "OPENAI_API_KEY is not set — chat will be limited to local "
            "fast-paths (open apps, system stats)."
        )

    logger.info("Starting JARVIS on http://%s:%s", settings.host, settings.port)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
