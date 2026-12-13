# Technologies Used — JARVIS

## Backend (Python)

### Framework & Server
- **FastAPI** — modern web framework & API layer
- **Uvicorn** — ASGI server

### AI & LLM
- **OpenAI / Google Gemini** — Responses API (chat, tool calling, TTS, STT)
- The project works with either a paid OpenAI key or the Google Gemini free tier
  (configured via `OPENAI_BASE_URL` in `.env`)

### System & Monitoring
- **Python-dotenv** — environment variable loading
- **Pydantic** — data validation & settings management
- **Psutil** — system monitoring (CPU, RAM, disk, battery, network, uptime)

### AI / OpenAI (Responses API requires >=1.68)
- **OpenAI>=1.68.0** — chat completions, tool calling, TTS, STT

### Browser Automation (Phase 10)
- **Selenium>=4.20.0** — Firefox control via geckodriver
- **Geckodriver** — (SNAP: `/snap/bin/geckodriver`, or system-installed)
  *Fallback: plain `firefox <url>` when selenium/geckodriver are unavailable*

**Selenium features used:**

| Feature | Where |
|---------|-------|
| Persistent visible Firefox window (one reused session, `data/browser_profile`) | `app/system/browser_session.py` — `BrowserSession`, `BrowserManager` |
| Element location (`find_element(s)`) with `By.XPATH` / `By.CSS_SELECTOR` selectors from the 14-site registry | `_parse_selector`, `_collect_results` |
| Voice-driven commands: open/search/click/scroll/tabs/screenshot, EN + Tamil + Tanglish parsing | `app/ai/browser_command.py` |
| Gemini structured NLU fallback for paraphrased commands | `app/ai/browser_nlu.py` |
| Dead-session detection + auto-relaunch/replay on `WebDriverException` | `browser_session.py` recovery path |
| **Self-healing locators** — on `NoSuchElementException` / `TimeoutException`: capture page DOM + stack trace → ask Gemini for a corrected XPath/CSS selector → validate (closed `xpath`/`css selector` set) → update script state → retry once → re-raise original on second failure | `app/system/locator_repair.py` — `execute_with_locator_repair` |
| Confirmation gate for sensitive actions (send/submit/download/purchase), audit log, no credential entry | `browser_session.py`, `app/core/intent_handler.py` |

### Voice (Phase 2)
- **SpeechRecognition>=3.10.0** — microphone input
- **Pyttsx3>=2.71.0** — offline text‑to‑speech (male voice)
- **Pydub>=0.25.1** — audio segmentation/format conversion
- **Edge-tts>=7.0.0** — free neural TTS voices (female, no API key needed)
  *Engine order: OpenAI TTS → edge‑tts → pyttsx3*

### Wake Word (Phase 8)
- **Openwakeword>=0.6.0** — local, offline wake‑word detection (bundled model)

### Google Calendar (Phase 4)
- **Google-auth>=2.27.0** — OAuth 2.0 client
- **Google-auth-oauthlib>=1.1.0** — OAuth flow
- **Google-auth-httplib2>=2.0.0** — HTTP transport for OAuth
- **Google-api-python-client>=2.55.0** — Calendar API client

### Data & Persistence
- **SQLite** — embedded database (stdlib; path `data/jarvis.db`)
  *Managed via SQLAlchemy‑like API in `app/memory/`

### Testing
- **Pytest>=8.0.0** — test runner
- **Pytest-asyncio>=0.24.0** — async test support
- **Httpx>=0.27.0** — HTTP client for API tests

## Frontend (Web Dashboard)

### Client‑side
- **Vanilla HTML5** — structural markup
- **CSS3** — styling (`frontend/css/style.css`)
- **Vanilla JavaScript** — app logic (`frontend/js/app.js`)
  *No JS framework (React/Vue/Angular) — vanilla DOM manipulation*
- **Canvas API** — core visualisations (core waveform, stats bars)
- **Chrome Web Speech API** — live transcription in the browser
- **WebSocket / HTTP fetch** — communication with the FastAPI backend

### UI References
- Ubuntu MATE / X11 design language
- Responsive layout for desktop companion window

## Runtime Environment

- **Ubuntu Linux** (tested: 25.10, MATE / X11)
- **Python 3.10+** (tested on **3.13.7**)
- **Firefox** (required for browser automation phase)
- **Port 8000** (default) — FastAPI server URL `http://127.0.0.1:8000`