# J.A.R.V.I.S

Advanced AI personal assistant for Ubuntu Linux (MATE / X11), powered by the
OpenAI **Responses API**, with voice (English/Tamil/Tanglish), safe desktop
automation, Google Calendar, SQLite memory, local wake-word detection and a
futuristic web dashboard.

> **Status: all 9 phases complete** — 161 automated tests passing.

**The story so far:** JARVIS was built in 9 phases — AI chat with safe tool
calling, voice in English/Tamil/Tanglish, Ubuntu automation, Calendar,
memory, wake word and the web dashboard. The latest chapter was a *voice
polish pass* to make dictation usable day-to-day: fixing the live
transcription network error with an automatic fallback, teaching the mic
commands like *"send it"* and *"close your website"*, slowing down AI
replies with `TTS_SPEED`, and moving the whole stack onto Google Gemini's
free tier so it runs at zero cost. The sections below describe the
project as it stands after that work.

## Features by phase

| Phase | Feature | Status |
|-------|---------|--------|
| 1 | Architecture, config, OpenAI chat + tool calling | ✅ |
| 2 | Voice input/output (EN/TA), mic capture, interrupt | ✅ |
| 3 | Safe Ubuntu automation (apps, folders, processes) | ✅ |
| 4 | Google Calendar OAuth + confirmation-gated events | ✅ |
| 5 | Browser navigate/search (allowlisted, http/https only) | ✅ |
| 6 | Memory view/edit/delete API | ✅ |
| 7 | Futuristic dashboard (arc reactor, waveform, launcher) | ✅ |
| 8 | Wake word (local openwakeword), notifications, autostart | ✅ |
| 9 | Full testing, bug fixes, documentation | ✅ |

## What changed in the voice-polish session

| Change | Files |
|--------|-------|
| `Live transcription error: network` → auto-fallback to local record-on-stop transcription (also covers Firefox) | `frontend/js/app.js` — `startFallbackRecording()`, `rec.onerror` |
| Voice **send commands** now work while live-dictating; command can trail a sentence (*"hello good evening send it"* → sends *"hello good evening"*) | `frontend/js/app.js` — `stripSendCmd()`, `SEND_CMD`, `CLOSE_CMD` |
| **"close your website"** / "close jarvis" closes the tab — recognized from voice *and* typed chat | `app/core/intent_handler.py`, `app/core/assistant.py`, `frontend/js/app.js` |
| **Slower AI voice replies** via `TTS_SPEED` (default `0.85`) for both OpenAI TTS and pyttsx3 | `app/core/config.py`, `app/voice/text_to_speech.py`, `.env` |
| **Free to run** — Gemini free-tier base URL for chat/STT; TTS falls back to offline pyttsx3 | `.env`, `app/voice/text_to_speech.py` |

## Requirements

- Ubuntu (tested: 25.10, MATE, X11) with Firefox, VS Code, Caja, mate-terminal
- Python 3.10+ (tested on **3.13.7**)
- Microphone + speakers (for voice features)
- An OpenAI-compatible API key — works with **Google Gemini free tier**
  (set `OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/`)
  or a paid OpenAI key (chat/TTS/STT; app launch & system stats work without it)
- *(Optional)* Google OAuth client for Calendar

## Installation

```bash
cd ~/JARVIS

# 1. Virtual environment (reuses system packages, non-destructive)
python3 -m venv --system-site-packages .venv

# 2. Python dependencies
.venv/bin/pip install -r requirements.txt

# 3. Configure secrets
cp .env.example .env
nano .env          # paste OPENAI_API_KEY (and Google creds if using Calendar)
chmod 600 .env
```

## Launch

```bash
cd ~/JARVIS
npm start        # production → http://127.0.0.1:8000
npm run dev      # dev mode with auto-reload on file changes
npm test         # run the test suite
npm stop         # stop a running server
```

> First `npm start` bootstraps the virtualenv and creates `.env` automatically.

Manual equivalent (no npm): `.venv/bin/python -m app.main`

> **Restart the server after any Python change** — intent commands, tools
> and settings load only at startup (`npm run dev` auto-reloads; plain
> `npm start` does not). Frontend JS changes just need a browser refresh.

**Auto-start on login** (already installed for you — remove with
`./scripts/install_autostart.sh remove`):

```bash
./scripts/install_autostart.sh          # install (done once)
./scripts/install_autostart.sh remove   # undo
```

### Optional: always-on "Hey Jarvis"

Local, offline detection via the bundled openwakeword model (no API cost):

```bash
# in .env
WAKE_WORD_ENABLED=True
WAKE_SENSITIVITY=0.5     # lower = more sensitive
```

Restart the server. The dashboard mic pill shows **WAKE ARMED**.

### Optional: Google Calendar

1. Google Cloud Console → create OAuth client ID (Desktop app) → copy
   client ID + secret into `.env` (`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`).
2. Authorize once (opens your browser):

```bash
.venv/bin/python -m app.calendar.google_auth
```

Token is stored in `data/token.json` (git-ignored, chmod 600). Calendar
commands now work — JARVIS always asks **before** creating an event and
never claims success unless the Google API confirms it.

## Try it

**Works without an API key** (instant local fast-paths):

- `Open YouTube.` · `Open VS Code.` · `open my workspace` · `open my downloads`
- `How much RAM is available?` · `Check my CPU usage.` · `What applications are running?`
- `Search for React tutorials.` · `open github`

**With an API key** — full natural language in English, Tamil & Tanglish:

- `Jarvis, நாளைக்கு காலை 10 மணிக்கு MED-133 review calendar-ல add பண்ணு.`
  → parses tomorrow 10:00 IST, asks confirmation, creates only after "yes"
- Voice: click 🎤 (or enable wake word), speak, get spoken reply;
  click 🔇 to silence replies, Esc to stop listening.

## Voice commands (dashboard mic)

While the mic is armed, speech is **live-transcribed** into the chat box
(Chrome Web Speech API). Final utterances are checked against commands:

| Say (or type) | Effect |
|---------------|--------|
| `send` · `submit` · `send it` · `send this` · `send message` · `send msg` · `go ahead` | Sends everything dictated so far (command stripped). Works mid-sentence: *"hello good evening send it"* sends *"hello good evening"* |
| `close your website` · `close this tab` · `close jarvis` · `shut the site` | Closes the JARVIS browser tab. Browsers may block `window.close()` on user-opened tabs — a message then tells you to press Ctrl+W |
| Anything else | Typed into the chat input; press Enter (or follow with a send command) |

**Live transcription fallback:** if the browser's speech service is
unreachable (`Live transcription error: network`), the dashboard
automatically switches to local recording — transcript is sent to the
backend `/voice/transcribe` when you stop the mic (same path Firefox uses).

**Voice reply speed:** set `TTS_SPEED` in `.env` (default `0.85`;
`1.0` = normal, lower = slower, range 0.25–4.0) and restart. Applies to
both the OpenAI TTS path and the offline pyttsx3 fallback.

## API

| Method | Path | Description |
|--------|------|-------------|
| GET | `/health` | Status + AI key configured? |
| POST | `/chat` | `{"message": "..."}` → reply, intent, tool calls |
| GET | `/api/system` | Live CPU/RAM/disk/battery/network/uptime |
| GET | `/api/apps` | Allowlisted apps + folders (launcher) |
| GET | `/api/conversation` | Recent SQLite history |
| GET | `/api/reminders` | Pending local reminders |
| GET | `/api/memories` | Everything JARVIS remembers |
| PUT/GET/DELETE | `/api/memories/preferences/{key}` | Edit stored preferences |
| DELETE | `/api/conversation` | Clear history |
| DELETE | `/api/reminders/{id}` | Remove a reminder |
| GET | `/voice/status` | Mic/playback/wake state |
| POST | `/voice/transcribe` | Upload audio → text (Whisper) |
| POST | `/voice/speak` | `{"text": "..."}` → spoken reply |
| POST | `/voice/stop` | Interrupt speech |
| GET | `/` | Dashboard |

## Tests

```bash
cd ~/JARVIS
.venv/bin/python -m pytest tests/ -q        # 161 tests
```

## Security model

- **No shell from the LLM** — tools dispatch through a fixed registry;
  subprocess always uses list args (`shell=False`)
- **Application + folder allowlists** — the model can only name keys
  (`firefox`, `downloads`, …), never raw paths or commands
- **URL validation** — `http://`/`https://` only; advanced browser
  automation stays off unless explicitly enabled
- **Confirmation gate** — calendar events (and any future destructive
  action) require an explicit yes; `sudo` is never run automatically
- **Audit log** — every executed action appended to `logs/audit.log`
- **Secrets** — `.env`, `data/token.json` are git-ignored (chmod 600);
  the model never sees API keys or tokens
- **Local only** — binds `127.0.0.1` by default; nothing is deployed to
  any cloud (no Vercel etc.)

## Project layout

```
JARVIS/
├── app/
│   ├── main.py                 # python -m app.main
│   ├── core/                   # config, assistant, intent, logging, notifier
│   ├── ai/                     # OpenAI Responses client + tool registry
│   ├── voice/                  # audio, STT, TTS, wake word (openwakeword)
│   ├── system/                 # launcher, monitor, browser, file manager
│   ├── calendar/               # Google OAuth + Calendar manager
│   ├── memory/                 # SQLite database + memory manager
│   └── api/                    # FastAPI app + schemas
├── frontend/                   # dashboard (vanilla HTML/CSS/JS)
├── scripts/install_autostart.sh
├── tests/                      # 161 pytest tests
├── data/                       # SQLite db, OAuth token, TTS audio (git-ignored)
├── logs/                       # jarvis.log, audit.log (git-ignored)
├── .env.example
├── requirements.txt
└── README.md
```

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| "OPENAI_API_KEY is not configured" | Add key to `.env`, restart |
| No mic in browser | Allow mic permission; use `http://localhost:8000` (secure context) |
| "Live transcription error: network" | Chrome can't reach Google's speech service — the dashboard auto-falls back to record-on-stop transcription; check internet |
| Voice replies too fast | Set `TTS_SPEED=0.75`–`0.9` in `.env`, restart |
| "close your website" ignored by AI | Restart the server — Python intent changes load only at startup |
| Wake word not arming | `WAKE_WORD_ENABLED=True` in `.env`; check `/voice/status` → `model_ready` |
| Calendar says "not connected" | Run `.venv/bin/python -m app.calendar.google_auth` |
| No sound on replies | Check speakers; `ffplay` must be installed (it is) |
| Port busy | `PORT=8001` in `.env` |
