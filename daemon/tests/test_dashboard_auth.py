"""
The dashboard API on 127.0.0.1:5000 can switch on hosts-file blocking, edit the
blocklist and return browsing history. A web page must not be able to call it.
"""

import pytest

from dashboard import app as dash
from network.auth import Pairing

TOKEN = "k" * 64
GOOD = {"X-DayForge-Token": TOKEN}


class FakeDB:
    def __init__(self):
        self.config = {}
        self.deleted = 0

    def get_config(self, key, default=None):
        return self.config.get(key, default)

    def set_config(self, key, value):
        self.config[key] = value

    def get_recent_sessions(self):
        return [{"id": 1, "mode": "Deep"}]

    def delete_all_history(self):
        self.deleted += 1
        return 42


@pytest.fixture
def client():
    db = FakeDB()
    dash.inject(db, token=TOKEN, pairing=Pairing())
    dash.app.config["TESTING"] = True
    with dash.app.test_client() as c:
        c.db = db
        yield c


def test_api_without_the_token_is_refused(client):
    assert client.get("/api/sessions").status_code == 401
    r = client.post("/api/strict_mode", json={"enabled": True})
    assert r.status_code == 401
    assert client.db.config == {}            # nothing was switched on


def test_a_simple_cross_site_form_post_is_refused(client):
    # The classic CSRF shape: text/plain body, no custom header, from another site.
    r = client.post("/api/strict_mode", data='{"enabled": true}',
                    headers={"Content-Type": "text/plain", "Origin": "https://evil.example"})
    assert r.status_code == 401
    assert client.db.config == {}


def test_api_with_the_token_works(client):
    r = client.get("/api/sessions", headers=GOOD)
    assert r.status_code == 200 and r.get_json() == [{"id": 1, "mode": "Deep"}]


def test_no_cors_headers_are_sent(client):
    r = client.get("/api/sessions", headers={**GOOD, "Origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in r.headers


def test_dns_rebinding_is_refused_by_host(client):
    for path in ("/", "/api/sessions"):
        r = client.get(path, headers={**GOOD, "Host": "evil.example:5000"})
        assert r.status_code == 403, path


@pytest.mark.parametrize("host", ["127.0.0.1:5000", "localhost:5000", "[::1]:5000"])
def test_loopback_hosts_are_accepted(client, host):
    assert client.get("/api/sessions", headers={**GOOD, "Host": host}).status_code == 200


def test_the_page_carries_the_token_and_cannot_be_framed(client):
    r = client.get("/")
    assert r.status_code == 200
    assert f'content="{TOKEN}"'.encode() in r.data
    assert r.headers["X-Frame-Options"] == "DENY"


def test_pairing_code_needs_the_token(client):
    assert client.get("/api/pairing_code").status_code == 401
    code = client.get("/api/pairing_code", headers=GOOD).get_json()["code"]
    assert len(code) == 6 and code.isdigit()


def test_delete_all_needs_explicit_confirmation(client):
    assert client.post("/api/data/delete_all", json={}, headers=GOOD).status_code == 400
    assert client.db.deleted == 0
    r = client.post("/api/data/delete_all", json={"confirm": "delete"}, headers=GOOD)
    assert r.get_json() == {"ok": True, "rows_deleted": 42}
    assert client.db.deleted == 1


def test_stop_button_needs_the_token_and_calls_shutdown():
    calls = []
    dash.inject(FakeDB(), token=TOKEN, pairing=Pairing(), on_shutdown=calls.append)
    dash.app.config["TESTING"] = True
    with dash.app.test_client() as c:
        assert c.post("/api/shutdown").status_code == 401
        assert calls == []
        r = c.post("/api/shutdown", headers=GOOD)
        assert r.status_code == 200 and r.get_json() == {"stopping": True}
        assert calls == ["dashboard"]
