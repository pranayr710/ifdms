"""
The WebSocket message contract between daemon/, extension/ and local clients.
docs/protocol.md describes the same messages for people; tests check the two agree.

Every message is {"type": str, "payload": object}. Inbound messages are validated
here before the daemon acts on them: unknown types, missing payloads, wrong field
types and oversized strings are dropped, so a client can only ever trigger the
handlers below with well-formed values.
"""

from __future__ import annotations

from typing import Any

MAX_MESSAGE_BYTES = 64 * 1024
MAX_PAGE_TEXT = 3000
MODES = ("Balanced", "Deep", "Exam", "Pomodoro", "Light")

# field -> (python types, required, constraint)
_STR = (str,)
_NUM = (int, float)
_INT = (int,)
_BOOL = (bool,)


def _s(limit):
    return lambda v: len(v) <= limit


def _range(lo, hi):
    return lambda v: lo <= v <= hi


def _one_of(*values):
    return lambda v: v in values


# Messages a client may send. Handshake messages (hello, pair) are handled
# before this table applies; see ws_server.IPCServer.handle_client.
INBOUND: dict[str, dict[str, tuple]] = {
    "browser_update": {
        "url": (_STR, False, _s(2048)),
        "title": (_STR, False, _s(512)),
        "tab_id": (_INT + (type(None),), False, None),
        "time_on_tab_sec": (_NUM, False, _range(0, 7 * 24 * 3600)),
        "idle": (_BOOL, False, None),
        "exam_mode": (_BOOL, False, None),
        "tab_count": (_INT, False, _range(0, 100_000)),
        "context_switch_rate": (_NUM, False, _range(0, 10_000)),
        "total_switches": (_INT, False, _range(0, 10_000_000)),
    },
    "tab_left": {
        "url": (_STR, False, _s(2048)),
        "title": (_STR, False, _s(512)),
        "time_spent_sec": (_NUM, False, _range(0, 7 * 24 * 3600)),
    },
    "page_content": {
        "url": (_STR, True, _s(2048)),
        "title": (_STR, False, _s(512)),
        "text": (_STR, True, _s(MAX_PAGE_TEXT)),
    },
    "set_mode": {
        "mode": (_STR, True, _one_of(*MODES)),
        "pomo_work_min": (_INT, False, _range(1, 240)),
        "pomo_break_min": (_INT, False, _range(1, 120)),
    },
    "exam_mode_toggle": {"enabled": (_BOOL, True, None)},
    "exam_mode_ack": {"enabled": (_BOOL, True, None)},
    "user_action": {"action": (_STR, True, _one_of("dismiss_overlay"))},
    "reclaim_complete": {"closed": (_INT, True, _range(0, 100_000))},
    "reclaim_focus": {},
    "reclaim_focus_hud": {},
    "extension_connected": {"version": (_STR, False, _s(32))},
    # From the DayForge planner (app/)
    "plan_update": {
        "block_id": (_STR, False, _s(128)),
        "title": (_STR, False, _s(200)),
        "category": (_STR, False, _s(32)),
        "end_time": (_STR, False, _s(5)),
        "next_title": (_STR, False, _s(200)),
        "next_start": (_STR, False, _s(5)),
        "auto_mode": (_BOOL, False, None),
        "block_sites": (_STR, False, _s(2000)),
        "allow_sites": (_STR, False, _s(2000)),
    },
    "focus_timer": {
        "state": (_STR, True, _one_of("running", "paused", "stopped")),
        "title": (_STR, False, _s(200)),
        "category": (_STR, False, _s(32)),
    },
    "stats_request": {},
}

# Messages the daemon sends. Listed for docs/protocol.md and its consistency test.
OUTBOUND = (
    "welcome", "paired", "state_update", "trigger_intervention", "nudge",
    "badge_unlocked", "loop_detected", "burnout_warning", "pomodoro_phase",
    "mode_changed", "sync_blocklist", "close_blocked_tabs", "set_exam_mode",
    "reclaim_focus", "reclaim_complete", "request_page_content", "page_summary",
    "daemon_stopping", "stats", "plan_mode",
)


def validate(msg: Any) -> tuple[str, dict] | None:
    """Return (type, payload) for a well-formed inbound message, else None."""
    if not isinstance(msg, dict):
        return None
    t = msg.get("type")
    spec = INBOUND.get(t) if isinstance(t, str) else None
    if spec is None:
        return None
    payload = msg.get("payload", {})
    if not isinstance(payload, dict):
        return None
    clean = {}
    for field, (types, required, check) in spec.items():
        if field not in payload:
            if required:
                return None
            continue
        v = payload[field]
        # bool is an int in Python; do not let True pass as a count.
        if isinstance(v, bool) and bool not in types:
            return None
        if not isinstance(v, types):
            return None
        if check is not None and v is not None and not check(v):
            return None
        clean[field] = v
    return t, clean
