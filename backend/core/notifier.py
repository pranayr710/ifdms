"""
Windows OS-level desktop notifications for IFDMS interventions.
Uses plyer (cross-platform) with fallback to win10toast on Windows.
"""

import threading
import sys

_PLYER_OK    = False
_WIN10_OK    = False

try:
    from plyer import notification as _plyer_notif
    _PLYER_OK = True
except ImportError:
    pass

if not _PLYER_OK and sys.platform == "win32":
    try:
        from win10toast import ToastNotifier as _ToastNotifier
        _WIN10_OK = True
    except ImportError:
        pass


class Notifier:
    def __init__(self):
        self._toast = None
        if _WIN10_OK:
            try:
                self._toast = _ToastNotifier()
            except Exception:
                pass
        self._last_notif_time: dict[str, float] = {}
        self._cooldown = 60.0  # don't spam same message within 60s

    def notify(self, title: str, message: str, tag: str = "general",
               duration: int = 5, urgent: bool = False):
        import time
        now = time.time()
        if now - self._last_notif_time.get(tag, 0) < self._cooldown:
            return
        self._last_notif_time[tag] = now

        threading.Thread(
            target=self._send, args=(title, message, duration, urgent),
            daemon=True
        ).start()

    def _send(self, title: str, message: str, duration: int, urgent: bool):
        try:
            if _PLYER_OK:
                _plyer_notif.notify(
                    title=f"⚡ IFDMS — {title}",
                    message=message,
                    app_name="IFDMS Focus Monitor",
                    timeout=duration
                )
                return
            if self._toast:
                self._toast.show_toast(
                    f"⚡ IFDMS — {title}",
                    message,
                    duration=duration,
                    threaded=False
                )
        except Exception:
            pass

    # ── Convenience wrappers ──────────────────────────────────────────────────

    def nudge(self, app_name: str):
        self.notify("Distraction Detected",
                    f"{app_name} — time to refocus.",
                    tag="nudge", duration=4)

    def hard_block(self, message: str):
        self.notify("🔴 Hard Block",
                    message,
                    tag="hard_block", duration=8, urgent=True)

    def achievement(self, badge_name: str, icon: str):
        self.notify(f"{icon} Achievement Unlocked!",
                    badge_name,
                    tag=f"badge_{badge_name}", duration=5)

    def burnout_warning(self):
        self.notify("Burnout Risk Detected",
                    "You've been fighting distractions for a while. Take a break.",
                    tag="burnout", duration=7)

    def pomodoro_phase(self, phase: str, round_num: int):
        labels = {
            "work":       ("🍅 Focus Time", f"Pomodoro #{round_num} — 25 minutes of deep work."),
            "break":      ("☕ Break Time", "5-minute break. Step away from the screen."),
            "long_break": ("🌿 Long Break", "Great work! Take a 15-minute rest.")
        }
        title, msg = labels.get(phase, ("⏱ Pomodoro", phase))
        self.notify(title, msg, tag=f"pomo_{phase}", duration=6)

    def streak_milestone(self, minutes: int):
        self.notify(f"🔥 {minutes}-Minute Streak!",
                    "You're in the zone — keep going!",
                    tag=f"streak_{minutes}", duration=4)
