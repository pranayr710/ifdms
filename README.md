# DayForge

**A local-first productivity system that knows what you are working on.**

DayForge has three parts that run on your own machine and share no server. The planner
says what you should be doing; the daemon sees what you are doing and keeps the two together.

```
 browser                                    your computer
 ┌───────────────────────────┐   WS     ┌───────────────────────────────────────────┐
 │ app/   (React PWA)        │  token   │ daemon/   (Python)                        │
 │ timetable, tasks, timer   │─────────►│ plan → mode (Deep / Balanced / Light),    │
 │ "Planned vs. actual"      │◄─────────│ focus booked per planned block            │
 └───────────────────────────┘ live+stats│                                           │
 ┌───────────────────────────┐          │ window + tab → focus label → score,       │
 │ extension/                │◄────────►│ warn → remind → close the tab,            │
 │ tab URL, blocking rules   │  token   │ site/app blocking · SQLite · :5000        │
 └───────────────────────────┘          └───────────────────────────────────────────┘
```

| Folder | What | Stack |
|---|---|---|
| [`app/`](app/) | The planner: day/week/month schedule merged from a timetable and routines, tasks and habits, a focus timer that logs exact seconds, DSA and curriculum tracking, analytics. [User guide](app/README.md) | React 19, TypeScript, Vite, Dexie (IndexedDB), Workbox PWA |
| [`daemon/`](daemon/) | Watches the active window and tab, labels it focused or distracted, scores the session, nudges, blocks sites and apps. [Details](daemon/README.md) | Python 3, asyncio WebSocket, Flask, SQLite |
| [`extension/`](extension/) | The browser side: reports the active tab, applies blocking rules, closes distracting tabs | Chrome Manifest V3 |

## Planner and daemon together

Pair the planner once (Settings → Focus guard, with the code from
`http://127.0.0.1:5000`), and then:

- **Your timetable sets the strictness.** A DSA, project or placement block puts the daemon
  in Deep mode, a class in Balanced, a break in Light; a running focus timer is always Deep.
  A mode you pick by hand holds until the next block, Exam mode is never switched off for
  you, and if the planner is closed for 10 minutes the daemon stops following it.
- **Warnings name the plan:** "Distraction: YouTube. You planned DSA practice until 18:30."
- **Planned vs. actual.** Every 2 seconds of activity is booked against the block planned
  at that moment, so Analytics shows how much of each block was really focused, neutral or
  distracted, by hour, and what pulled you away. Measured, not self-reported.
- **Live status** in the planner's header: focused or distracted, score, mode.
- **Site rules by block** (Settings): extra sites blocked during deep-work blocks, sites that
  count as work in classes (YouTube lectures), and so on, applied only while that block is on.
- **Start-focus prompt.** When a deep-work block begins and no timer runs, the planner offers to
  start one for it (and, if allowed, sends a browser notification when it is in the background).
- **End-of-block review.** When a block ends the daemon notifies "DSA practice ended: 72%
  focused"; Analytics suggests done / partial / wasted for each finished block from the
  measured share (60% / 25% thresholds) and logs the focused minutes in one click.
- **Weekly report:** focused and distracted minutes per day and per kind of block, and the
  best and hardest hours of the day.
- **Coach** (`daemon/core/coach.py`): suggestions backed by the numbers, only with enough
  data: a site eating a kind of block (with a one-click "Block it" rule), a block that keeps
  failing and the hours that would suit it, a block that works at one time and not another.

Without a daemon the planner works exactly as before. Code: `app/src/services/daemon/`,
`daemon/core/plan_link.py`; messages: [`docs/protocol.md`](docs/protocol.md).

## Security: two holes found and closed

The daemon listens only on `127.0.0.1`, which is easy to mistake for private. It is not:
any web page you open can make requests to `127.0.0.1`.

1. **The WebSocket accepted anyone.** Browsers do not apply the same-origin policy to
   WebSockets, so any site could connect to `ws://127.0.0.1:8765`, receive the stream of
   window titles and URLs, and send `exam_mode_toggle` or `set_mode`.
2. **The dashboard API allowed every origin** (`CORS(app)`) and parsed any body as JSON,
   so any site could switch on hosts-file blocking, edit the blocklist, or read browsing
   history and page summaries from `http://127.0.0.1:5000/api/…`.

Now:

- The WebSocket refuses web-page origins at the HTTP upgrade (403), and every client must
  send a 256-bit token as its first message or be closed within 5 seconds.
- The browser extension gets the token by **pairing**: a 6-digit code shown on the
  dashboard, single-use, expiring after 10 minutes and replaced after 5 wrong guesses.
- Every message is validated against one schema ([`docs/protocol.md`](docs/protocol.md));
  malformed ones are dropped.
- The dashboard API has no CORS, requires the token in a header, and refuses requests
  whose `Host` is not a loopback name, which stops DNS rebinding.

`daemon/tests/` proves each of these against a running server.

## Privacy by default

Page text is never read unless you turn summaries on for that site; key presses are
never watched (there is no keyboard hook); nothing goes to a remote model unless you set
`DAYFORGE_REMOTE_AI=1`; history is deleted after 30 days; and the dashboard has a
**Delete all my history** button that also rewrites the database file. Full table:
[`docs/privacy.md`](docs/privacy.md).

## Run it

The app on its own:

```bash
cd app && npm install && npm run dev        # http://localhost:5173
```

With the daemon and extension:

```bash
cd daemon && pip install -r requirements.txt && python main.py
# chrome://extensions → Developer mode → Load unpacked → extension/
# open the extension popup and type the pairing code shown on http://127.0.0.1:5000
```

`scripts/start-daemon.sh` (macOS/Linux) and `scripts\start-daemon.bat` (Windows) start the
daemon from anywhere. Site and app blocking through the hosts file needs an administrator
shell; the window monitor uses Windows APIs.

## Tests

```bash
cd app && npm run lint && npm run build
cd daemon && python -m pytest tests
```

CI runs both on every push (`.github/workflows/ci.yml`).

## Docs

- [`docs/protocol.md`](docs/protocol.md): every WebSocket message, and how clients authenticate
- [`docs/privacy.md`](docs/privacy.md): what is collected, where it goes, how long it stays
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`docs/DATABASE_SCHEMA.md`](docs/DATABASE_SCHEMA.md), [`docs/DESIGN.md`](docs/DESIGN.md): the app

## Team

- [@pranayr710](https://github.com/pranayr710): the daemon and extension
  (IFDMS), the merge, security and privacy work, the app's Aurora Glass redesign and
  correctness fixes
- [@ysujith728](https://github.com/ysujith728) (Sujith): the app's foundation: offline-first PWA,
  schedule and timetable engine, date navigation, the exact-second focus timer, theme
  settings, YouTube and dev redirects

## History

This repository started as IFDMS (the daemon and extension, first commit `525b881`). The
DayForge app ([pranayr710/DayForge](https://github.com/pranayr710/DayForge)) was merged in
with its history, and the IFDMS code moved to `daemon/` and `extension/`
(`git log --follow daemon/core/classifier.py`).
