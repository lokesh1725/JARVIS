#!/usr/bin/env bash
# JARVIS launcher — used by `npm start` / `npm run dev` / `npm test`.
set -e
cd "$(dirname "$0")/.."

# --- bootstrap on first run -------------------------------------------------
if [ ! -x .venv/bin/python ]; then
  echo "[jarvis] First run: creating virtualenv + installing dependencies..."
  python3 -m venv --system-site-packages .venv
  .venv/bin/pip install -q -r requirements.txt
  echo "[jarvis] Done."
fi

if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  echo "[jarvis] Created .env — set OPENAI_API_KEY (and OPENAI_BASE_URL for"
  echo "[jarvis] Gemini/Groq), then run 'npm start' again."
  exit 1
fi

# --- modes ------------------------------------------------------------------
case "${1:-}" in
  --test)
    exec .venv/bin/python -m pytest tests/ -q
    ;;
  --dev)
    HOST=$(grep -E '^HOST=' .env | tail -1 | cut -d= -f2- | tr -d ' ')
    PORT=$(grep -E '^PORT=' .env | tail -1 | cut -d= -f2- | tr -d ' ')
    exec .venv/bin/python -m uvicorn app.api.main:create_app --factory \
      --host "${HOST:-127.0.0.1}" --port "${PORT:-8000}" --reload
    ;;
  *)
    exec .venv/bin/python -m app.main
    ;;
esac
