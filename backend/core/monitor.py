"""
OS Monitor — captures active window, process name, idle time, keyboard events.
Uses Win32 API directly (ctypes) for fast, accurate window/process detection
instead of iterating all processes on every tick.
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


# ── pynput for real idle / event tracking ─────────────────────────────────────

_PYNPUT_OK = False
try:
    from pynput import keyboard as _kb, mouse as _mouse
    _PYNPUT_OK = True
except Exception:
    pass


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
        self._last_input_time = time.time()
        self._kb_events       = 0
        self._mouse_events    = 0
        self._window_titles_cache: list = []
        self._titles_cache_age: float = 0.0

        if _PYNPUT_OK:
            _kb.Listener(on_press=self._on_key,    daemon=True).start()
            _mouse.Listener(
                on_move=self._on_mouse,
                on_click=self._on_mouse,
                daemon=True
            ).start()

    # ── Input listeners ───────────────────────────────────────────────────────

    def _on_key(self, *_):
        self._last_input_time = time.time()
        self._kb_events += 1

    def _on_mouse(self, *_):
        self._last_input_time = time.time()
        self._mouse_events += 1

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

        idle_sec        = time.time() - self._last_input_time
        kb_rate         = self._kb_events / self.poll_interval
        mouse_rate      = self._mouse_events / self.poll_interval
        self._kb_events = 0
        self._mouse_events = 0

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
            kb_events_sec  = kb_rate,
            mouse_delta    = mouse_rate,
            idle_time_sec  = idle_sec,
            audio_playing  = audio_on,
            bg_distraction = is_bg_distraction,
        )

    def run(self, callback):
        idle_mode = "on" if _PYNPUT_OK else "off (install pynput)"
        print(f"  OS Monitor: poll={self.poll_interval}s | idle={idle_mode} | Win32 window API active")
        while True:
            snapshot = self.capture_snapshot()
            callback(snapshot)
            time.sleep(self.poll_interval)
