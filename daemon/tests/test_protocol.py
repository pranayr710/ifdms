import re
from pathlib import Path

import pytest

from network import protocol
from network.protocol import validate

DOC = Path(__file__).resolve().parents[2] / "docs" / "protocol.md"


@pytest.mark.parametrize("msg,expected", [
    ({"type": "set_mode", "payload": {"mode": "Deep"}}, ("set_mode", {"mode": "Deep"})),
    ({"type": "browser_update", "payload": {"url": "https://a", "tab_id": None, "idle": False}},
     ("browser_update", {"url": "https://a", "tab_id": None, "idle": False})),
    ({"type": "reclaim_focus"}, ("reclaim_focus", {})),
    ({"type": "page_content", "payload": {"url": "https://a", "text": "x" * 3000}},
     ("page_content", {"url": "https://a", "text": "x" * 3000})),
])
def test_well_formed_messages_pass(msg, expected):
    assert validate(msg) == expected


@pytest.mark.parametrize("msg", [
    None, [], "set_mode", {"payload": {}},
    {"type": "nope", "payload": {}},                                    # unknown type
    {"type": "hello", "token": "x"},                                    # handshake only, never dispatched
    {"type": "set_mode", "payload": {"mode": "Hacker"}},                 # not a mode
    {"type": "set_mode", "payload": {}},                                 # required field
    {"type": "set_mode", "payload": "Deep"},                             # payload not an object
    {"type": "exam_mode_toggle", "payload": {"enabled": 1}},             # int is not a bool
    {"type": "reclaim_complete", "payload": {"closed": True}},           # bool is not a count
    {"type": "page_content", "payload": {"url": "u", "text": "x" * 3001}},  # too long
    {"type": "browser_update", "payload": {"time_on_tab_sec": -1}},
    {"type": "user_action", "payload": {"action": "shutdown"}},
])
def test_malformed_messages_are_dropped(msg):
    assert validate(msg) is None


def test_extra_fields_are_stripped():
    assert validate({"type": "set_mode", "payload": {"mode": "Deep", "evil": 1}}) == \
        ("set_mode", {"mode": "Deep"})


def test_docs_list_every_message_type():
    doc = DOC.read_text(encoding="utf-8")
    documented = set(re.findall(r"^### `(\w+)`", doc, flags=re.M))
    code = set(protocol.INBOUND) | set(protocol.OUTBOUND) | {"hello", "pair"}
    assert documented == code, (sorted(code - documented), sorted(documented - code))
