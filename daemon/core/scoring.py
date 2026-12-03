class FocusScorer:
    _DELTAS = {
        "DEEP_FOCUS":  1.5,
        "STUDY":       1.0,
        "NEUTRAL":     0.0,
        "DRIFT":      -0.5,
        "DISTRACTION":-1.5,
    }

    def __init__(self):
        self.score      = 500.0
        self.streak_sec = 0.0

    def tick(self, label: str, duration_sec: float) -> tuple[float, float]:
        base_delta = self._DELTAS.get(label, 0) * duration_sec
        multiplier = 1.0

        if label in ("DEEP_FOCUS", "STUDY"):
            self.streak_sec += duration_sec
            if self.streak_sec >= 1200:   # 20-minute streak bonus
                multiplier = 1.2
        else:
            if label == "DISTRACTION":
                self.streak_sec = 0.0

        actual_delta = base_delta * multiplier

        # Bounce-back bonus when recovering from a low score
        if actual_delta > 0 and self.streak_sec <= duration_sec and self.score <= 500:
            actual_delta += 10.0

        self.score = max(0.0, min(1000.0, self.score + actual_delta))
        return self.score, actual_delta
