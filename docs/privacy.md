# Privacy

DayForge watches what you work on, so what it collects, where it goes and how long it
stays are part of the design, not an afterthought.

| What | Collected? | Where it goes |
|---|---|---|
| Active window title and process name | yes, every 2 s | the daemon's SQLite file on this computer |
| Active tab URL and title | yes, every 2 s | the same file |
| Key presses | **not watched.** The daemon asks Windows only for the time since the last keyboard or mouse input (idle detection). There is no keyboard hook | not stored |
| Form fields, passwords | never | — |
| Page text | **off by default**. On only for sites you switch on in the extension popup ("Page summaries on …"), at most 3,000 characters | summarised on this computer (local model via Ollama, or a built-in extractive summary) |
| Anything, to a remote model | **only if `DAYFORGE_REMOTE_AI=1`** is set. An `ANTHROPIC_API_KEY` alone is not enough | the model provider |

## Who can read it

Nothing listens beyond `127.0.0.1`, and loopback is not enough on its own, because any
web page can send requests to `127.0.0.1`. So:

- the WebSocket refuses web pages by their `Origin` and every client by default, until
  it presents the token or pairs ([protocol.md](protocol.md));
- the dashboard API has no CORS, needs the token in a header, and refuses requests whose
  `Host` is not a loopback name (which defeats DNS rebinding).

The PWA in `app/` keeps its own data in the browser's IndexedDB and has no server.

## How long it stays

- History older than **30 days** is deleted automatically, at start and every 6 hours.
  Change it with `DAYFORGE_RETENTION_DAYS` (`0` keeps everything).
- **Delete all my history** on the dashboard empties every history table (sessions,
  events, page summaries, timeline, learned patterns, badges), then rewrites the
  database file so deleted rows cannot be recovered from it. Your blocklist, schedules
  and settings are kept.
