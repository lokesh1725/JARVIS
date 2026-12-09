#!/usr/bin/env bash
# JARVIS autostart installer / uninstaller
# Usage:
#   ./scripts/install_autostart.sh          # install
#   ./scripts/install_autostart.sh remove   # uninstall
set -euo pipefail

DESKTOP_DIR="$HOME/.config/autostart"
DESKTOP_FILE="$DESKTOP_DIR/jarvis.desktop"
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"

if [[ "${1:-}" == "remove" ]]; then
  rm -f "$DESKTOP_FILE"
  echo "Removed $DESKTOP_FILE"
  exit 0
fi

if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "ERROR: $PYTHON_BIN not found. Create the venv first:" >&2
  echo "  python3 -m venv --system-site-packages $PROJECT_DIR/.venv" >&2
  exit 1
fi

mkdir -p "$DESKTOP_DIR"
cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=JARVIS Assistant
Comment=JARVIS AI desktop assistant (local server)
Exec=$PYTHON_BIN -m app.main
Path=$PROJECT_DIR
Terminal=false
X-GNOME-Autostart-enabled=true
NoDisplay=true
EOF

chmod 644 "$DESKTOP_FILE"
echo "Installed autostart entry: $DESKTOP_FILE"
echo "JARVIS will start automatically when you log in to MATE."
echo "Remove with: $0 remove"
