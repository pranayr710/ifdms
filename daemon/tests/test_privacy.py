import sqlite3

import pytest

from core import ai_assistant
from data.db_manager import DBManager


@pytest.fixture
def db(tmp_path):
    return DBManager(db_path=str(tmp_path / "t.db"))


def _count(db, table):
    return db._conn().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _seed(db, age_days):
    c = db._conn()
    ts = f"DATETIME('now', '-{age_days} days')"
    c.execute(f"INSERT INTO sessions (start_time, mode) VALUES ({ts}, 'Deep')")
    c.execute(f"INSERT INTO activity_events (session_id, timestamp, url) VALUES (1, {ts}, 'https://a')")
    c.execute(f"INSERT INTO browser_events (session_id, timestamp, url) VALUES (1, {ts}, 'https://a')")
    c.execute(f"INSERT INTO page_summaries (url, summary, timestamp) VALUES ('https://a', 's', {ts})")
    c.execute(f"INSERT INTO timeline_events (timestamp, label) VALUES ({ts}, 'STUDY')")
    c.commit()


def test_retention_deletes_only_old_history(db):
    _seed(db, 40)
    _seed(db, 1)
    db.add_to_blocklist("example.com")
    removed = db.purge_older_than(30)
    assert removed == 5
    for table in ("sessions", "activity_events", "browser_events", "page_summaries", "timeline_events"):
        assert _count(db, table) == 1, table
    assert _count(db, "blocklist") == 1          # settings are not history


def test_delete_all_empties_history_and_keeps_settings(db, tmp_path):
    _seed(db, 1)
    db.add_to_blocklist("example.com")
    db.set_config("strict_mode", "1")
    assert db.delete_all_history() >= 5
    for table in DBManager.HISTORY_TABLES:
        assert _count(db, table) == 0, table
    assert _count(db, "blocklist") == 1
    # Nothing left in the file either: VACUUM rewrote it.
    for f in tmp_path.glob("t.db*"):              # the database and its WAL
        assert b"https://a" not in f.read_bytes(), f.name


class FakeAnthropic:
    class Anthropic:
        def __init__(self, api_key):
            self.api_key = api_key


def _assistant(monkeypatch, **env):
    monkeypatch.setattr(ai_assistant, "_ANTHROPIC_AVAILABLE", True)
    monkeypatch.setattr(ai_assistant, "_anthropic_lib", FakeAnthropic, raising=False)
    monkeypatch.setattr(ai_assistant.AIAssistant, "_check_ollama", lambda self: False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return ai_assistant.AIAssistant()


def test_an_api_key_alone_does_not_send_anything_remote(monkeypatch):
    a = _assistant(monkeypatch, ANTHROPIC_API_KEY="sk-test")
    assert a.backend_name == "extractive"


def test_remote_model_needs_the_explicit_opt_in(monkeypatch):
    a = _assistant(monkeypatch, ANTHROPIC_API_KEY="sk-test", DAYFORGE_REMOTE_AI="1")
    assert a.backend_name == "claude"
