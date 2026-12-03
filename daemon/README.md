# DayForge daemon

A Python process that runs on your computer, watches which window and browser tab you
are using, decides whether that is focused work, and nudges or blocks when it is not.
It started as IFDMS, the first project in this repository; its history is kept here.

```
 ┌───────────── one process ─────────────────────────────────────────────┐
 │                                                                        │
 │  main loop, every 2 s (main thread)                                    │
 │    OSMonitor → IntentClassifier → FocusScorer → InterventionEngine     │
 │             → AdaptiveLearner · ProcrastinationDetector · achievements │
 │        │ reads BrowserState            │ broadcast_sync()              │
 │  ┌─────▼──────────────────────────┐    │                               │
 │  │ asyncio thread: WebSocket      │◄───┘  call_soon_threadsafe         │
 │  │ 127.0.0.1:8765, token-checked  │◄──── extension, HUD                │
 │  └────────────────────────────────┘                                    │
 │  Flask thread: dashboard + API on 127.0.0.1:5000, token-checked        │
 │  SQLite (WAL, one connection per thread)                               │
 └────────────────────────────────────────────────────────────────────────┘
```

| Part | What it does |
|---|---|
| `core/monitor.py` | Active window title and process, and seconds since the last input (no keyboard or mouse hook) |
| `core/classifier.py` | Labels activity `DEEP_FOCUS` / `STUDY` / `NEUTRAL` / `DRIFT` / `DISTRACTION` with keyword and phrase rules over window and tab titles, plus per-domain history |
| `core/scoring.py`, `intervention.py` | A 0–1000 focus score and escalating nudges |
| `core/procrastination.py` | Loops: returning to the same distraction again and again |
| `core/os_gatekeeper.py`, `net_blocker.py` | Closing blocked apps; blocking sites in every browser through the hosts file (needs admin) |
| `core/ai_assistant.py` | Page summaries and advice: local Ollama model, or extractive; a remote model only with `DAYFORGE_REMOTE_AI=1` |
| `network/ws_server.py`, `auth.py`, `protocol.py` | The WebSocket, who may connect, and the message contract |
| `dashboard/` | Flask dashboard and REST API |
| `data/db_manager.py` | SQLite storage, retention and deletion |

The monitor and gatekeeper use Windows APIs (`ctypes`, `pycaw`); the WebSocket,
dashboard, classifier and storage are cross-platform and are what the tests cover.

## Run

```bash
cd daemon
python -m venv .venv && .venv/bin/pip install -r requirements.txt   # Windows: .venv\Scripts\pip
python main.py            # or ../scripts/start-daemon.sh, or ..\scripts\start-daemon.bat
```

It prints the dashboard address (`http://127.0.0.1:5000`) and a pairing code. Load the
extension from `../extension/` (`chrome://extensions` → Developer mode → Load unpacked),
open its popup and type the code. The dashboard always shows the current code.

**Stop** with Ctrl+C, by closing the daemon's window, or with **Stop DayForge** on the
dashboard. Each one unblocks sites (hosts file and extension rules), resumes apps that
Exam mode paused, restores minimised windows and closes the HUD. If the daemon crashes
instead, the extension lifts its rules after a minute and the next start resumes any
paused apps.

The floating HUD is optional: `python ui_app.py` or `..\scripts\start-hud.bat`.

**What happens when you drift.** Each step is a Windows notification and a line in
the console (`>> NOTIFY ...`, `step n/4`), so it works without the HUD or the extension:

| Step | Balanced | |
|---|---|---|
| 1 | 18 s | "Distraction: YouTube. Switch back." |
| 2 | 42 s | Reminder, with the seconds left before the tab is closed |
| 3 | 72 s | Last warning, with a countdown |
| 4 | 120 s | The distracting **tab is closed** (Ctrl+W on that window only; another app is minimised). Repeats every 30 s while it stays in front |

The 120 s is per mode: Light 5 min, Balanced 2 min, Pomodoro 90 s, Deep 60 s, Exam 30 s;
steps 1-3 come at 15%, 35% and 60% of it. Six seconds back at work resets the ladder.
Only a window whose title names a distraction is touched, never your editor, terminal
or DayForge itself.

| Variable | Default | |
|---|---|---|
| `DAYFORGE_HOME` | `~/.dayforge` | where the token lives |
| `DAYFORGE_EXTENSION_IDS` | any extension | comma-separated extension IDs allowed to connect |
| `DAYFORGE_RETENTION_DAYS` | `30` | history older than this is deleted; `0` keeps it |
| `DAYFORGE_REMOTE_AI` | off | `1` allows a remote model (also needs `ANTHROPIC_API_KEY`) |

## Test

```bash
pip install websockets==12.0 flask==3.0.3 pytest
python -m pytest tests
```

The tests start a real WebSocket server and check that web pages are refused at the
handshake, that commands sent without the token are not executed, that pairing codes
work once and rotate, that the dashboard API refuses missing tokens, cross-site posts
and rebinding hosts, and that retention and "delete all" really remove the data.

Protocol: [`docs/protocol.md`](../docs/protocol.md). Privacy: [`docs/privacy.md`](../docs/privacy.md).
