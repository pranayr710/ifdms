"""
Desktop notifications for DayForge interventions.

On Windows a native toast is shown through PowerShell's WinRT API, which ships
with Windows 10 and 11. plyer, used before, often failed silently there, so the
user saw nothing. plyer and win10toast remain the fallback. Every notification
is also printed to the daemon's console, so the log shows what was shown.
"""

import os
import subprocess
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


# The title and message travel in environment variables, never inside the script
# text: window titles are arbitrary text and must not become PowerShell code.
_TOAST_PS = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null
$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$t = $x.GetElementsByTagName('text')
$t.Item(0).AppendChild($x.CreateTextNode($env:DF_TITLE)) > $null
$t.Item(1).AppendChild($x.CreateTextNode($env:DF_MSG)) > $null
if ($env:DF_URGENT -eq '1') { $x.DocumentElement.SetAttribute('scenario', 'reminder') }
$n = [Windows.UI.Notifications.ToastNotification]::new($x)
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show($n)
"""


def _windows_toast(title: str, message: str, urgent: bool) -> bool:
    env = dict(os.environ, DF_TITLE=title[:120], DF_MSG=message[:240],
               DF_URGENT="1" if urgent else "0")
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", _TOAST_PS],
            env=env, capture_output=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0
    except Exception:
        return False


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
               duration: int = 5, urgent: bool = False, cooldown: float | None = None):
        import time
        now = time.time()
        wait = self._cooldown if cooldown is None else cooldown
        if now - self._last_notif_time.get(tag, 0) < wait:
            return
        self._last_notif_time[tag] = now
        print(f"  >> NOTIFY  {title}: {message}")

        threading.Thread(
            target=self._send, args=(title, message, duration, urgent),
            daemon=True
        ).start()

    def _send(self, title: str, message: str, duration: int, urgent: bool):
        if sys.platform == "win32" and _windows_toast(f"DayForge: {title}", message, urgent):
            return
        try:
            if _PLYER_OK:
                _plyer_notif.notify(
                    title=f"⚡ DayForge — {title}",
                    message=message,
                    app_name="DayForge",
                    timeout=duration
                )
                return
            if self._toast:
                self._toast.show_toast(
                    f"⚡ DayForge — {title}",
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
