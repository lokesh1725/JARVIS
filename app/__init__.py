"""JARVIS Main Package Initialization."""
from app.core.config import settings

__version__ = "0.1.0"

# Export settings for easy access
if not settings.is_configured():
    import warnings
    warnings.warn(
        "OpenAI API key not configured. Set OPENAI_API_KEY in .env file.",
        Warning
    )