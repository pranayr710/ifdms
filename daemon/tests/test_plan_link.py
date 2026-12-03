"""The planner link: the timetable picks the mode, the user can overrule it,
and focus is booked against the planned block."""

import pytest

from core.plan_link import PLAN_STALE_SEC, PlanLink


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def link():
    c = Clock()
    pl = PlanLink(clock=c)
    pl.c = c
    return pl


def dsa(**kw):
    return {"block_id": "2026-12-03/dsa", "title": "DSA practice", "category": "dsa",
            "end_time": "18:30", **kw}


def test_dsa_block_means_deep_mode(link):
    link.update_plan(dsa())
    assert link.desired_mode("Balanced") == ("Deep", "DSA practice until 18:30")


@pytest.mark.parametrize("category,mode", [("class", "Balanced"), ("break", "Light"),
                                           ("project", "Deep"), ("unknown", "Balanced")])
def test_category_to_mode(link, category, mode):
    link.update_plan({"block_id": "b", "title": "x", "category": category})
    assert link.desired_mode("Balanced")[0] == mode


def test_free_time_is_balanced(link):
    link.update_plan({"block_id": "", "title": ""})
    assert link.desired_mode("Deep") == ("Balanced", "free time")


def test_running_timer_beats_the_plan(link):
    link.update_plan({"block_id": "b", "title": "Lunch", "category": "break"})
    link.update_timer({"state": "running", "title": "Graphs"})
    assert link.desired_mode("Light") == ("Deep", "focus timer: Graphs")
    link.update_timer({"state": "stopped"})
    assert link.desired_mode("Deep")[0] == "Light"


def test_manual_mode_holds_until_the_block_changes(link):
    link.update_plan(dsa())
    link.manual_mode_chosen()
    assert link.desired_mode("Light") is None
    link.update_plan(dsa())                       # same block, refreshed: still yours
    assert link.desired_mode("Light") is None
    link.update_plan({"block_id": "next", "title": "OS class", "category": "class"})
    assert link.desired_mode("Light") == ("Balanced", "OS class")


def test_exam_mode_is_never_switched_off(link):
    link.update_plan({"block_id": "b", "title": "Break", "category": "break"})
    assert link.desired_mode("Exam") is None


def test_closed_app_changes_nothing(link):
    link.update_plan(dsa())
    link.c.t += PLAN_STALE_SEC + 1
    assert link.desired_mode("Balanced") is None
    assert link.attribution() == ("Unplanned", "")


def test_auto_mode_off_only_measures(link):
    link.update_plan(dsa(auto_mode=False))
    assert link.desired_mode("Balanced") is None
    assert link.attribution() == ("DSA practice", "dsa")


def test_reminder_names_the_plan(link):
    assert link.reminder() == "This is not your work. Switch back."
    link.update_plan(dsa())
    assert link.reminder() == "You planned DSA practice until 18:30."
    link.update_plan({"block_id": "b", "title": "Lunch", "category": "break"})
    assert link.reminder() == "This is not your work. Switch back."


def test_buckets():
    assert PlanLink.bucket("STUDY") == "focus"
    assert PlanLink.bucket("DISTRACTION") == "distraction"
    assert PlanLink.bucket("DRIFT") == "neutral"


def test_planner_stats_book_seconds_per_block(tmp_path):
    from data.db_manager import DBManager
    db = DBManager(str(tmp_path / "t.db"))
    for _ in range(30):
        db.add_plan_focus("DSA practice", "dsa", "focus", 2.0)
    for _ in range(15):
        db.add_plan_focus("DSA practice", "dsa", "distraction", 2.0)
    db.add_plan_focus("Unplanned", "", "neutral", 60.0)
    s = db.get_planner_stats()
    assert s["focus_min"] == 1.0 and s["distraction_min"] == 0.5 and s["neutral_min"] == 1.0
    assert s["blocks"][0] == {"title": "DSA practice", "category": "dsa", "focus_min": 1.0,
                              "neutral_min": 0.0, "distraction_min": 0.5}
    assert db.delete_all_history() >= 2              # history like everything else
    assert db.get_planner_stats()["blocks"] == []
