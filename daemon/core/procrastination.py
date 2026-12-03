"""
Procrastination loop detector.
Detects when the user keeps returning to the same distracting domain
within a short rolling window — a classic procrastination pattern.

Also detects:
- Tab thrashing (rapid context switches)
- Binge patterns (single distraction site for 10+ min continuously)
"""

import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

_DOMAIN_RE = re.compile(r"https?://(?:www\.)?([^/]+)")


def _domain(url: str) -> str:
    m = _DOMAIN_RE.match(url or "")
    return m.group(1) if m else ""


@dataclass
class LoopEvent:
    domain:     str
    visits:     int
    window_sec: float
    pattern:    str    # "loop" | "binge" | "thrash"
    message:    str


class ProcrastinationDetector:
    WINDOW_SEC    = 600   # 10-minute rolling window for loop detection
    LOOP_THRESH   = 4     # same domain N times in window = loop
    BINGE_THRESH  = 300   # 5 min on one distraction site = binge
    THRASH_THRESH = 8     # 8 tab switches in 30s = thrashing

    def __init__(self):
        # Rolling history: list of (timestamp, domain)
        self._visit_history: deque = deque(maxlen=200)
        # Context switch tracking
        self._switch_times:  deque = deque(maxlen=50)
        self._last_domain    = ""
        # Binge tracking
        self._binge_domain   = ""
        self._binge_start    = 0.0

    def observe(self, url: str, label: str) -> Optional[LoopEvent]:
        domain = _domain(url)
        if not domain:
            return None

        now = time.time()

        # Context switch counter
        if domain != self._last_domain and self._last_domain:
            self._switch_times.append(now)
            self._last_domain = domain

            # Thrash check: N switches in last 30s
            recent = [t for t in self._switch_times if now - t <= 30]
            if len(recent) >= self.THRASH_THRESH:
                return LoopEvent(domain, len(recent), 30, "thrash",
                                 f"Tab thrashing detected ({len(recent)} switches in 30s) — pick one task.")
        else:
            self._last_domain = domain

        # Only track distracting visits
        if label != "DISTRACTION":
            self._binge_domain = ""
            self._binge_start  = 0.0
            return None

        # Binge check
        if domain == self._binge_domain:
            duration = now - self._binge_start
            if duration >= self.BINGE_THRESH:
                return LoopEvent(domain, 1, duration, "binge",
                                 f"Binge detected on {domain} ({int(duration//60)}m) — time to stop.")
        else:
            self._binge_domain = domain
            self._binge_start  = now

        # Loop check: same domain multiple times in rolling window
        self._visit_history.append((now, domain))
        cutoff = now - self.WINDOW_SEC
        recent = [d for t, d in self._visit_history if t >= cutoff and d == domain]
        if len(recent) >= self.LOOP_THRESH:
            return LoopEvent(domain, len(recent), self.WINDOW_SEC, "loop",
                             f"Loop detected: you've visited {domain} {len(recent)}× in 10 min.")

        return None

    def get_context_switch_rate(self, window_sec: float = 300) -> float:
        """Returns context switches per minute in the last N seconds."""
        now = time.time()
        recent = [t for t in self._switch_times if now - t <= window_sec]
        return (len(recent) / window_sec) * 60

    def reset_session(self):
        self._visit_history.clear()
        self._switch_times.clear()
        self._binge_domain = ""
        self._last_domain  = ""
