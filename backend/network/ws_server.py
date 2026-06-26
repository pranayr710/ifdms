"""
IPC WebSocket server — bridges backend daemon to Chrome extension and HUD.

Inbound message types (from extension / HUD):
  browser_update     — tab URL, title, tab count, switch rate
  tab_left           — time spent on previous tab
  page_content       — extracted page text for AI summarisation
  set_mode           — mode change from extension popup
  exam_mode_toggle   — exam lock toggle from extension popup
  user_action        — e.g. {"action": "dismiss_overlay"}
  reclaim_complete   — extension closed N distracting tabs
  extension_connected — handshake on connect

Outbound message types (to extension / HUD):
  state_update, trigger_intervention, nudge, badge_unlocked,
  loop_detected, burnout_warning, pomodoro_phase, mode_changed,
  sync_blocklist, set_exam_mode, reclaim_focus, request_page_content,
  trigger_grayscale, page_summary
"""

import asyncio
import json
import logging
import threading
import time

from websockets.server import serve
from core.models import BrowserState

logging.basicConfig(level=logging.WARNING)
log = logging.getLogger("ifdms.ws")


class IPCServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765):
        self.host    = host
        self.port    = port
        self.clients: set = set()
        self.loop:   asyncio.AbstractEventLoop | None = None

        # Live browser state — written from async thread, read from main loop
        self.browser_state = BrowserState()

        # Registered callbacks (set by main.py)
        self._cb_browser_update  = None
        self._cb_page_content    = None
        self._cb_mode_change     = None
        self._cb_exam_toggle     = None
        self._cb_user_action     = None   # ← was missing
        self._cb_reclaim_complete = None  # ← was missing

        # Pending sync-blocklist push (filled on connect)
        self._pending_blocklist: list[str] = []

    # ── Callback registration ─────────────────────────────────────────────────

    def on_browser_update(self, fn):   self._cb_browser_update   = fn
    def on_page_content(self, fn):     self._cb_page_content     = fn
    def on_mode_change(self, fn):      self._cb_mode_change      = fn
    def on_exam_toggle(self, fn):      self._cb_exam_toggle      = fn
    def on_user_action(self, fn):      self._cb_user_action      = fn    # ← was missing
    def on_reclaim_complete(self, fn): self._cb_reclaim_complete = fn    # ← was missing

    # ── WebSocket connection handler ──────────────────────────────────────────

    async def handle_client(self, websocket):
        self.clients.add(websocket)
        try:
            async for raw in websocket:
                try:
                    msg = json.loads(raw)
                    await self._dispatch(msg)
                except json.JSONDecodeError:
                    pass
                except Exception as e:
                    log.debug(f"Dispatch error: {e}", exc_info=True)
        except Exception:
            pass
        finally:
            self.clients.discard(websocket)

    # ── Message dispatcher ────────────────────────────────────────────────────

    async def _dispatch(self, msg: dict):
        t = msg.get("type", "")
        p = msg.get("payload", {})

        if t == "browser_update":
            # Update shared BrowserState — all fields now populated
            bs = self.browser_state
            bs.url                 = p.get("url",   "")
            bs.title               = p.get("title", "")
            bs.tab_id              = p.get("tab_id")
            bs.time_on_tab_sec     = float(p.get("time_on_tab_sec", 0))
            bs.idle                = bool(p.get("idle", False))
            bs.exam_mode           = bool(p.get("exam_mode", False))
            bs.tab_count           = int(p.get("tab_count", 0))           # ← was missing
            bs.context_switch_rate = float(p.get("context_switch_rate", 0.0))  # ← was missing
            bs.total_switches      = int(p.get("total_switches", 0))
            bs.last_updated        = time.time()
            if self._cb_browser_update:
                self._cb_browser_update(bs)

        elif t == "tab_left":
            # Build a throwaway BrowserState for the departed tab
            bs = BrowserState(
                url             = p.get("url", ""),
                title           = p.get("title", ""),
                time_on_tab_sec = float(p.get("time_spent_sec", 0)),
                last_updated    = time.time()
            )
            if self._cb_browser_update:
                self._cb_browser_update(bs)

        elif t == "page_content":
            if self._cb_page_content:
                self._cb_page_content(p)

        elif t == "set_mode":
            if self._cb_mode_change:
                self._cb_mode_change(p.get("mode", "Balanced"), p)

        elif t == "exam_mode_toggle":
            if self._cb_exam_toggle:
                self._cb_exam_toggle(bool(p.get("enabled", False)))

        elif t == "user_action":             # ← was missing
            if self._cb_user_action:
                self._cb_user_action(p)

        elif t == "reclaim_complete":
            if self._cb_reclaim_complete:
                self._cb_reclaim_complete(p)
            # Re-broadcast so the HUD widget also gets the closed-tab count
            await self._broadcast_async({"type": "reclaim_complete", "payload": p})

        elif t == "reclaim_focus" or t == "reclaim_focus_hud":
            # HUD or dashboard asked to reclaim — forward to all clients (extension handles it)
            await self._broadcast_async({"type": "reclaim_focus", "payload": {}})

        elif t == "extension_connected":
            log.warning(f"[IFDMS] Chrome extension connected (v{p.get('version','?')})")
            # Push current blocklist immediately so extension is in sync
            if self._pending_blocklist:
                await self._broadcast_async({
                    "type": "sync_blocklist",
                    "payload": {"domains": self._pending_blocklist}
                })

        elif t == "scroll_depth":
            pass   # Future: store scroll depth patterns

        elif t == "video_playing":
            pass   # Future: detect YouTube binge from content script

    # ── Broadcast ─────────────────────────────────────────────────────────────

    async def _broadcast_async(self, message: dict):
        if not self.clients:
            return
        payload      = json.dumps(message)
        disconnected = set()
        for client in self.clients:
            try:
                await client.send(payload)
            except Exception:
                disconnected.add(client)
        self.clients -= disconnected

    def broadcast_sync(self, message: dict):
        """Thread-safe broadcast from non-async code (main loop, session manager, etc.)."""
        if not self.loop or not self.loop.is_running():
            return
        try:
            asyncio.run_coroutine_threadsafe(
                self._broadcast_async(message), self.loop
            )
        except (RuntimeError, AttributeError):
            pass   # ← race-condition guard: loop may be closing

    # ── Server lifecycle ──────────────────────────────────────────────────────

    async def _start(self):
        self.loop = asyncio.get_running_loop()
        log.warning(f"[IFDMS] WebSocket IPC on ws://{self.host}:{self.port}")
        async with serve(self.handle_client, self.host, self.port):
            await asyncio.Future()   # run forever

    def run_in_thread(self):
        t = threading.Thread(target=lambda: asyncio.run(self._start()),
                             daemon=True, name="ifdms-ws")
        t.start()
        return t

    # ── Helpers ───────────────────────────────────────────────────────────────

    def set_pending_blocklist(self, domains: list[str]):
        """Called by main.py so new extension connections get the blocklist."""
        self._pending_blocklist = domains
