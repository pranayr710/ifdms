"""
OS Monitor — captures active window, process name and idle time.
Uses Win32 API directly (ctypes) for fast, accurate window/process detection
instead of iterating all processes on every tick.

Idle time comes from GetLastInputInfo, which Windows keeps anyway. An earlier
version installed global keyboard and mouse hooks (pynput) to count input; a
low-level hook makes Windows wait for this Python process on every key press
and mouse move, so whenever the daemon was busy the whole desktop lagged or
froze. Nothing here hooks input, and no key is ever seen.
"""

import time
import sys
import ctypes
from ctypes import wintypes
import psutil
from typing import Tuple
from core.models import ActivitySnapshot

# ── Win32 helpers ─────────────────────────────────────────────────────────────

_user32  = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32

SW_MINIMIZE = 6

def _win32_active_window() -> Tuple[str, str]:
    """Returns (title, process_name) of the foreground window using Win32 API."""
    try:
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return "", ""

        # Get window title
        length = _user32.GetWindowTextLengthW(hwnd)
        buf    = ctypes.create_unicode_buffer(length + 1)
        _user32.GetWindowTextW(hwnd, buf, length + 1)
        title  = buf.value

        # Get PID directly from window handle — O(1), no process iteration
        pid = ctypes.c_ulong(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            proc_name = psutil.Process(pid.value).name()
        except Exception:
            proc_name = "unknown"

        return title, proc_name
    except Exception:
        return "", ""


def _win32_all_window_titles() -> list:
    titles = []
    def _cb(hwnd, _):
        if _user32.IsWindowVisible(hwnd):
            length = _user32.GetWindowTextLengthW(hwnd)
            if length:
                buf = ctypes.create_unicode_buffer(length + 1)
                _user32.GetWindowTextW(hwnd, buf, length + 1)
                t = buf.value.strip()
                if t:
                    titles.append(t.lower())
        return True
    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int))
    _user32.EnumWindows(EnumWindowsProc(_cb), 0)
    return titles


def minimize_window(hwnd: int):
    _user32.ShowWindow(hwnd, SW_MINIMIZE)


def get_foreground_hwnd() -> int:
    return _user32.GetForegroundWindow()


# ── Idle time without input hooks ─────────────────────────────────────────────

class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


_kernel32.GetTickCount.restype = ctypes.c_uint


def idle_seconds() -> float:
    """Seconds since the last keyboard or mouse input anywhere on the desktop."""
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not _user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    # Both counters wrap after 49.7 days; unsigned subtraction handles that.
    return ((_kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


# ── pycaw for audio detection ─────────────────────────────────────────────────

_PYCAW_OK = False
try:
    from pycaw.pycaw import AudioUtilities as _AudioUtil
    _PYCAW_OK = True
except Exception:
    pass

BROWSER_PROCS = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe"}
BG_DISTRACT_KW = [
    "youtube", "twitch", "netflix", "hulu", "prime video", "disney+",
    "shorts", "reels", "tiktok", "instagram", "snapchat", "9gag",
    "facebook", "twitter", "reddit",
]


class OSMonitor:
    def __init__(self, poll_interval: float = 2.0):
        self.poll_interval    = poll_interval
        self._window_titles_cache: list = []
        self._titles_cache_age: float = 0.0
        self._stop = False

    # ── Audio detection ───────────────────────────────────────────────────────

    def _browser_audio_playing(self) -> bool:
        if not _PYCAW_OK:
            return False
        try:
            for s in _AudioUtil.GetAllSessions():
                if s.State == 1 and s.Process and s.Process.name().lower() in BROWSER_PROCS:
                    return True
        except Exception:
            pass
        return False

    # ── Background distraction check (cached every 10s) ──────────────────────

    def _is_bg_distracting(self) -> bool:
        now = time.time()
        if now - self._titles_cache_age > 10.0:
            try:
                self._window_titles_cache = _win32_all_window_titles()
            except Exception:
                self._window_titles_cache = []
            self._titles_cache_age = now
        return any(kw in t for t in self._window_titles_cache for kw in BG_DISTRACT_KW)

    # ── Main snapshot ─────────────────────────────────────────────────────────

    def capture_snapshot(self) -> ActivitySnapshot:
        title, process = _win32_active_window()

        idle_sec        = idle_seconds()

        bg_distract  = self._is_bg_distracting()
        audio_on     = self._browser_audio_playing()

        # bg_distraction: distracting window title visible in any open window.
        # Audio alone is NOT flagged — a tutorial or focus music is fine.
        is_bg_distraction = bg_distract

        return ActivitySnapshot(
            timestamp      = time.time(),
            window_title   = title,
            process_name   = process,
            browser_url    = None,
            kb_events_sec  = 0.0,     # input is no longer counted (see module docstring)
            mouse_delta    = 0.0,
            idle_time_sec  = idle_sec,
            audio_playing  = audio_on,
            bg_distraction = is_bg_distraction,
        )

    def stop(self):
        self._stop = True

    def run(self, callback):
        print(f"  OS Monitor: poll={self.poll_interval}s | idle=GetLastInputInfo | Win32 window API")
        while not self._stop:
            started = time.monotonic()
            try:
                callback(self.capture_snapshot())
            except Exception as e:
                # One bad tick (a window closing mid-read, a locked database) must
                # not kill the loop and leave blocking half-applied.
                print(f"  [monitor] tick failed: {e!r}")
            # Sleep in short steps so Ctrl+C and Stop take effect promptly.
            while not self._stop and time.monotonic() - started < self.poll_interval:
                time.sleep(0.1)
