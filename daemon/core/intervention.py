"""
Graduated intervention engine.

Tiers:
  0 — no action
  1 — ambient nudge  (soft badge/toast)
  2 — soft prompt    (tooltip + window label warning)
  3 — firm warning   (HUD turns red, extension grayscale)
  4 — hard block     (full-screen overlay, window minimized)
"""

_DISMISS_GRACE_SEC = 60.0   # after dismissing, keep tier ≤ 1 for this long


class InterventionEngine:
    def __init__(self):
        self.current_tier         = 0
        self.distraction_duration = 0.0
        self.grace_ticks          = 0.0
        self._threshold           = 120.0  # seconds → tier-4; scaled per mode
        self._dismiss_cooldown    = 0.0    # remaining post-dismiss grace seconds

    # ── Configuration ─────────────────────────────────────────────────────────

    def set_threshold(self, seconds: float):
        """SessionManager calls this when mode changes."""
        self._threshold = max(3.0, float(seconds))

    # ── Per-tick evaluation ───────────────────────────────────────────────────

    def evaluate(self, label: str, duration_sec: float) -> tuple[int, str]:
        # Post-dismiss cooldown: max tier = 1 so overlay cannot re-appear
        if self._dismiss_cooldown > 0:
            self._dismiss_cooldown -= duration_sec
            if label == "DISTRACTION":
                self.distraction_duration += duration_sec
                return 1, "Stay focused — you committed to it."
            self.distraction_duration = 0.0
            return 0, ""

        if label != "DISTRACTION":
            self.grace_ticks += duration_sec
            if self.grace_ticks >= 6.0:
                self.distraction_duration = 0.0
                if label in ("DEEP_FOCUS", "STUDY"):
                    self.current_tier = 0
            return self.current_tier, ""

        # In distraction — reset grace window
        self.grace_ticks = 0.0
        self.distraction_duration += duration_sec
        t = self._threshold

        # Map distraction time → tier with hysteresis
        if self.distraction_duration >= t:
            self.current_tier = 4
            return 4, "Hard Block — refocus now."

        if self.distraction_duration >= t * 0.60:
            self.current_tier = 3
            return 3, "Firm Warning — close this tab."

        if self.distraction_duration >= t * 0.35:
            self.current_tier = 2
            return 2, "Soft Prompt — still on track?"

        if self.distraction_duration >= t * 0.15:
            self.current_tier = 1
            return 1, "Ambient nudge — distraction detected."

        return 0, ""

    # ── Dismiss (user acknowledges overlay) ──────────────────────────────────

    def dismiss(self):
        """
        Called when the user types 'I choose to focus' and dismisses
        the hard-block overlay.  Resets the distraction clock and starts
        a 60-second grace period during which the overlay cannot re-appear.
        """
        self.distraction_duration = 0.0
        self.current_tier         = 0
        self.grace_ticks          = 0.0
        self._dismiss_cooldown    = _DISMISS_GRACE_SEC
