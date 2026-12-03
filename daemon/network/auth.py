"""
Who may talk to the daemon.

The daemon listens on 127.0.0.1, but that does not make it private: any web page
the user opens can open a WebSocket to ws://127.0.0.1:8765 (browsers do not apply
the same-origin policy to WebSockets) or POST to http://127.0.0.1:5000. So every
client must prove it was set up by the user:

* A random token, created on first run in ~/.dayforge/token (owner-only).
  Local programs (the desktop HUD) read it from that file.
* The browser extension cannot read files, so it is paired once: the daemon
  prints a 6-digit code, the user types it into the extension popup, and the
  daemon answers with the token, which the extension keeps.
* WebSocket connections from web pages are refused by Origin before any message
  is read; the dashboard API refuses requests without the token and requests
  whose Host header is not the loopback address (DNS rebinding).
"""

from __future__ import annotations

import hmac
import os
import secrets
import stat
import threading
import time
from pathlib import Path

PAIRING_TTL_SEC = 10 * 60
PAIRING_MAX_ATTEMPTS = 5


def data_dir() -> Path:
    """Where the daemon keeps its token; DAYFORGE_HOME overrides (tests use it)."""
    d = Path(os.environ.get("DAYFORGE_HOME") or Path.home() / ".dayforge")
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def load_or_create_token(path: Path | None = None) -> str:
    path = path or data_dir() / "token"
    try:
        token = path.read_text(encoding="ascii").strip()
        if len(token) >= 32:
            return token
    except FileNotFoundError:
        pass
    token = secrets.token_hex(32)
    # Create with owner-only permissions from the start, not chmod after writing.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(token)
    return token


def token_matches(given: object, token: str) -> bool:
    return isinstance(given, str) and hmac.compare_digest(given.encode(), token.encode())


# The DayForge planner (app/) is a web page, so it is let in by exact origin:
# the Vite dev server and `vite preview` on this machine, plus any origin listed
# in DAYFORGE_APP_ORIGINS (where you host the built app). Like the extension, it
# must still pair or present the token.
DEFAULT_APP_ORIGINS = frozenset({
    "http://localhost:5173", "http://127.0.0.1:5173",
    "http://localhost:4173", "http://127.0.0.1:4173",
})


def configured_app_origins() -> frozenset[str]:
    raw = os.environ.get("DAYFORGE_APP_ORIGINS", "")
    return DEFAULT_APP_ORIGINS | {x.strip().rstrip("/") for x in raw.split(",") if x.strip()}


def origin_allowed(origin: str | None, extension_ids: frozenset[str] = frozenset(),
                   app_origins: frozenset[str] = DEFAULT_APP_ORIGINS) -> bool:
    """
    No Origin header: a local program (the HUD, a script), not a web page. Browsers
    always send Origin on WebSocket handshakes, so a page cannot omit it.
    chrome-extension://…: the extension. If DAYFORGE_EXTENSION_IDS is set, only
    those IDs; otherwise any extension, which still has to pair or know the token.
    The DayForge planner's own origins (exact match).
    Anything else (http://, https://, null, file://) is a web page: refused.
    """
    if origin is None:
        return True
    if origin.rstrip("/") in app_origins:
        return True
    prefix = "chrome-extension://"
    if not origin.startswith(prefix):
        return False
    ext_id = origin[len(prefix):].rstrip("/")
    return not extension_ids or ext_id in extension_ids


def configured_extension_ids() -> frozenset[str]:
    raw = os.environ.get("DAYFORGE_EXTENSION_IDS", "")
    return frozenset(x.strip() for x in raw.split(",") if x.strip())


class Pairing:
    """A single-use 6-digit code that buys the token. Rotates after use, expiry or 5 misses."""

    def __init__(self, ttl_sec: float = PAIRING_TTL_SEC, clock=time.monotonic):
        self._ttl = ttl_sec
        self._clock = clock
        self._lock = threading.Lock()
        self.rotate()

    def rotate(self) -> str:
        with self._lock:
            self._rotate_locked()
            return self._code

    @property
    def code(self) -> str:
        """The current code (shown on the dashboard), replaced once it expires."""
        with self._lock:
            if self._clock() - self._issued > self._ttl:
                self._rotate_locked()
            return self._code

    def redeem(self, given: object) -> bool:
        with self._lock:
            expired = self._clock() - self._issued > self._ttl
            ok = (not expired and isinstance(given, str)
                  and hmac.compare_digest(given.encode(), self._code.encode()))
            if ok:
                self._rotate_locked()
                return True
            self._misses += 1
            if expired or self._misses >= PAIRING_MAX_ATTEMPTS:
                # A guesser gets 5 tries at one code out of a million, then a new code.
                self._rotate_locked()
            return False

    def _rotate_locked(self):
        self._code = f"{secrets.randbelow(10**6):06d}"
        self._issued = self._clock()
        self._misses = 0
