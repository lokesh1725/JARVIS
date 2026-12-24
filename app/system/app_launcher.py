"""JARVIS Safe Application Launcher.

Launches approved applications on Ubuntu Linux using a safe allowlist.
Never allows unrestricted shell execution from LLM output.
"""

import subprocess
import logging
import os
import shutil
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)


def _first_available(candidates: list) -> str:
    """Return the first command present on PATH (MATE uses mate-terminal)."""
    for cmd in candidates:
        if shutil.which(cmd):
            return cmd
    return candidates[0]


# Safe allowlist of applications that JARVIS can launch
APP_ALLOWLIST = {
    "firefox": {
        "command": "firefox",
        "description": "Web browser",
        "safe": True,
    },
    "vscode": {
        "command": "code",
        "description": "VS Code editor",
        "safe": True,
    },
    "terminal": {
        "command": _first_available(["mate-terminal", "gnome-terminal", "xfce4-terminal", "xterm"]),
        "description": "Terminal emulator",
        "safe": True,
    },
    "youtube": {
        "command": "firefox",
        "args": ["https://youtube.com"],
        "description": "YouTube",
        "safe": True,
    },
    "google": {
        "command": "firefox",
        "args": ["https://google.com"],
        "description": "Google search",
        "safe": True,
    },
    "filemanager": {
        "command": _first_available(["caja", "nemo", "nautilus", "thunar"]),
        "description": "File manager",
        "safe": True,
    },
    "editor": {
        "command": _first_available(["gedit", "pluma", "xed", "mousepad", "gnome-text-editor"]),
        "description": "Text editor",
        "safe": True,
    },
}


class AppLauncher:
    """Safe application launcher with allowlist validation."""
    
    def __init__(self):
        self.launch_history = []
    
    def validate_app(self, app_key: str) -> Optional[Dict[str, Any]]:
        """Validate an application against the allowlist.
        
        Args:
            app_key: The application identifier from the allowlist
            
        Returns:
            Validated app config dict or None if not allowed
        """
        app = APP_ALLOWLIST.get(app_key)
        if not app:
            logger.warning(f"Application '{app_key}' not in allowlist, refusing to launch")
            return None
        
        # Additional safety: verify the command exists
        try:
            import shutil
            if not shutil.which(app["command"]):
                logger.warning(f"Command '{app['command']}' not found on system")
                return None
        except Exception:
            pass  # Continue even if which check fails
        
        return app
    
    def launch(self, app_key: str, confirm: bool = True) -> Dict[str, Any]:
        """Launch a validated application.

        Args:
            app_key: The application identifier from the allowlist
            confirm: Whether to log the action (confirmation UI handled by caller)

        Returns:
            Result dictionary with success/failure status
        """
        if app_key not in APP_ALLOWLIST:
            logger.warning(f"Application '{app_key}' not in allowlist, refusing to launch")
            return {
                "success": False,
                "error": f"Application '{app_key}' is not in the allowlist and cannot be launched.",
            }

        app_config = self.validate_app(app_key)
        if not app_config:
            return {
                "success": False,
                "error": (
                    f"'{app_key}' is allowlisted but its command "
                    f"'{APP_ALLOWLIST[app_key]['command']}' is not installed on this system."
                ),
            }
        
        try:
            # Build the command
            cmd = [app_config["command"]]
            args = app_config.get("args", [])
            cmd.extend(args)
            
            logger.info(f"Launching application: {app_config['description']} ({' '.join(cmd)})")
            
            # Launch the application
            process = subprocess.Popen(cmd)
            
            # Record in history
            self.launch_history.append({
                "app": app_key,
                "command": ' '.join(cmd),
                "timestamp": __import__('datetime').datetime.now().isoformat(),
                "success": True,
            })
            
            return {
                "success": True,
                "app": app_key,
                "description": app_config["description"],
                "command": ' '.join(cmd),
                "process_id": process.pid,
            }
            
        except Exception as e:
            logger.error(f"Failed to launch {app_key}: {e}")
            
            # Record failure in history
            self.launch_history.append({
                "app": app_key,
                "command": str(e),
                "timestamp": __import__('datetime').datetime.now().isoformat(),
                "success": False,
            })
            
            return {
                "success": False,
                "error": str(e),
                "app": app_key,
            }
    
    def launch_without_confirm(self, app_key: str) -> Dict[str, Any]:
        """Launch application without requiring explicit confirmation (for trusted contexts)."""
        return self.launch(app_key, confirm=False)
    
    def get_allowed_apps(self) -> Dict[str, Dict[str, Any]]:
        """Return the list of allowed applications."""
        return APP_ALLOWLIST