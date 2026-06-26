# IFDMS — Intelligent Focus & Distraction Management System

![Python](https://img.shields.io/badge/python-3.10+-blue.svg)
![Architecture](https://img.shields.io/badge/architecture-concurrent%20asyncio%20%2B%20threading-orange.svg)
![License](https://img.shields.io/badge/license-MIT-green.svg)

A full-stack concurrent productivity monitoring system. The backend daemon runs a real-time classification and intervention pipeline coordinating 10+ modules, while an asyncio WebSocket server manages multiple simultaneous clients (Chrome extension + desktop HUD) on a dedicated background thread.

---

## Concurrent Architecture

```
┌──────────────────────── Main Process ──────────────────────────┐
│                                                                 │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │           Sync Main Loop  (polls every 2 s)              │  │
│  │                                                           │  │
│  │  OSMonitor → IntentClassifier → FocusScorer              │  │
│  │           → InterventionEngine → AdaptiveLearner         │  │
│  │           → AchievementEngine → ProcrastinationDetector  │  │
│  │                                                           │  │
│  │  Reads/writes shared BrowserState (thread-safe)          │  │
│  └──────────────────────┬───────────────────────────────────┘  │
│                         │  shared state                         │
│  ┌──────────────────────▼───────────────────────────────────┐  │
│  │        Background Thread — asyncio Event Loop            │  │
│  │                                                           │  │
│  │   WebSocket Server (websockets library, port 8765)       │  │
│  │        │                                                  │  │
│  │   ┌────┴────────────────────┐                            │  │
│  │   │  Client 1              │  Client 2                   │  │
│  │   │  Chrome Extension      │  Desktop HUD                │  │
│  │   └────────────────────────┘                            │  │
│  │                                                           │  │
│  │  Concurrent message dispatch: browser_update,            │  │
│  │  tab_left, page_content, exam_mode_toggle, ...           │  │
│  └──────────────────────────────────────────────────────────┘  │
│                                                                 │
│  Flask Dashboard (separate thread, port 5000)                  │
└─────────────────────────────────────────────────────────────────┘
```

### Key concurrency decisions

| Problem | Solution |
|---------|----------|
| Blocking I/O (WebSocket) vs. blocking ML loop | asyncio event loop on dedicated thread; sync main loop is never blocked by I/O |
| Shared mutable state across threads | `BrowserState` dataclass with atomic field updates; main loop reads after asyncio callback fires |
| Multiple simultaneous WebSocket clients | `self.clients: set` + `asyncio.gather(*broadcasts)` for fan-out |
| Scheduled domain blocking without drift | `broadcast_sync()` bridges sync→async via `loop.call_soon_threadsafe` |
| Extension reconnects losing blocklist | `_pending_blocklist` re-sent on every new connection handshake |

---

## Features

- **Real-time browser monitoring** — tab URL, title, switch rate via Chrome extension
- **AI intent classification** — classifies browsing as FOCUS / NEUTRAL / DISTRACTED
- **Adaptive scoring** — focus scores adjust based on historical user patterns
- **Intervention engine** — nudges, overlays, grayscale trigger, tab reclaim
- **Exam mode** — hard lock that blocks all non-whitelisted sites via OS hosts file
- **Achievement system** — streak milestones and gamified focus rewards
- **Burnout detection** — monitors session duration and enforces break prompts
- **Scheduled blocking** — cron-style per-day / per-time domain schedules
- **Flask dashboard** — live stats, blocklist management, session history

---

## Stack

| Layer | Tech |
|-------|------|
| Backend daemon | Python 3.10, asyncio, websockets |
| ML pipeline | scikit-learn (IntentClassifier), custom scoring |
| Database | SQLite (aiosqlite-compatible via DBManager) |
| Web dashboard | Flask + Jinja2 |
| Browser extension | JavaScript (Manifest V3) |
| IPC | WebSocket (JSON message protocol) |
| OS-level blocking | Hosts file manipulation (admin), subprocess gating |

---

## Installation

```bash
git clone https://github.com/pranayr710/ifdms.git
cd ifdms/backend
pip install -r requirements.txt
```

### Run

```bash
# Windows (launches backend + dashboard)
start_ifdms.bat

# Or manually
cd backend
python main.py
```

Load the Chrome extension from `extension/` via `chrome://extensions` → Load unpacked.

---

## WebSocket Message Protocol

### Inbound (from extension / HUD)
| Type | Payload |
|------|---------|
| `browser_update` | `{url, title, tab_count, switch_rate}` |
| `tab_left` | `{time_on_tab}` |
| `page_content` | `{text}` |
| `set_mode` | `{mode: "Balanced"|"Deep Focus"|"Chill"}` |
| `exam_mode_toggle` | `{enabled: bool}` |
| `user_action` | `{action: "dismiss_overlay"}` |
| `reclaim_complete` | `{tabs_closed: int}` |

### Outbound (to extension / HUD)
| Type | Payload |
|------|---------|
| `state_update` | Focus score, tier, session stats |
| `trigger_intervention` | Overlay / nudge message |
| `sync_blocklist` | `{domains: [...]}` |
| `burnout_warning` | Risk level + reason |
| `badge_unlocked` | Achievement details |
| `pomodoro_phase` | `{phase: "work"|"break", remaining_s}` |

---

## Project Structure

```
.
├── backend/
│   ├── main.py                  # Entry point, main sync loop
│   ├── core/
│   │   ├── monitor.py           # OS-level activity polling
│   │   ├── classifier.py        # Intent classification
│   │   ├── scoring.py           # Focus scoring
│   │   ├── intervention.py      # Intervention engine
│   │   ├── adaptive_learner.py  # Per-user pattern learning
│   │   ├── session_manager.py   # Session lifecycle
│   │   ├── ai_assistant.py      # LLM-powered summaries
│   │   ├── achievements.py      # Gamification
│   │   ├── notifier.py          # System notifications
│   │   ├── procrastination.py   # Loop / rabbit-hole detection
│   │   ├── os_gatekeeper.py     # App-level blocking
│   │   └── net_blocker.py       # Hosts-file blocking
│   ├── network/
│   │   └── ws_server.py         # asyncio WebSocket IPC server
│   ├── data/
│   │   └── db_manager.py        # SQLite persistence
│   └── dashboard/
│       └── app.py               # Flask dashboard
├── extension/                   # Chrome extension (Manifest V3)
├── frontend/                    # Desktop HUD
└── start_ifdms.bat
```

---

## License

MIT
