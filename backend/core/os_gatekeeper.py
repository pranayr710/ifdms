"""
OS Gatekeeper — the real enforcement layer that makes IFDMS a true system gatekeeper.

Actions it can take:
  • Tier 3 — grayscale the foreground window (via extension)
  • Tier 4 — MINIMIZE the foreground window immediately (Win32)
  • Exam mode — suspend / minimize distracting processes proactively
  • Process watchdog — in Exam mode, repeatedly closes blacklisted windows

This runs on Windows using only ctypes (stdlib) — no extra dependencies.
"""

import ctypes
import os
import threading
import time
import psutil
from typing import Optional

_user32   = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
_ntdll    = ctypes.windll.ntdll

SW_MINIMIZE  = 6
SW_RESTORE   = 9
WM_CLOSE     = 0x0010          # standard Windows close message
PROCESS_SUSPEND_RESUME = 0x0800
PROCESS_TERMINATE      = 0x0001

# Browser process names — for these we use Ctrl+W (close tab) not WM_CLOSE (close window)
_BROWSER_PROCS = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe"}

# Keywords that mark a YouTube/browser window as EDUCATIONAL — never blocked
_STUDY_TITLE_KW = [
    "tutorial", "lecture", "course", "explained", "deep dive",
    "programming", "python", "java", "javascript", "typescript",
    "react", "angular", "nodejs", "golang", "rust", "machine learning",
    "sql", "database", "bootcamp", "workshop", "masterclass",
    "algorithm", "data structure", "stanford", "mit", "nptel",
    "freecodecamp", "leetcode", "step by step", "for beginners",
    "full course", "interview prep", "computer science",
    "web development", "software engineering", "coding",
]

# Keywords that mark a window as study/focus MUSIC — never blocked
_MUSIC_TITLE_KW = [
    "lofi", "lo-fi", "study music", "focus music", "chill beats",
    "ambient", "instrumental", "piano", "relaxing music",
    "background music", "coding music", "concentration music",
    "meditation", "white noise", "rain sounds", "cafe music",
    "chillhop", "synthwave", "jazz", "classical",
]

# Apps that should be blocked in Exam / Hard-Block mode
DISTRACTION_PROCESSES = {
    "steam.exe",
    "epicgameslauncher.exe",
    "leagueclient.exe",
    "valorant.exe",
    "twitch.exe",
    "obs64.exe",
    "obs32.exe",
}

# Distracting window title fragments for minimisation
DISTRACTION_TITLE_KW = [
    "instagram", "tiktok", "reddit", "twitter", "x.com",
    "facebook", "youtube", "snapchat", "twitch",
    "9gag", "discord", "steam", "netflix", "prime video",
    "hotstar", "disneyplus", "hulu",
]


class OSGatekeeper:
    def __init__(self):
        self._exam_watchdog_thread: Optional[threading.Thread] = None
        self._watchdog_stop        = threading.Event()
        self._exam_active          = False
        self._custom_blocklist_procs: set[str] = set()

        # Track minimised HWNDs so we can restore on unlock
        self._minimised_by_us: list[int] = []

        # Dynamic keywords derived from user's blocklist (e.g. "youtube" from "youtube.com")
        self._blocklist_kw: list[str] = []

    def update_blocklist_keywords(self, domains: list):
        """Sync the gatekeeper's keyword list from the active blocklist.
        Called every 60s and at startup so title-based blocking stays current.
        e.g. ["youtube.com", "reddit.com"] → ["youtube", "reddit"]
        """
        self._blocklist_kw = [d.split('.')[0].lower() for d in domains if d]

    def _effective_title_kw(self) -> list:
        """Merge static distraction keywords with dynamic blocklist keywords."""
        return DISTRACTION_TITLE_KW + [k for k in self._blocklist_kw
                                        if k not in DISTRACTION_TITLE_KW]

    def _is_educational(self, title: str) -> bool:
        """Return True if the window title indicates educational or study-music content.
        These windows are NEVER blocked, even if the domain is in the blocklist.
        """
        t = title.lower()
        return (any(k in t for k in _STUDY_TITLE_KW) or
                any(k in t for k in _MUSIC_TITLE_KW))

    def _get_hwnd_proc_name(self, hwnd: int) -> str:
        """Return the process name for a window handle (lowercase)."""
        pid = ctypes.c_ulong(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            return psutil.Process(pid.value).name().lower()
        except Exception:
            return ""

    def _close_tab_ctrl_w(self, hwnd: int):
        """Close ONLY the active tab in a browser window using Ctrl+W.
        Does NOT close the entire window — other tabs are preserved.
        """
        _user32.ShowWindow(hwnd, SW_RESTORE)      # un-minimize if needed
        _user32.SetForegroundWindow(hwnd)          # bring to focus
        time.sleep(0.15)                           # wait for focus handoff
        KEYEVENTF_KEYUP = 0x0002
        _user32.keybd_event(0x11, 0, 0, 0)         # Ctrl ↓
        _user32.keybd_event(0x57, 0, 0, 0)         # W ↓
        _user32.keybd_event(0x57, 0, KEYEVENTF_KEYUP, 0)   # W ↑
        _user32.keybd_event(0x11, 0, KEYEVENTF_KEYUP, 0)   # Ctrl ↑

    # ── Tier 4: Hard Block — minimize foreground window ───────────────────────

    def hard_block_action(self):
        """Minimize the currently focused distracting window immediately."""
        hwnd = _user32.GetForegroundWindow()
        if hwnd:
            self._minimised_by_us.append(hwnd)
            _user32.ShowWindow(hwnd, SW_MINIMIZE)
            # Also try to minimize any visible window with distraction keywords
            self._minimize_distraction_windows()

    def _minimize_distraction_windows(self):
        """Minimize all visible windows that match distraction keywords.
        Spares educational YouTube and study music windows.
        Used for automatic (non-user-triggered) enforcement.
        """
        kw = self._effective_title_kw()
        def _cb(hwnd, _):
            if _user32.IsWindowVisible(hwnd):
                length = _user32.GetWindowTextLengthW(hwnd)
                if length:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    _user32.GetWindowTextW(hwnd, buf, length + 1)
                    title = buf.value
                    if any(k in title.lower() for k in kw) and not self._is_educational(title):
                        _user32.ShowWindow(hwnd, SW_MINIMIZE)
            return True
        EnumCB = ctypes.WINFUNCTYPE(
            ctypes.c_bool, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)
        )
        _user32.EnumWindows(EnumCB(_cb), 0)

    def reclaim_focus_smart(self):
        """Smart reclaim — closes only the DISTRACTING TAB, not all of Chrome.

        Rules:
        • Educational YouTube (tutorials, lectures) → SPARED
        • Study/focus music (lofi, ambient) → SPARED
        • Browser window showing distraction → Ctrl+W (closes the active tab only)
        • Non-browser distraction window (games, apps) → WM_CLOSE
        """
        kw = self._effective_title_kw()

        def _cb(hwnd, _):
            if not _user32.IsWindowVisible(hwnd):
                return True
            length = _user32.GetWindowTextLengthW(hwnd)
            if not length:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            _user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value

            # Skip windows that don't match any distraction keyword
            if not any(k in title.lower() for k in kw):
                return True
            # Always spare educational content and study music
            if self._is_educational(title):
                return True

            proc_name = self._get_hwnd_proc_name(hwnd)
            if proc_name in _BROWSER_PROCS:
                # Close ONLY the active tab — preserves all other tabs in this window
                self._close_tab_ctrl_w(hwnd)
            else:
                # Non-browser distraction (e.g. Steam, game launcher) — close the whole thing
                _user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            return True

        EnumCB = ctypes.WINFUNCTYPE(
            ctypes.c_bool, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)
        )
        _user32.EnumWindows(EnumCB(_cb), 0)

    def close_distraction_windows(self):
        """Backwards-compatible alias — now delegates to reclaim_focus_smart."""
        self.reclaim_focus_smart()

    # ── User app blocklist (always-on, not just Exam mode) ─────────────────────

    def enforce_app_blocklist(self, app_names: set) -> list:
        """Terminate any running process whose name is in the user's app
        blocklist (e.g. steam.exe, valorant.exe).  Returns names closed.
        Cold-Turkey-style: the app simply won't stay open while blocked.
        """
        closed = []
        if not app_names:
            return closed
        own_pid = os.getpid()
        for proc in psutil.process_iter(["name", "pid"]):
            try:
                if proc.info["pid"] == own_pid:
                    continue
                name = (proc.info["name"] or "").lower()
                if name in app_names:
                    proc.terminate()
                    closed.append(name)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        return closed

    def restore_windows(self):
        """Restore windows we minimised (called when user unlocks overlay)."""
        for hwnd in self._minimised_by_us:
            try:
                _user32.ShowWindow(hwnd, SW_RESTORE)
            except Exception:
                pass
        self._minimised_by_us.clear()

    # ── Process suspension (Exam mode / configurable) ─────────────────────────

    def suspend_process(self, pid: int) -> bool:
        """Suspend a process using NtSuspendProcess."""
        try:
            handle = _kernel32.OpenProcess(PROCESS_SUSPEND_RESUME, False, pid)
            if not handle:
                return False
            _ntdll.NtSuspendProcess(handle)
            _kernel32.CloseHandle(handle)
            return True
        except Exception:
            return False

    def resume_process(self, pid: int) -> bool:
        try:
            handle = _kernel32.OpenProcess(PROCESS_SUSPEND_RESUME, False, pid)
            if not handle:
                return False
            _ntdll.NtResumeProcess(handle)
            _kernel32.CloseHandle(handle)
            return True
        except Exception:
            return False

    # ── Exam mode watchdog ────────────────────────────────────────────────────

    def start_exam_watchdog(self, extra_blocked_procs: Optional[set] = None):
        """
        Starts a background thread that, every 3 seconds, checks for running
        distracting processes and minimizes / suspends them.
        """
        if self._exam_active:
            return
        self._exam_active = True
        self._watchdog_stop.clear()
        self._custom_blocklist_procs = extra_blocked_procs or set()
        self._exam_watchdog_thread = threading.Thread(
            target=self._watchdog_loop, daemon=True, name="ifdms-gatekeeper"
        )
        self._exam_watchdog_thread.start()
        print("  [Gatekeeper] Exam watchdog ACTIVE — enforcing process blocklist")

    def stop_exam_watchdog(self):
        self._watchdog_stop.set()
        if self._exam_watchdog_thread and self._exam_watchdog_thread.is_alive():
            self._exam_watchdog_thread.join(timeout=3.0)
        self._exam_active = False
        print("  [Gatekeeper] Exam watchdog stopped")

    def _watchdog_loop(self):
        blocked = DISTRACTION_PROCESSES | self._custom_blocklist_procs
        while not self._watchdog_stop.is_set():
            try:
                for proc in psutil.process_iter(["name", "pid", "status"]):
                    try:
                        name = proc.info["name"].lower()
                        if name in blocked and proc.info["status"] != psutil.STATUS_STOPPED:
                            self.suspend_process(proc.info["pid"])
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                # Also minimize visible distraction windows
                self._minimize_distraction_windows()
            except Exception:
                pass
            self._watchdog_stop.wait(timeout=3.0)

    # ── Dynamic process blocklist ─────────────────────────────────────────────

    def add_process_block(self, proc_name: str):
        name = proc_name.lower()
        if not name.endswith(".exe"):
            name += ".exe"
        self._custom_blocklist_procs.add(name)

    def remove_process_block(self, proc_name: str):
        name = proc_name.lower()
        if not name.endswith(".exe"):
            name += ".exe"
        self._custom_blocklist_procs.discard(name)

    # ── Status ────────────────────────────────────────────────────────────────

    @property
    def is_active(self) -> bool:
        return self._exam_active
