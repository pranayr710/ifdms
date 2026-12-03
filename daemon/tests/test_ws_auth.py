"""
The WebSocket on 127.0.0.1:8765 drives the daemon (exam mode, site blocking, page
text). These tests connect the way an attacker's web page, a stale client and the
real extension would, against a real server on a free port.
"""

import asyncio
import json

import pytest
import websockets
from websockets.exceptions import ConnectionClosed, InvalidStatusCode

from network import auth, ws_server
from network.ws_server import IPCServer

TOKEN = "t" * 64
EXT = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"


class Recorder:
    def __init__(self, server: IPCServer):
        self.calls = []
        server.on_exam_toggle(lambda enabled: self.calls.append(("exam", enabled)))
        server.on_mode_change(lambda mode, p=None: self.calls.append(("mode", mode)))
        server.on_browser_update(lambda bs: self.calls.append(("browser", bs.url)))


def run(scenario, **server_kwargs):
    """Start a server, run scenario(server, url, recorder), stop the server."""
    async def main():
        server = IPCServer(token=TOKEN, extension_ids=frozenset(), **server_kwargs)
        rec = Recorder(server)
        async with server.serve(port=0) as srv:
            port = srv.sockets[0].getsockname()[1]
            return await scenario(server, f"ws://127.0.0.1:{port}", rec)
    return asyncio.run(main())


async def closed_code(ws):
    with pytest.raises(ConnectionClosed) as e:
        for _ in range(5):
            await asyncio.wait_for(ws.recv(), 2)
    return e.value.rcvd.code if e.value.rcvd else None


def test_a_web_page_cannot_even_open_the_socket():
    async def scenario(server, url, rec):
        for origin in ("https://evil.example", "http://localhost:3000", "null", "file://"):
            with pytest.raises(InvalidStatusCode) as e:
                await websockets.connect(url, origin=origin)
            assert e.value.status_code == 403, origin
        return rec.calls
    assert run(scenario) == []


def test_a_command_without_the_handshake_is_refused_and_not_executed():
    async def scenario(server, url, rec):
        async with websockets.connect(url, origin=EXT) as ws:
            await ws.send(json.dumps({"type": "exam_mode_toggle", "payload": {"enabled": True}}))
            assert await closed_code(ws) == ws_server.CLOSE_AUTH_FAILED
        return rec.calls
    assert run(scenario) == []


def test_a_wrong_token_is_refused():
    async def scenario(server, url, rec):
        async with websockets.connect(url, origin=EXT) as ws:
            await ws.send(json.dumps({"type": "hello", "token": "x" * 64}))
            return await closed_code(ws)
    assert run(scenario) == ws_server.CLOSE_AUTH_FAILED


def test_silence_is_refused_after_the_handshake_timeout(monkeypatch):
    monkeypatch.setattr(ws_server, "HANDSHAKE_TIMEOUT_SEC", 0.2)

    async def scenario(server, url, rec):
        async with websockets.connect(url, origin=EXT) as ws:
            return await closed_code(ws)
    assert run(scenario) == ws_server.CLOSE_AUTH_FAILED


def test_the_right_token_is_welcomed_and_its_messages_are_dispatched():
    async def scenario(server, url, rec):
        async with websockets.connect(url, origin=EXT) as ws:
            await ws.send(json.dumps({"type": "hello", "token": TOKEN}))
            assert json.loads(await ws.recv())["type"] == "welcome"
            await ws.send(json.dumps({"type": "set_mode", "payload": {"mode": "Deep"}}))
            # Malformed: dropped without closing the connection
            await ws.send(json.dumps({"type": "set_mode", "payload": {"mode": "rm -rf"}}))
            await ws.send(json.dumps({"type": "exam_mode_toggle", "payload": {"enabled": "yes"}}))
            await ws.send("not json")
            await ws.send(json.dumps({"type": "exam_mode_toggle", "payload": {"enabled": True}}))
            for _ in range(50):
                if len(rec.calls) >= 2:
                    break
                await asyncio.sleep(0.02)
        return rec.calls
    assert run(scenario) == [("mode", "Deep"), ("exam", True)]


def test_a_local_program_without_an_origin_may_connect_with_the_token():
    async def scenario(server, url, rec):
        async with websockets.connect(url) as ws:   # no Origin header, like the HUD
            await ws.send(json.dumps({"type": "hello", "token": TOKEN}))
            return json.loads(await ws.recv())["type"]
    assert run(scenario) == "welcome"


def test_pinned_extension_ids_refuse_other_extensions():
    async def main():
        server = IPCServer(token=TOKEN, extension_ids=frozenset({"goodextension"}))
        async with server.serve(port=0) as srv:
            url = f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}"
            with pytest.raises(InvalidStatusCode):
                await websockets.connect(url, origin="chrome-extension://otherextension")
            async with websockets.connect(url, origin="chrome-extension://goodextension") as ws:
                await ws.send(json.dumps({"type": "hello", "token": TOKEN}))
                return json.loads(await ws.recv())["type"]
    assert asyncio.run(main()) == "welcome"


def test_pairing_hands_over_the_token_once():
    pairing = auth.Pairing()
    code = pairing.code

    async def scenario(server, url, rec):
        async with websockets.connect(url, origin=EXT) as ws:
            await ws.send(json.dumps({"type": "pair", "code": code}))
            reply = json.loads(await ws.recv())
        async with websockets.connect(url, origin=EXT) as ws:   # the same code again
            await ws.send(json.dumps({"type": "pair", "code": code}))
            second = await closed_code(ws)
        return reply, second
    reply, second = run(scenario, pairing=pairing)
    assert reply == {"type": "paired", "payload": {"token": TOKEN}}
    assert second == ws_server.CLOSE_AUTH_FAILED


def test_pairing_codes_rotate_after_five_wrong_guesses_and_on_expiry():
    now = [0.0]
    p = auth.Pairing(ttl_sec=60, clock=lambda: now[0])
    first = p.code
    wrong = "000000" if first != "000000" else "111111"
    for _ in range(auth.PAIRING_MAX_ATTEMPTS):
        assert not p.redeem(wrong)
    assert not p.redeem(first)          # the code a guesser was working on is gone

    second = p.code
    now[0] += 61
    assert not p.redeem(second)         # expired
    assert not p.redeem(123456)         # not even a string


def test_the_token_file_is_created_owner_only_and_reused(dayforge_home):
    t1 = auth.load_or_create_token()
    t2 = auth.load_or_create_token()
    assert t1 == t2 and len(t1) == 64
    mode = (dayforge_home / "token").stat().st_mode & 0o777
    assert mode == 0o600


@pytest.mark.parametrize("origin,ok", [
    (None, True),
    ("chrome-extension://abc", True),
    ("https://example.com", False),
    ("http://127.0.0.1:5000", False),
    ("null", False),
    ("chrome-extension-evil://abc", False),
])
def test_origin_rule(origin, ok):
    assert auth.origin_allowed(origin) is ok


@pytest.mark.parametrize("origin,ok", [
    ("http://localhost:5173", True),       # the planner's dev server
    ("http://127.0.0.1:4173", True),       # vite preview
    ("http://localhost:5174", False),
    ("https://localhost:5173.evil.example", False),
])
def test_planner_origin_rule(origin, ok):
    assert auth.origin_allowed(origin) is ok


def test_planner_must_still_authenticate_and_gets_stats_only_for_itself():
    async def scenario(server, url, rec):
        plans = []
        server.on_plan_update(plans.append)
        server.on_stats_request(lambda: {"focus_min": 12.5})
        app = "http://localhost:5173"
        async with websockets.connect(url, origin=app) as ws:            # no token
            await ws.send(json.dumps({"type": "stats_request", "payload": {}}))
            assert await closed_code(ws) == ws_server.CLOSE_AUTH_FAILED
        async with websockets.connect(url, origin=app) as ws, \
                websockets.connect(url, origin=EXT) as other:
            for sock in (ws, other):
                await sock.send(json.dumps({"type": "hello", "token": TOKEN}))
                assert json.loads(await sock.recv())["type"] == "welcome"
            await ws.send(json.dumps({"type": "plan_update", "payload": {
                "block_id": "b", "title": "DSA practice", "category": "dsa"}}))
            await ws.send(json.dumps({"type": "stats_request", "payload": {}}))
            reply = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert reply == {"type": "stats", "payload": {"focus_min": 12.5}}
            with pytest.raises(asyncio.TimeoutError):                    # not broadcast
                await asyncio.wait_for(other.recv(), 0.3)
        return plans
    assert run(scenario) == [{"block_id": "b", "title": "DSA practice", "category": "dsa"}]
