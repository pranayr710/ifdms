"""
Session manager — Pomodoro timer, exam mode, session goals.
Broadcasts phase changes via the IPC server.
"""

import time
import threading
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from network.ws_server import IPCServer

# Exact domain names whitelisted in exam mode for declarativeNetRequest.
# These must be proper hostnames — no wildcards or substring patterns.
_DEFAULT_EXAM_DOMAINS = [
    "github.com", "gitlab.com", "stackoverflow.com", "wikipedia.org",
    "arxiv.org", "docs.python.org", "docs.djangoproject.com",
    "developer.mozilla.org", "learn.microsoft.com", "docs.microsoft.com",
    "docs.google.com", "developer.android.com", "developer.apple.com",
    "cppreference.com", "kaggle.com", "colab.research.google.com",
    "leetcode.com", "hackerrank.com", "w3schools.com", "geeksforgeeks.org",
    "localhost", "127.0.0.1",
]

POMODORO_WORK_SEC       = 25 * 60
POMODORO_BREAK_SEC      = 5  * 60
POMODORO_LONG_BREAK_SEC = 15 * 60

# One complete Pomodoro cycle = 4 work blocks
# work → break (×3) → work → long_break
_POMO_CYCLE = [
    ("work",       POMODORO_WORK_SEC),
    ("break",      POMODORO_BREAK_SEC),
    ("work",       POMODORO_WORK_SEC),
    ("break",      POMODORO_BREAK_SEC),
    ("work",       POMODORO_WORK_SEC),
    ("break",      POMODORO_BREAK_SEC),
    ("work",       POMODORO_WORK_SEC),
    ("long_break", POMODORO_LONG_BREAK_SEC),
]


class SessionManager:
    MODES = {"Balanced", "Deep", "Exam", "Pomodoro", "Light"}

    def __init__(self, ipc: "IPCServer"):
        self.ipc  = ipc
        self.mode = "Balanced"
        self.exam_mode     = False
        self.exam_whitelist: list[str] = list(_DEFAULT_EXAM_DOMAINS)

        # Pomodoro
        self._pomo_active    = False
        self._pomo_phase     = "work"
        self._pomo_round     = 0          # completed work blocks
        self._pomo_remaining = POMODORO_WORK_SEC
        self._pomo_thread: Optional[threading.Thread] = None
        self._pomo_stop      = threading.Event()
        self._active_cycle   = list(_POMO_CYCLE)   # default; rebuilt by start_pomodoro

        # External hooks — set by main.py
        self.on_pomo_round_complete = None   # callable()
        self.on_pomo_phase_change   = None   # callable(phase: str, round: int)

    # ── Mode control ──────────────────────────────────────────────────────────

    def set_mode(self, mode: str, work_min: int = 25, break_min: int = 5):
        if mode not in self.MODES:
            return
        prev = self.mode
        self.mode = mode

        if mode == "Exam":
            self.exam_mode = True
            self._broadcast_exam(True)
        elif prev == "Exam":
            self.exam_mode = False
            self._broadcast_exam(False)

        if mode == "Pomodoro":
            self.start_pomodoro(work_min=work_min, break_min=break_min)
        elif prev == "Pomodoro":
            self.stop_pomodoro()

        self.ipc.broadcast_sync({
            "type": "mode_changed",
            "payload": {"mode": mode, "exam_mode": self.exam_mode}
        })

    def set_exam_whitelist(self, domains: list):
        self.exam_whitelist = domains
        if self.exam_mode:
            self._broadcast_exam(True)

    def _broadcast_exam(self, enabled: bool):
        self.ipc.broadcast_sync({
            "type": "set_exam_mode",
            "payload": {"enabled": enabled, "whitelist": self.exam_whitelist}
        })

    # ── Pomodoro ──────────────────────────────────────────────────────────────

    def start_pomodoro(self, work_min: int = 25, break_min: int = 5):
        if self._pomo_active:
            self.stop_pomodoro()
        work_sec  = work_min  * 60
        break_sec = break_min * 60
        long_sec  = max(break_sec * 2, 15 * 60)
        self._active_cycle = [
            ("work",       work_sec),
            ("break",      break_sec),
            ("work",       work_sec),
            ("break",      break_sec),
            ("work",       work_sec),
            ("break",      break_sec),
            ("work",       work_sec),
            ("long_break", long_sec),
        ]
        self._pomo_stop.clear()
        self._pomo_active = True
        self._pomo_thread = threading.Thread(
            target=self._pomo_loop, daemon=True, name="ifdms-pomo"
        )
        self._pomo_thread.start()

    def stop_pomodoro(self):
        self._pomo_stop.set()
        if self._pomo_thread and self._pomo_thread.is_alive():
            self._pomo_thread.join(timeout=2.0)
        self._pomo_active    = False
        self._pomo_round     = 0
        self._pomo_phase     = "work"
        self._pomo_remaining = POMODORO_WORK_SEC
        self._pomo_thread    = None

    def _pomo_loop(self):
        cycle_pos = 0   # position within _active_cycle
        work_blocks_done = 0

        while not self._pomo_stop.is_set():
            phase, duration = self._active_cycle[cycle_pos]
            self._pomo_phase     = phase
            self._pomo_remaining = duration

            self.ipc.broadcast_sync({
                "type": "pomodoro_phase",
                "payload": {
                    "phase":        phase,
                    "duration_sec": duration,
                    "round":        work_blocks_done + 1
                }
            })
            if self.on_pomo_phase_change:
                try:
                    self.on_pomo_phase_change(phase, work_blocks_done + 1)
                except Exception:
                    pass

            # Count down second by second
            elapsed = 0
            while elapsed < duration and not self._pomo_stop.is_set():
                time.sleep(1)
                elapsed += 1
                self._pomo_remaining = max(0, duration - elapsed)

            if self._pomo_stop.is_set():
                return

            # Track completed work blocks for achievements
            if phase == "work":
                work_blocks_done += 1
                self._pomo_round = work_blocks_done
                if self.on_pomo_round_complete:
                    try:
                        self.on_pomo_round_complete()
                    except Exception:
                        pass

            # Advance cycle position
            cycle_pos = (cycle_pos + 1) % len(self._active_cycle)

    @property
    def pomodoro_status(self) -> dict:
        return {
            "active":        self._pomo_active,
            "phase":         self._pomo_phase,
            "remaining_sec": self._pomo_remaining,
            "round":         self._pomo_round
        }

    # ── Intervention threshold per mode ──────────────────────────────────────

    def get_distraction_threshold(self) -> float:
        """Seconds of continuous distraction before the hard block (tier 4).
        Nudges come at 15%, 35% and 60% of this. It was 5-30 s, so a quick look at
        a chat or a misread page minimised windows within seconds."""
        return {
            "Balanced": 120.0,
            "Deep":      60.0,
            "Exam":      30.0,
            "Pomodoro":  90.0,
            "Light":    300.0
        }.get(self.mode, 120.0)
