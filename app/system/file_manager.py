"""JARVIS Safe File Manager.

Opens user folders on the Ubuntu MATE desktop through an allowlist.
The LLM can only name a folder key (e.g. "downloads") — never a raw
filesystem path — so arbitrary directory traversal is impossible.
"""

import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# Allowlisted folder keys → path templates (~ expanded at runtime)
FOLDER_ALLOWLIST = {
    "home": "~",
    "downloads": "~/Downloads",
    "documents": "~/Documents",
    "desktop": "~/Desktop",
    "pictures": "~/Pictures",
    "music": "~/Music",
    "videos": "~/Videos",
    "workspace": os.getenv("WORKSPACE_DIR", "~/workspace"),
    "jarvis": str(Path(__file__).resolve().parent.parent.parent),
}

# MATE uses caja, Linux Mint (Cinnamon) nemo, GNOME nautilus, XFCE thunar.
_FILEMANAGER_CANDIDATES = ("caja", "nemo", "nautilus", "thunar")
_FILEMANAGER = next(
    (c for c in _FILEMANAGER_CANDIDATES if shutil.which(c)), "caja")


def resolve_folder(key: str) -> Optional[Path]:
    """Resolve an allowlisted folder key to an existing Path.

    Args:
        key: Folder key from FOLDER_ALLOWLIST.

    Returns:
        Expanded Path if allowed and exists, else None.
    """
    template = FOLDER_ALLOWLIST.get(str(key).strip().lower())
    if template is None:
        logger.warning("Folder key '%s' not in allowlist", key)
        return None
    path = Path(os.path.expanduser(template)).resolve()
    if not path.is_dir():
        logger.warning("Folder '%s' (%s) does not exist", key, path)
        return None
    return path


def open_folder(key: str) -> Dict[str, Any]:
    """Open an allowlisted folder in the file manager.

    Args:
        key: Folder key (downloads, workspace, ...).

    Returns:
        Result dict with success/error.
    """
    path = resolve_folder(key)
    if path is None:
        return {
            "success": False,
            "error": (
                f"'{key}' is not an allowlisted folder or it does not exist. "
                f"Allowed: {', '.join(sorted(FOLDER_ALLOWLIST))}."
            ),
        }
    if not shutil.which(_FILEMANAGER.split("/")[-1] if "/" in _FILEMANAGER else _FILEMANAGER):
        return {"success": False, "error": "No file manager (caja/nemo/nautilus/thunar) found."}
    try:
        subprocess.Popen([_FILEMANAGER, str(path)])  # list args, no shell
    except Exception as exc:
        logger.error("Failed to open folder %s: %s", path, exc)
        return {"success": False, "error": str(exc)}
    return {"success": True, "folder": key, "path": str(path)}


def list_folder(key: str, limit: int = 20) -> Dict[str, Any]:
    """List entries of an allowlisted folder (names only, no file contents).

    Args:
        key: Folder key.
        limit: Maximum entries to return.

    Returns:
        Result dict with entries list.
    """
    path = resolve_folder(key)
    if path is None:
        return {"success": False, "error": f"Folder '{key}' not available."}
    try:
        entries = sorted(
            (e.name + ("/" if e.is_dir() else ""))
            for e in path.iterdir()
            if not e.name.startswith(".")
        )[:limit]
        return {"success": True, "folder": key, "path": str(path), "entries": entries}
    except PermissionError:
        return {"success": False, "error": "Permission denied."}
    except Exception as exc:
        return {"success": False, "error": str(exc)}
