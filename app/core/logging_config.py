"""JARVIS logging configuration.

Sets up console + rotating file logging and a dedicated audit logger
for every executed desktop action.
"""

import logging
import logging.handlers
from pathlib import Path
from typing import Optional

_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_configured = False


def setup_logging(logs_dir: Path, level: int = logging.INFO) -> None:
    """Configure root logging with console and file handlers.

    Args:
        logs_dir: Directory where log files are written.
        level: Logging level.
    """
    global _configured
    if _configured:
        return

    logs_dir.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(level)

    formatter = logging.Formatter(_FORMAT)

    # Console handler
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    root.addHandler(console)

    # Rotating file handler (keep logs small on 7GB RAM system)
    file_handler = logging.handlers.RotatingFileHandler(
        logs_dir / "jarvis.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    # Audit handler: every executed action goes to logs/audit.log (JSON lines
    # are appended via the audit logger's extra payload rendered as plain text)
    audit = logging.getLogger("jarvis.audit")
    audit.setLevel(logging.INFO)
    audit.propagate = True
    audit_handler = logging.handlers.RotatingFileHandler(
        logs_dir / "audit.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    audit_handler.setFormatter(logging.Formatter("%(asctime)s | %(message)s"))
    audit.addHandler(audit_handler)

    _configured = True


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced logger."""
    return logging.getLogger(name)


def audit_action(action: str, details: str, success: bool = True) -> None:
    """Append an entry to the audit log.

    Args:
        action: Action name (e.g. "launch_application").
        details: Human-readable details of what was executed.
        success: Whether execution succeeded.
    """
    status = "OK" if success else "FAILED"
    logging.getLogger("jarvis.audit").info("[%s] %s | %s", status, action, details)
