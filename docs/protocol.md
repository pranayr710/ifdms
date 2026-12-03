# Daemon protocol

The daemon (`daemon/`), the browser extension (`extension/`) and local programs such
as the desktop HUD talk over one WebSocket: `ws://127.0.0.1:8765`. Every message is a
JSON object `{"type": "...", "payload": {...}}`.

The code that enforces this is `daemon/network/protocol.py` (field types and limits)
and `daemon/network/auth.py` (who may connect). `daemon/tests/test_protocol.py` fails
if a message type exists in the code but not here, or here but not in the code.

## Connecting

1. **Origin.** A browser always sends an `Origin` header on a WebSocket upgrade. The
   daemon answers HTTP 403 to any origin that is not `chrome-extension://…` or the
   DayForge planner's own origin (`http://localhost:5173` and `:4173`, plus any listed in
   `DAYFORGE_APP_ORIGINS`), so other web pages never get a socket. A request with no
   `Origin` is a local program, not a page. Set `DAYFORGE_EXTENSION_IDS=<id>[,<id>]` to
   accept only your extension's ID.
2. **First message.** It must be `hello` (with the token) or `pair` (with the pairing
   code). Anything else, a wrong value, or nothing within 5 seconds, and the daemon
   closes the socket with code **4001**.
3. **Then** each message is validated. Unknown types, missing required fields, wrong
   types (a number where a boolean belongs counts as wrong) and strings over their
   limit are dropped, and extra fields are removed. Messages over 64 KiB close the socket.

The token is 64 hex characters in `~/.dayforge/token` (created on first run, readable
only by the owner; `DAYFORGE_HOME` moves the folder). The extension cannot read files,
so it pairs once (the planner the same way, in its Settings): the dashboard (`http://127.0.0.1:5000`) shows a 6-digit code, the user
types it into the extension popup, and the daemon answers `paired` with the token. A
code works once, expires after 10 minutes, and is replaced after 5 wrong attempts.

The dashboard's HTTP API uses the same token, in an `X-DayForge-Token` header.

## Handshake

### `hello`
Client → daemon, first message. `{"type": "hello", "token": "<64 hex>"}`. Answered with `welcome`.

### `pair`
Client → daemon, first message. `{"type": "pair", "code": "123456"}`. Answered with `paired`.

### `welcome`
Daemon → client. The token was right; normal messages may follow. Payload `{}`.

### `paired`
Daemon → client. The code was right. Payload `{"token": "<64 hex>"}`, which the client
keeps and sends in `hello` from then on.

## Client → daemon

| Field limits | |
|---|---|
| URLs | string, ≤ 2048 characters |
| titles | string, ≤ 512 characters |
| durations | number of seconds, 0 to one week |

### `browser_update`
The active tab, every 2 seconds. All fields optional: `url`, `title`, `tab_id` (integer
or null), `time_on_tab_sec`, `idle` (bool), `exam_mode` (bool), `tab_count` (integer),
`context_switch_rate` (tab switches in the last minute), `total_switches` (integer).

### `tab_left`
The user left a tab. Optional `url`, `title`, `time_spent_sec`.

### `page_content`
Text of a page the daemon asked for with `request_page_content`. Required `url` and
`text` (≤ 3000 characters); optional `title`. The extension sends this only for sites
the user switched summaries on for (see [privacy.md](privacy.md)).

### `set_mode`
Required `mode`: one of `Balanced`, `Deep`, `Exam`, `Pomodoro`, `Light`. Optional
`pomo_work_min` (1–240) and `pomo_break_min` (1–120).

### `exam_mode_toggle`
Required `enabled` (bool). Turns the exam lock on or off.

### `exam_mode_ack`
Required `enabled` (bool). The extension confirms it applied `set_exam_mode`.

### `user_action`
Required `action`: `dismiss_overlay`.

### `reclaim_complete`
Required `closed`: how many distracting tabs the extension closed. Re-broadcast to all clients.

### `reclaim_focus`
Ask the extension to close distracting tabs. Payload `{}`. Re-broadcast to all clients.

### `reclaim_focus_hud`
The same, sent by the HUD. Payload `{}`.

### `extension_connected`
Sent after `welcome`. Optional `version` (≤ 32 characters). The daemon answers with
`sync_blocklist`.

### `plan_update`
From the DayForge planner, every minute and whenever the plan changes: the block
planned right now (`block_id`, `title`, `category`, `end_time` as `HH:mm`) and the
next one (`next_title`, `next_start`), and `auto_mode` (false: measure only, never
change the mode), and the rules for this kind of block: `block_sites` and `allow_sites`
(comma-separated domains; blocked ones join the blocklist, allowed ones count as work).
Empty `title` means free time. The daemon picks
its mode from the category (see `daemon/core/plan_link.py`) and measures focus per block.

### `focus_timer`
From the planner when its focus timer starts, pauses or stops: `state`
(`running` | `paused` | `stopped`), `title`, `category`. A running timer means Deep mode.

### `stats_request`
Payload `{}`. Answered with `stats` to the asking client only.

## Daemon → clients

These are broadcast to every authenticated client.

### `state_update`
Every 2 seconds: `current_score`, `label`, `ambient_color`, `active_window`,
`streak_min`, `tab_count`, `context_switches`, `burnout_risk`, `mode`.

### `trigger_intervention`
`tier` (escalation level) and `message`.

### `nudge`
`message`.

### `badge_unlocked`
`id`, `name`, `icon`, `rarity`.

### `loop_detected`
The user keeps returning to the same distraction: `pattern`, `domain`, `visits`, `message`.

### `burnout_warning`
`burnout_risk` and `reason`.

### `pomodoro_phase`
`phase`, `duration_sec` and `round`.

### `mode_changed`
`mode` and `exam_mode`.

### `sync_blocklist`
`domains`: the full list of blocked domains. The extension rebuilds its blocking rules from it.

### `close_blocked_tabs`
`domains`: close tabs already open on these domains (blocking rules only stop new navigations).

### `set_exam_mode`
`enabled` and `whitelist` (domains still allowed during the exam lock).

### `reclaim_focus`
Close distracting tabs. Payload `{}`.

### `reclaim_complete`
Re-broadcast of the extension's `reclaim_complete`, so the HUD can show the count.

### `request_page_content`
`tabId`: send the text of this tab as `page_content` (ignored unless the user opted in for the site).

### `page_summary`
The summary of a page: `summary`, `tags`, `tip`, `source` (which model made it).

### `daemon_stopping`
Sent once when the daemon shuts down (Stop button, Ctrl+C or closing its window).
Payload `{}`. The extension removes every blocking and exam rule, and the HUD exits.
If the daemon dies without sending it, the extension removes the rules after it has
been unreachable for 60 seconds.

### `stats`
Reply to `stats_request`: today's measured `focus_min`, `neutral_min`,
`distraction_min`; `blocks` (the same per planned block, `Unplanned` for the rest);
`hourly` (`hour`, `focus_min`, `distraction_min`); `top_distractions` (`title`, `minutes`).

### `plan_mode`
The daemon changed mode because of the plan: `mode` and `reason`
(e.g. `DSA practice until 18:30`, `focus timer: Graphs`).
