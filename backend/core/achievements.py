"""
Achievement / badge system for IFDMS.
Evaluated every monitoring tick; badges unlock exactly once per install.
"""

import time
from dataclasses import dataclass
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from data.db_manager import DBManager


@dataclass
class Badge:
    id:          str
    name:        str
    description: str
    icon:        str
    rarity:      str   # common | rare | epic | legendary


BADGES: list[Badge] = [
    Badge("first_focus",        "First Steps",       "Reach DEEP_FOCUS for the first time",           "🎯", "common"),
    Badge("streak_10",          "On a Roll",          "Maintain a 10-minute focus streak",              "🔥", "common"),
    Badge("streak_30",          "Deep Diver",         "Maintain a 30-minute focus streak",              "🌊", "rare"),
    Badge("streak_60",          "Flow State",         "Maintain a 60-minute focus streak",              "⚡", "epic"),
    Badge("score_700",          "Sharp Mind",         "Reach a focus score of 700",                     "🧠", "common"),
    Badge("score_900",          "Focus God",          "Reach a focus score of 900",                     "👑", "legendary"),
    Badge("comeback_200",       "Comeback Kid",       "Recover 200+ score points in one session",       "💪", "rare"),
    Badge("clean_hour",         "Clean Hour",         "60 consecutive minutes with zero distractions",  "✨", "epic"),
    Badge("early_bird",         "Early Bird",         "Focus session active before 7 AM",               "🌅", "rare"),
    Badge("night_owl",          "Night Owl",          "Maintain focus after 11 PM",                     "🦉", "rare"),
    Badge("pomo_4",             "Pomodoro Master",    "Complete 4 Pomodoro work blocks",                "🍅", "rare"),
    Badge("exam_warrior",       "Exam Warrior",       "Stay in Exam mode for 60+ minutes",              "🛡️",  "epic"),
    Badge("no_distract_session","Iron Will",          "30+ min session with zero distraction events",   "🗿", "legendary"),
    Badge("resilience",         "Resilience",         "Recover from score below 200 back above 500",    "🔄", "epic"),
]

BADGE_MAP     = {b.id: b for b in BADGES}
RARITY_COLOR  = {
    "common":    "#aaaaaa",
    "rare":      "#4a90e2",
    "epic":      "#a855f7",
    "legendary": "#f1c40f"
}


class AchievementEngine:
    def __init__(self, db: "DBManager"):
        self.db = db
        self._unlocked: set[str] = set(self._safe_load_unlocked())

        # Session tracking — reset each session
        self._session_min_score      = float("inf")   # ← fixed: was 1000.0
        self._session_max_recovery   = 0.0
        self._session_distract_ticks = 0
        self._clean_minutes          = 0.0
        self._pomo_rounds            = 0
        self._exam_minutes           = 0.0

    def _safe_load_unlocked(self) -> list:
        try:
            return self.db.get_unlocked_badge_ids()
        except Exception:
            return []

    # ── Per-tick evaluation ───────────────────────────────────────────────────

    def tick(self, label: str, score: float, streak_sec: float,
             mode: str, delta: float) -> list[Badge]:
        """Returns list of newly unlocked badges this tick."""
        newly: list[Badge] = []

        # Track session minimum and recovery
        if score < self._session_min_score:
            self._session_min_score = score
        recovery = score - self._session_min_score
        self._session_max_recovery = max(self._session_max_recovery, recovery)

        # Track clean time vs distraction
        if label == "DISTRACTION":
            self._session_distract_ticks += 1
            self._clean_minutes = 0.0
        else:
            self._clean_minutes += 2.0 / 60.0   # 2s tick → fractional minutes

        if mode == "Exam":
            self._exam_minutes += 2.0 / 60.0

        streak_min = streak_sec / 60.0
        hour       = time.localtime().tm_hour

        checks = [
            ("first_focus",        label in ("DEEP_FOCUS", "STUDY")),
            ("streak_10",          streak_min >= 10),
            ("streak_30",          streak_min >= 30),
            ("streak_60",          streak_min >= 60),
            ("score_700",          score >= 700),
            ("score_900",          score >= 900),
            ("comeback_200",       self._session_max_recovery >= 200),
            ("clean_hour",         self._clean_minutes >= 60),
            ("early_bird",         hour < 7 and label in ("DEEP_FOCUS", "STUDY")),
            ("night_owl",          hour >= 23 and label in ("DEEP_FOCUS", "STUDY")),
            ("pomo_4",             self._pomo_rounds >= 4),
            ("exam_warrior",       self._exam_minutes >= 60),
            ("no_distract_session",self._session_distract_ticks == 0 and streak_min >= 30),
            ("resilience",         self._session_min_score < 200 and score >= 500),
        ]

        for badge_id, condition in checks:
            if condition and badge_id not in self._unlocked:
                self._unlocked.add(badge_id)
                self._safe_unlock(badge_id)
                b = BADGE_MAP[badge_id]
                newly.append(b)

        return newly

    def _safe_unlock(self, badge_id: str):
        try:
            self.db.unlock_badge(badge_id)
        except Exception:
            pass

    # ── Called by SessionManager when a Pomodoro work block completes ─────────

    def on_pomodoro_complete(self):
        self._pomo_rounds += 1

    # ── Dashboard view ────────────────────────────────────────────────────────

    def get_all_with_status(self) -> list[dict]:
        try:
            db_rows = {r["badge_id"]: r.get("unlocked_at", "")
                       for r in self.db.get_all_badges()}
        except Exception:
            db_rows = {}
        result = []
        for b in BADGES:
            result.append({
                "id":          b.id,
                "name":        b.name,
                "description": b.description,
                "icon":        b.icon,
                "rarity":      b.rarity,
                "color":       RARITY_COLOR[b.rarity],
                "unlocked":    b.id in self._unlocked,
                "unlocked_at": db_rows.get(b.id, ""),
            })
        return result
