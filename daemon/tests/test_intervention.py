"""The ladder: notify, remind, warn, then close, and start over after a return to work."""

from core.intervention import InterventionEngine
from core import notifier as notifier_mod


def run(engine, label, seconds):
    tiers = []
    for _ in range(int(seconds / 2)):
        tiers.append(engine.evaluate(label, 2.0)[0])
    return tiers


def test_balanced_ladder_timings():
    e = InterventionEngine()
    e.set_threshold(120)
    tiers = run(e, "DISTRACTION", 200)
    first = {t: (tiers.index(t) + 1) * 2 for t in (1, 2, 3, 4)}
    assert first == {1: 18, 2: 42, 3: 72, 4: 120}
    assert tiers[-1] == 4                      # stays at 4 while still distracted


def test_countdown_reaches_zero_at_the_block():
    e = InterventionEngine()
    e.set_threshold(120)
    run(e, "DISTRACTION", 72)
    assert e.seconds_until_block() == 48


def test_returning_from_a_neutral_page_restarts_the_ladder():
    e = InterventionEngine()
    e.set_threshold(120)
    run(e, "DISTRACTION", 130)
    assert e.current_tier == 4
    run(e, "NEUTRAL", 8)                       # back to a neutral page, not study
    assert e.current_tier == 0
    assert run(e, "DISTRACTION", 4) == [0, 0]  # warnings start again from step 1


def test_window_title_never_becomes_powershell_code(monkeypatch):
    seen = {}

    def fake_run(args, env=None, **kw):
        seen["args"], seen["env"] = args, env
        return type("R", (), {"returncode": 0})()

    monkeypatch.setattr(notifier_mod.subprocess, "run", fake_run)
    evil = "'; Remove-Item C:\\ -Recurse; '"
    assert notifier_mod._windows_toast(evil, "msg", False)
    assert evil not in " ".join(seen["args"])          # not in the script text
    assert seen["env"]["DF_TITLE"] == evil              # only in the environment
