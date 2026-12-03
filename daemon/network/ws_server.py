"""
IPC WebSocket server — bridges the daemon to the Chrome extension and the HUD.

Every connection must authenticate before anything else (see network/auth.py):
  1. The HTTP upgrade is refused (403) if its Origin is a web page.
  2. The first message must be {"type": "hello", "token": ...} or, for the
     extension's one-time pairing, {"type": "pair", "code": "123456"}. Anything
     else, a wrong token, or silence for 5 s closes the connection (4001).
  3. After that, each message is validated against network/protocol.py.
Message reference: docs/protocol.md.
"""

import asyncio
import http
import json
import logging
import threading
import time

from websockets.server import serve
from core.models import BrowserState
from network import auth, protocol

HANDSHAKE_TIMEOUT_SEC = 5
CLOSE_AUTH_FAILED = 4001

logging.basicConfig(level=logging.WARNING)
log = logging.getLogger("dayforge.ws")


class IPCServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765, token: str | None = None,
                 pairing: "auth.Pairing | None" = None,
                 extension_ids: frozenset[str] | None = None):
        self.host    = host
        self.port    = port
        self.clients: set = set()
        self.loop:   asyncio.AbstractEventLoop | None = None
        self.token   = token or auth.load_or_create_token()
        self.pairing = pairing or auth.Pairing()
        self.extension_ids = (auth.configured_extension_ids()
                              if extension_ids is None else extension_ids)
        self.app_origins = auth.configured_app_origins()

        # Live browser state — written from async thread, read from main loop
        self.browser_state = BrowserState()

        # Registered callbacks (set by main.py)
        self._cb_browser_update  = None
        self._cb_page_content    = None
        self._cb_mode_change     = None
        self._cb_exam_toggle     = None
        self._cb_user_action     = None   # ← was missing
        self._cb_reclaim_complete = None  # ← was missing
        self._cb_plan_update     = None   # DayForge planner: current block
        self._cb_focus_timer     = None   # DayForge planner: focus timer
        self._cb_stats_request   = None   # returns the planner stats dict

        # Pending sync-blocklist push (filled on connect)
        self._pending_blocklist: list[str] = []

    # ── Callback registration ─────────────────────────────────────────────────

    def on_browser_update(self, fn):   self._cb_browser_update   = fn
    def on_page_content(self, fn):     self._cb_page_content     = fn
    def on_mode_change(self, fn):      self._cb_mode_change      = fn
    def on_exam_toggle(self, fn):      self._cb_exam_toggle      = fn
    def on_user_action(self, fn):      self._cb_user_action      = fn    # ← was missing
    def on_reclaim_complete(self, fn): self._cb_reclaim_complete = fn    # ← was missing
    def on_plan_update(self, fn):      self._cb_plan_update      = fn
    def on_focus_timer(self, fn):      self._cb_focus_timer      = fn
    def on_stats_request(self, fn):    self._cb_stats_request    = fn

    # ── WebSocket connection handler ──────────────────────────────────────────

    async def check_origin(self, path, request_headers):
        """Runs before the upgrade: a web page's Origin gets HTTP 403 and no socket."""
        origin = request_headers.get("Origin")
        if not auth.origin_allowed(origin, self.extension_ids, self.app_origins):
            log.warning(f"[ws] refused connection from origin {origin!r}")
            return http.HTTPStatus.FORBIDDEN, [], b"origin not allowed\n"
        return None

    async def _authenticate(self, websocket) -> bool:
        try:
            hello = json.loads(await asyncio.wait_for(websocket.recv(), HANDSHAKE_TIMEOUT_SEC))
        except Exception:
            return False
        if not isinstance(hello, dict):
            return False
        if hello.get("type") == "hello" and auth.token_matches(hello.get("token"), self.token):
            await websocket.send(json.dumps({"type": "welcome", "payload": {}}))
            return True
        if hello.get("type") == "pair" and self.pairing.redeem(hello.get("code")):
            log.warning("[ws] a client paired with the pairing code")
            await websocket.send(json.dumps({"type": "paired", "payload": {"token": self.token}}))
            return True
        return False

    async def handle_client(self, websocket):
        if not await self._authenticate(websocket):
            await websocket.close(code=CLOSE_AUTH_FAILED, reason="authentication required")
            return
        self.clients.add(websocket)
        try:
            async for raw in websocket:
                try:
                    checked = protocol.validate(json.loads(raw))
                    if checked is None:
                        log.debug("[ws] dropped a malformed or unknown message")
                        continue
                    if checked[0] == "stats_request":
                        # Answered to the asker only: it is today's history
                        stats = self._cb_stats_request() if self._cb_stats_request else {}
                        await websocket.send(json.dumps({"type": "stats", "payload": stats}))
                        continue
                    await self._dispatch({"type": checked[0], "payload": checked[1]})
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

        elif t == "plan_update":
            if self._cb_plan_update:
                self._cb_plan_update(p)

        elif t == "focus_timer":
            if self._cb_focus_timer:
                self._cb_focus_timer(p)

        elif t == "extension_connected":
            log.warning(f"[ws] extension connected (v{p.get('version','?')})")
            # Push current blocklist immediately so extension is in sync
            if self._pending_blocklist:
                await self._broadcast_async({
                    "type": "sync_blocklist",
                    "payload": {"domains": self._pending_blocklist}
                })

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
        log.warning(f"[ws] listening on ws://{self.host}:{self.port}")
        async with self.serve():
            await asyncio.Future()   # run forever

    def serve(self, port: int | None = None):
        """The listening server, with the origin check and message size limit (tests use port 0)."""
        return serve(self.handle_client, self.host, self.port if port is None else port,
                     process_request=self.check_origin,
                     max_size=protocol.MAX_MESSAGE_BYTES)

    def run_in_thread(self):
        t = threading.Thread(target=lambda: asyncio.run(self._start()),
                             daemon=True, name="ifdms-ws")
        t.start()
        return t

    # ── Helpers ───────────────────────────────────────────────────────────────

    def set_pending_blocklist(self, domains: list[str]):
        """Called by main.py so new extension connections get the blocklist."""
        self._pending_blocklist = domains
