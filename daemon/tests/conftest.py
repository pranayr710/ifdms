import os
import sys
from pathlib import Path

import pytest

DAEMON = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DAEMON))


@pytest.fixture(autouse=True)
def dayforge_home(tmp_path, monkeypatch):
    """Keep the token file out of the real home directory."""
    monkeypatch.setenv("DAYFORGE_HOME", str(tmp_path / "home"))
    for var in ("DAYFORGE_EXTENSION_IDS", "DAYFORGE_REMOTE_AI", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path / "home"
