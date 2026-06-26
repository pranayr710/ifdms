"""
Adaptive learner — observes classification history, flushes to DB,
exposes learned distraction/focus domain sets for the classifier.
"""

import re
import time
from collections import defaultdict
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from data.db_manager import DBManager

# use search(), not match() — URL may not start at position 0 if passed with prefix
_DOMAIN_RE = re.compile(r"https?://(?:www\.)?([^/?#]+)")


def _extract_domain(url: str) -> str:
    if not url:
        return ""
    m = _DOMAIN_RE.search(url)          # ← fixed: was .match()
    return m.group(1).lower() if m else ""


class AdaptiveLearner:
    def __init__(self, db: "DBManager", flush_interval: float = 120.0):
        self.db             = db
        self._flush_interval = flush_interval
        # domain → {label: count since last flush}
        self._pending: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        self._last_flush    = time.time()

    # ── Observation ───────────────────────────────────────────────────────────

    def observe(self, url: str, label: str):
        domain = _extract_domain(url)
        if not domain:
            return
        self._pending[domain][label] += 1
        if time.time() - self._last_flush >= self._flush_interval:
            self._flush()

    def _flush(self):
        if not self._pending:
            self._last_flush = time.time()
            return
        for domain, counts in self._pending.items():
            total = sum(counts.values())
            for label, count in counts.items():
                try:
                    self.db.upsert_learned_pattern(domain, label, count, total)
                except Exception:
                    pass
        self._pending.clear()           # ← fixed: was never cleared
        self._last_flush = time.time()

    # ── Learned domain sets ───────────────────────────────────────────────────

    def get_distraction_domains(self) -> set:
        """Domains where ≥70% of observations were DISTRACTION, min 10 samples."""
        rows = self._safe_patterns()
        result = set()
        for domain, label, count, total in rows:
            if total > 0 and total >= 10 and label == "DISTRACTION":  # ← fixed: added total>0 guard
                if (count / total) >= 0.70:
                    result.add(domain)
        return result

    def get_focus_domains(self) -> set:
        """Domains where ≥70% of observations were DEEP_FOCUS/STUDY, min 10 samples."""
        rows = self._safe_patterns()
        domain_focus:  dict[str, int] = defaultdict(int)
        domain_total:  dict[str, int] = defaultdict(int)
        for domain, label, count, total in rows:
            domain_total[domain] = total
            if label in ("DEEP_FOCUS", "STUDY"):
                domain_focus[domain] += count
        result = set()
        for domain, fc in domain_focus.items():
            tot = domain_total.get(domain, 0)
            if tot > 0 and tot >= 10 and (fc / tot) >= 0.70:
                result.add(domain)
        return result

    def _safe_patterns(self) -> list:
        try:
            return self.db.get_learned_patterns()
        except Exception:
            return []

    # ── Burnout detection ─────────────────────────────────────────────────────

    def detect_burnout(self, session_id: int) -> dict:
        try:
            events = self.db.get_recent_events(session_id, limit=60)
        except Exception:
            return {"burnout_risk": "low", "reason": "DB error"}

        if not events:
            return {"burnout_risk": "low", "reason": "Not enough data"}

        n = len(events)
        distraction_ratio = sum(1 for e in events if e.get("label") == "DISTRACTION") / n
        drift_ratio       = sum(1 for e in events if e.get("label") == "DRIFT")       / n
        low_score_ticks   = sum(1 for e in events if (e.get("score_delta") or 0) < -1.0)

        if distraction_ratio > 0.50 or drift_ratio > 0.40:
            risk   = "high"
            reason = f"High distraction ({int(distraction_ratio*100)}%) or drift ({int(drift_ratio*100)}%) — take a break."
        elif distraction_ratio > 0.30 or low_score_ticks > 20:
            risk   = "medium"
            reason = "Moderate distraction pattern — consider switching mode."
        else:
            risk   = "low"
            reason = "Focus levels look healthy."

        return {
            "burnout_risk":       risk,
            "reason":             reason,
            "distraction_ratio":  round(distraction_ratio, 2),
            "drift_ratio":        round(drift_ratio, 2),
        }
