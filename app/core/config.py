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
    """JARVIS settings loaded from environment."""

    # OpenAI
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    openai_stt_model: str = os.getenv("OPENAI_STT_MODEL", "whisper-1")
    openai_tts_model: str = os.getenv("OPENAI_TTS_MODEL", "gpt-4o-mini-tts")

    # Assistant name
    assistant_name: str = os.getenv("ASSISTANT_NAME", "Jarvis")

    # Wake word
    wake_word: str = os.getenv("WAKE_WORD", "Hey Jarvis")

    # Timezone
    timezone: str = os.getenv("TIMEZONE", "Asia/Kolkata")

    # Voice settings
    voice_enabled: bool = _env_bool("VOICE_ENABLED")
    voice_language: str = os.getenv("VOICE_LANGUAGE", "en-IN")
    # NOTE: historical typo "TAMLIL_ENABLED" kept as fallback for old .env files
    tamil_enabled: bool = _env_bool(
        "TAMIL_ENABLED", os.getenv("TAMLIL_ENABLED", "True")
    )

    # System monitoring
    system_monitoring_enabled: bool = _env_bool("SYSTEM_MONITORING_ENABLED")

    # Server
    host: str = os.getenv("HOST", "127.0.0.1")
    port: int = int(os.getenv("PORT", "8000"))

    # Paths
    db_path: Path = Path(os.getenv("DB_PATH", str(PROJECT_ROOT / "data" / "jarvis_memory.db")))
    logs_dir: Path = Path(os.getenv("LOGS_DIR", str(PROJECT_ROOT / "logs")))
    frontend_dir: Path = Path(os.getenv("FRONTEND_DIR", str(PROJECT_ROOT / "frontend")))

    # Google Calendar
    google_client_id: str = os.getenv("GOOGLE_CLIENT_ID", "")
    google_client_secret: str = os.getenv("GOOGLE_CLIENT_SECRET", "")
    google_redirect_uri: str = os.getenv("GOOGLE_REDIRECT_URI", "http://localhost:8080/callback")

    def __post_init__(self) -> None:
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
        return bool(self.openai_api_key and self.openai_api_key != "your_openai_api_key_here")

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
settings.__post_init__()
