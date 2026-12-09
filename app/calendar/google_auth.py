"""JARVIS Google Calendar OAuth 2.0 setup.

Interactive one-time authorization flow:

    .venv/bin/python -m app.calendar.google_auth

Requires GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET in .env (from Google
Cloud Console → Credentials → OAuth client ID → Desktop app).

The access/refresh token is stored locally in data/token.json
(git-ignored). Secrets are never sent to the model or logged.
"""

import json
import logging
from pathlib import Path
from typing import Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

logger = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.readonly",
]


def token_path(settings=None) -> Path:
    """Path of the local OAuth token file (inside data/)."""
    if settings is not None and getattr(settings, "db_path", None):
        return Path(settings.db_path).parent / "token.json"
    from app.core.config import settings as default_settings

    return Path(default_settings.db_path).parent / "token.json"


def _client_config(settings) -> dict:
    return {
        "installed": {
            "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [settings.google_redirect_uri],
        }
    }


def get_credentials(settings=None) -> Optional[Credentials]:
    """Load stored credentials, refreshing them if expired.

    Returns:
        Valid Credentials, or None when not yet authorized.
    """
    if settings is None:
        from app.core.config import settings as default_settings

        settings = default_settings
    if not settings.google_client_id or not settings.google_client_secret:
        return None

    path = token_path(settings)
    if not path.exists():
        return None

    try:
        creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    except Exception as exc:
        logger.warning("Could not read token file: %s", exc)
        return None

    if creds.valid:
        return creds

    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            path.write_text(creds.to_json(), encoding="utf-8")
            return creds
        except Exception as exc:
            logger.warning("Token refresh failed: %s", exc)
            return None
    return None


def run_flow(settings=None) -> Credentials:
    """Run the interactive OAuth flow (opens the browser, local callback).

    Returns:
        Authorized Credentials, saved to data/token.json.
    """
    if settings is None:
        from app.core.config import settings as default_settings

        settings = default_settings
    if not settings.google_client_id or not settings.google_client_secret:
        raise RuntimeError(
            "GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET are not set in .env"
        )

    flow = InstalledAppFlow.from_client_config(_client_config(settings), SCOPES)
    port = 8080
    creds = flow.run_local_server(port=port, open_browser=True)

    path = token_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(creds.to_json(), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    logger.info("Google Calendar token saved to %s", path)
    return creds


if __name__ == "__main__":
    from app.core.logging_config import setup_logging
    from app.core.config import settings as cfg

    setup_logging(cfg.logs_dir)
    run_flow(cfg)
    print("Google Calendar authorized. Token stored in data/token.json")
