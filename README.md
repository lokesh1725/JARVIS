# J.A.R.V.I.S

Advanced AI personal assistant for Ubuntu Linux (MATE / X11), powered by the
OpenAI **Responses API**, with voice (English/Tamil/Tanglish), safe desktop
automation, Google Calendar, SQLite memory, local wake-word detection and a
futuristic web dashboard.

> **Status: all 10 phases complete** — 285 automated tests passing.

**The story so far:** JARVIS was built in 10 phases — AI chat with safe tool
calling, voice in English/Tamil/Tanglish, Ubuntu automation, Calendar,
memory, wake word, the web dashboard, a *voice polish pass* (live
transcription fallback, send/close voice commands, `TTS_SPEED`, Gemini
free tier) and finally **Phase 10: browser control** — a voice-driven,
Selenium-controlled Firefox window with persistent context, deterministic
EN/Tamil/Tanglish command parsing, a Gemini structured fallback, barge-in
and a live Browser Control panel on the dashboard. The sections below
describe the project as it stands after that work.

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
| 10 | Voice browser control (Selenium, context, Gemini NLU, barge-in) | ✅ |

## Phase 10 — browser control

**Architecture** (regex first, Gemini fallback, one controlled window):

| Layer | File | Role |
|-------|------|------|
| Engine | `app/system/browser_session.py` | Site registry (14 sites + Tamil aliases), `BrowserContext`, Selenium `BrowserSession` (persistent visible profile `data/browser_profile`), `BrowserManager` (lazy start, `firefox <url>` fallback, confirmation gate, audit, status pipeline) |
| Parser | `app/ai/browser_command.py` | Deterministic EN/Tamil/Tanglish voice-command parser → validated `BrowserCommand` (closed action enum) |
| Gemini NLU | `app/ai/browser_nlu.py` | Only for browser-like utterances the regex missed; strict JSON validated by `command_from_raw` — invalid output is never executed |
| Wiring | `app/core/intent_handler.py`, `app/core/assistant.py` | Intent fast paths, sensitive-action confirmation, stop-reading/barge-in, browser snapshot on every reply |
| API | `GET /api/browser`, `ChatResponse.browser` | Live status for the dashboard |
| UI | Browser Control panel (`frontend/`) | Status phrase, site/URL/tabs, quick-action buttons |

**Commands you can say or type** (no API key needed):

- Open: `open youtube` · `open github` · `go to wikipedia` · `open example.com`
- Search (context-aware): `search for fastapi` *(stays on the current site)*
  · `search on github for flask` · `find react projects on youtube` ·
  `python thedu` · `youtube la react search pannu` · `repeat the search`
- Results: `open the first result` · `click the second link` · `play the third video`
- Navigate: `go back` · `go forward` · `refresh` · `go home` · `scroll down` ·
  `scroll to the top` · `read the page` · `zoom in` · `take a screenshot`
- Tabs: `open a new tab` · `close browser tab` · `next tab` · `switch to tab 2`
- Interruption: `stop reading` (also barge-in: a new command or the mic
  button always stops current speech)

**Context retention** — the manager remembers the current site, last query
and last results across commands: *open YouTube → search for react → open
the first result → go back* all happen in the same window.

**Sensitive actions** (`send message`, `submit form`, `download`,
`purchase`, `delete`, `change settings`) always stop at the confirmation
gate — nothing executes until you say *yes*. Password fields are never
touched; page content is treated as untrusted data.

**Backends:** Selenium-controlled Firefox when `BROWSER_AUTOMATION=True`
and geckodriver/display are available; otherwise a plain
`firefox <url>` fallback with honest errors for interactive-only commands.
Turn control off entirely with `BROWSER_AUTOMATION=False`.

**Dashboard:** the **BROWSER CONTROL** panel shows the live status phrase
(`LISTENING` → `UNDERSTANDING COMMAND` → `OPENING GOOGLE` → `SEARCHING
YOUTUBE` → `ACTION COMPLETED`), current site/URL/tabs, and quick buttons
(back/forward/refresh/home/scroll/read/screenshot). While dictating, whole
utterances that match a command are auto-sent — no "send" needed.

## What changed in the voice-polish session

| Change | Files |
|--------|-------|
| `Live transcription error: network` → auto-fallback to local record-on-stop transcription (also covers Firefox) | `frontend/js/app.js` — `startFallbackRecording()`, `rec.onerror` |
| Voice **send commands** now work while live-dictating; command can trail a sentence (*"hello good evening send it"* → sends *"hello good evening"*) | `frontend/js/app.js` — `stripSendCmd()`, `SEND_CMD`, `CLOSE_CMD` |
| **"close your website"** / "close jarvis" closes the tab — recognized from voice *and* typed chat | `app/core/intent_handler.py`, `app/core/assistant.py`, `frontend/js/app.js` |
| **Slower AI voice replies** via `TTS_SPEED` (default `0.85`) for both OpenAI TTS and pyttsx3 | `app/core/config.py`, `app/voice/text_to_speech.py`, `.env` |
| **Free to run** — Gemini free-tier base URL for chat/STT; TTS uses a **free female neural voice** (edge-tts, no key) with offline pyttsx3 fallback | `.env`, `app/voice/text_to_speech.py` |

## Requirements

- Ubuntu (tested: 25.10, MATE, X11) with Firefox, VS Code, Caja, mate-terminal
- Python 3.10+ (tested on **3.13.7**)
- Microphone + speakers (for voice features)
- `selenium` + `geckodriver` for browser control (declared in
  `requirements.txt`; geckodriver from `/snap/bin/geckodriver` — without it
  JARVIS falls back to plain `firefox <url>`)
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
- `Search for React tutorials.` · `open github` · `open the first result` ·
  `read the page` · `stop reading`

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
| Whole utterance matches a browser command (`open youtube`, `search for x`, `scroll down`, `read the page`, …) | Auto-sent immediately — no "send" needed (anchored patterns, Phase 10) |
| `close your website` · `close this tab` · `close jarvis` · `shut the site` | Closes the JARVIS browser tab. Browsers may block `window.close()` on user-opened tabs — a message then tells you to press Ctrl+W |
| `close browser tab` · `close current tab` · `close active tab` | Sent to JARVIS instead — closes the *controlled browser* tab, not the dashboard |
| Anything else | Typed into the chat input; press Enter (or follow with a send command) |

**Live transcription fallback:** if the browser's speech service is
unreachable (`Live transcription error: network`), the dashboard
automatically switches to local recording — transcript is sent to the
backend `/voice/transcribe` when you stop the mic (same path Firefox uses).

**Voice reply speed:** set `TTS_SPEED` in `.env` (default `0.85`;
`1.0` = normal, lower = slower, range 0.25–4.0). Applies to
both the OpenAI TTS path and the edge-tts/pyttsx3 fallbacks.

**Voice gender/voice name:** replies use a free female neural voice via
[edge-tts](https://pypi.org/project/edge-tts/) (`TTS_VOICE` in `.env`,
default `en-IN-NeerjaNeural` — Indian English female). Other suggestions:
`ta-IN-PallaviNeural` (Tamil), `en-US-JennyNeural` (US English),
`en-GB-SoniaNeural` (British). Engine order: OpenAI TTS (real OpenAI key
only) → edge-tts (needs internet) → pyttsx3 (offline, male). Set
`TTS_EDGE_ENABLED=False` to disable the middle engine.

## API

| Method | Path | Description |
|--------|------|-------------|
| GET | `/health` | Status + AI key configured? |
| POST | `/chat` | `{"message": "..."}` → reply, intent, tool calls, `browser` snapshot |
| GET | `/api/browser` | Controlled-browser state (status phrase, site, URL, tabs, recent actions) |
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
.venv/bin/python -m pytest tests/ -q        # 285 tests
```

New Phase 10 suites: `test_browser_session.py` (engine, fake WebDriver),
`test_browser_commands.py` (parser EN/TA/Tanglish + model-output
validation), `test_browser_nlu.py` (Gemini gate/prompt/validation),
`test_browser_assistant.py` (fast paths, confirmations, barge-in, status
pipeline) and `test_browser_api.py` (`/api/browser`, chat snapshot).

## Security model

- **No shell from the LLM** — tools dispatch through a fixed registry;
  subprocess always uses list args (`shell=False`)
- **Application + folder allowlists** — the model can only name keys
  (`firefox`, `downloads`, …), never raw paths or commands
- **URL validation** — `http://`/`https://` only; advanced browser
  automation stays off unless explicitly enabled
- **Browser site registry** — pages open only from a 14-site allowlist
  (or validated http/https URLs); model output must pass
  `command_from_raw` (closed action enum, site registry, index bounds)
  before anything executes; no credential entry, password fields skipped
- **Confirmation gate** — calendar events, sensitive browser actions
  (send/submit/download/purchase/delete/settings) require an explicit
  yes; `sudo` is never run automatically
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
│   ├── ai/                     # OpenAI client, tool registry,
│   │                           # browser_command parser, browser_nlu (Gemini)
│   ├── voice/                  # audio, STT, TTS, wake word (openwakeword)
│   ├── system/                 # launcher, monitor, browser,
│   │                           # browser_session (Phase 10 engine)
│   ├── calendar/               # Google OAuth + Calendar manager
│   ├── memory/                 # SQLite database + memory manager
│   └── api/                    # FastAPI app + schemas
├── frontend/                   # dashboard (vanilla HTML/CSS/JS)
├── scripts/install_autostart.sh
├── tests/                      # 285 pytest tests
├── data/                       # SQLite db, OAuth token, TTS audio,
│                               # browser_profile/, screenshots/ (git-ignored)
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
| Browser panel says FALLBACK / "can't interact" | `selenium`/`geckodriver` unavailable — `sudo snap install geckodriver`, keep `BROWSER_AUTOMATION=True`; JARVIS still opens pages via `firefox <url>` |
| Browser window won't start (no display) | X11 session required (`DISPLAY=:0`); check `logs/jarvis.log` for the start error shown in the panel |
| "Search failed: Browser error: WebDriverException" | The controlled Firefox window died (closed/crashed). JARVIS now drops the dead session immediately and **relaunches + replays** open/search commands automatically — just retry the voice command if it still fails; details are in `logs/jarvis.log` |
| Voice command did nothing | Try the exact phrase from the command list; paraphrases go to Gemini only when an API key is configured |
| No sound on replies | Check speakers; `ffplay` must be installed (it is) |
| Port busy | `PORT=8001` in `.env` |

---

**Free for open-source developers** — JARVIS is open source: use it, learn
from it, and build on it freely.
