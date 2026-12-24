"""JARVIS Configuration Module.

Handles environment variables and application settings.
Optimized for limited RAM (7GB) systems.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Project root (two levels up from app/core/config.py)
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def _env_bool(name: str, default: str = "True") -> bool:
    return os.getenv(name, default).strip().lower() == "true"


class Settings:
    """JARVIS settings loaded from environment (re-readable per instance)."""

    def __init__(self) -> None:
        # OpenAI (or any OpenAI-compatible provider: Gemini, Groq, ...)
        self.openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
        self.openai_model: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
        self.openai_stt_model: str = os.getenv("OPENAI_STT_MODEL", "whisper-1")
        self.openai_tts_model: str = os.getenv("OPENAI_TTS_MODEL", "gpt-4o-mini-tts")
        # Speech playback speed: 1.0 = normal, lower = slower (0.25–4.0)
        self.tts_speed: float = float(os.getenv("TTS_SPEED", "0.9"))
        # Female neural voice via edge-tts (free Microsoft voices, no key).
        # Any edge voice name works: en-IN-NeerjaNeural (default, Indian
        # English female), ta-IN-PallaviNeural (Tamil female), ...
        self.tts_voice: str = os.getenv("TTS_VOICE", "en-IN-NeerjaNeural")
        self.tts_edge_enabled: bool = _env_bool("TTS_EDGE_ENABLED", "True")
        self.openai_base_url: str = os.getenv(
            "OPENAI_BASE_URL", "https://api.openai.com/v1"
        ).rstrip("/")

        # Assistant
        self.assistant_name: str = os.getenv("ASSISTANT_NAME", "Jarvis")
        self.wake_word: str = os.getenv("WAKE_WORD", "Hey Jarvis")
        self.timezone: str = os.getenv("TIMEZONE", "Asia/Kolkata")

        # Voice
        self.voice_enabled: bool = _env_bool("VOICE_ENABLED")
        self.voice_language: str = os.getenv("VOICE_LANGUAGE", "en-IN")
        # NOTE: historical typo "TAMLIL_ENABLED" kept as fallback for old .env files
        self.tamil_enabled: bool = _env_bool(
            "TAMIL_ENABLED", os.getenv("TAMLIL_ENABLED", "True")
        )

        # System
        self.system_monitoring_enabled: bool = _env_bool("SYSTEM_MONITORING_ENABLED")

        # Voice / wake word (wake word OFF by default — opt-in via .env)
        self.wake_word_enabled: bool = _env_bool("WAKE_WORD_ENABLED", "False")
        self.wake_sensitivity: float = float(os.getenv("WAKE_SENSITIVITY", "0.5"))
        self.notifications_enabled: bool = _env_bool("NOTIFICATIONS_ENABLED")
        # Low battery / full disk / meeting-soon pop-ups (needs notifications)
        self.alerts_enabled: bool = _env_bool("ALERTS_ENABLED", "True")

        # Server
        self.host: str = os.getenv("HOST", "127.0.0.1")
        self.port: int = int(os.getenv("PORT", "8000"))

        # Browser automation (Phase 10) — Selenium-controlled Firefox.
        # When False (or unavailable) JARVIS falls back to opening pages in
        # the default browser without interaction control.
        self.browser_automation: bool = _env_bool("BROWSER_AUTOMATION", "True")
        self.browser_timeout: float = float(os.getenv("BROWSER_TIMEOUT", "10"))
        self.browser_profile_dir: Path = Path(
            os.getenv("BROWSER_PROFILE_DIR",
                      str(PROJECT_ROOT / "data" / "browser_profile"))
        )
        self.browser_screenshot_dir: Path = Path(
            os.getenv("BROWSER_SCREENSHOT_DIR",
                      str(PROJECT_ROOT / "data" / "screenshots"))
        )

        # Paths
        self.db_path: Path = Path(
            os.getenv("DB_PATH", str(PROJECT_ROOT / "data" / "jarvis_memory.db"))
        )
        self.logs_dir: Path = Path(os.getenv("LOGS_DIR", str(PROJECT_ROOT / "logs")))
        self.frontend_dir: Path = Path(
            os.getenv("FRONTEND_DIR", str(PROJECT_ROOT / "frontend"))
        )

        # Google Calendar
        self.google_client_id: str = os.getenv("GOOGLE_CLIENT_ID", "")
        self.google_client_secret: str = os.getenv("GOOGLE_CLIENT_SECRET", "")
        self.google_redirect_uri: str = os.getenv(
            "GOOGLE_REDIRECT_URI", "http://localhost:8080/callback"
        )

        # Create storage directories eagerly
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

    @property
    def audit_log_path(self) -> Path:
        return self.logs_dir / "audit.log"

    @property
    def app_log_path(self) -> Path:
        return self.logs_dir / "jarvis.log"

    def is_configured(self) -> bool:
        """Check if essential configuration is present."""
        return bool(
            self.openai_api_key and self.openai_api_key != "your_openai_api_key_here"
        )

    def get_voice_languages(self) -> dict:
        """Return supported voice language mappings."""
        return {
            "en-IN": "English",
            "ta-IN": "Tamil",
            "en-Tamil": "English with Tamil",
            "ta-English": "Tamil with English (Tanglish)",
        }


# Singleton instance
settings = Settings()
