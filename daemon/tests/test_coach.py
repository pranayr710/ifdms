"""Weekly report and coach suggestions from measured focus."""

from datetime import date, datetime, timedelta

from core.coach import suggestions, weekly_report
from core.classifier import IntentClassifier
from core.plan_link import PlanLink
from data.db_manager import DBManager

TODAY = "2026-12-03"


def row(day_offset, hour, title, category, f=0, n=0, d=0):
    day = (date.fromisoformat(TODAY) - timedelta(days=day_offset)).isoformat()
    return {"date": day, "hour": hour, "title": title, "category": category,
            "focus_sec": f * 60, "neutral_sec": n * 60, "distraction_sec": d * 60}


def test_site_eating_dsa_blocks_gets_a_block_action():
    out = suggestions([], [{"category": "dsa", "site": "youtube.com", "seconds": 95 * 60}])
    assert out[0]["action"] == {"type": "block_site", "category": "dsa", "domain": "youtube.com"}
    assert "95 min" in out[0]["text"] and "DSA" in out[0]["text"]


def test_small_or_break_time_is_not_nagged_about():
    assert suggestions([], [{"category": "dsa", "site": "youtube.com", "seconds": 10 * 60},
                            {"category": "break", "site": "youtube.com", "seconds": 300 * 60}]) == []


def test_weak_block_points_to_good_hours():
    rows = [row(i, 22, "DSA practice", "dsa", f=10, d=40) for i in range(4)]       # 20% at 22:00
    rows += [row(i, 9, "OS reading", "class", f=50, n=5) for i in range(4)]         # 91% at 9:00
    texts = [s["text"] for s in suggestions(rows, [])]
    assert any("DSA practice" in t and "20% focused over 4 days" in t and "9:00" in t for t in texts)


def test_one_bad_day_is_not_enough():
    rows = [row(0, 22, "DSA practice", "dsa", f=5, d=55)]
    assert not any(s["kind"] == "weak_block" for s in suggestions(rows, []))


def test_time_of_day_split():
    rows = [row(i, 9, "Graphs", "dsa", f=50, n=10) for i in range(2)]
    rows += [row(i, 23, "Graphs", "dsa", f=10, d=30) for i in range(2)]
    texts = [s["text"] for s in suggestions(rows, [])]
    assert any("goes well at 9:00" in t and "not at 23:00" in t for t in texts)


def test_weekly_report_days_categories_and_hours():
    rows = [row(0, 9, "DSA practice", "dsa", f=45, d=15), row(1, 21, "Unplanned", "", n=30, d=30)]
    rep = weekly_report(rows, rows, TODAY)
    assert [d["date"] for d in rep["days"]][-1] == TODAY and len(rep["days"]) == 7
    assert rep["days"][-1]["focus_min"] == 45
    dsa = next(c for c in rep["categories"] if c["category"] == "dsa")
    assert dsa["focus_pct"] == 75 and dsa["label"] == "DSA"
    assert rep["best_hours"][0]["hour"] == 9 and rep["worst_hours"][0]["hour"] == 21


def test_db_books_per_hour_and_site(tmp_path):
    db = DBManager(str(tmp_path / "t.db"))
    at = datetime(2026, 12, 3, 9, 30)
    db.add_plan_focus("DSA practice", "dsa", "focus", 120, now=at)
    db.add_plan_focus("DSA practice", "dsa", "distraction", 60, site="youtube.com", now=at)
    assert db.plan_distraction_rows(7, TODAY) == [{"category": "dsa", "site": "youtube.com", "seconds": 60.0}]
    s = db.get_planner_stats(TODAY)
    assert s["blocks"][0]["focus_min"] == 2.0 and s["week"]["focus_min"] == 2.0
    assert db.get_block_summary("DSA practice", TODAY)["distraction_min"] == 1.0


def test_block_rules_and_ended_block():
    pl = PlanLink()
    pl.update_plan({"block_id": "a", "title": "Lecture", "category": "class",
                    "allow_sites": "https://www.YouTube.com/watch, nptel.ac.in",
                    "block_sites": "instagram.com,  not a domain"})
    assert pl.rules() == (("instagram.com",), ("youtube.com", "nptel.ac.in"))
    ended = pl.update_plan({"block_id": "b", "title": "DSA practice", "category": "dsa"})
    assert ended.title == "Lecture" and pl.rules() == ((), ())


def test_allowed_site_counts_as_work():
    import time
    from core.models import ActivitySnapshot, BrowserState
    c = IntentClassifier()
    snap = ActivitySnapshot(time.time(), "Funny cats - YouTube - Google Chrome", "chrome.exe",
                            None, 0, 0, 0, False)
    tab = BrowserState(url="https://www.youtube.com/watch?v=1", last_updated=time.time())
    assert c.classify(snap, tab) == "DISTRACTION"
    c.set_allowed(["youtube.com"])
    assert c.classify(snap, tab) == "STUDY"
    assert c.classify(snap) == "STUDY"                 # by title, without the extension
