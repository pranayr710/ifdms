"""
The link between the DayForge planner (app/) and the daemon.

The app tells the daemon what is planned right now (the timetable block) and
whether its focus timer is running. From that the daemon

* picks the strictness mode by itself: a DSA or project block is Deep, a class
  is Balanced, a break is Light, a running focus timer is Deep;
* names the plan in its warnings ("You planned DSA practice until 18:30");
* measures, per planned block, how much of it was really spent focused,
  neutral or distracted, so the planner can show planned vs. actual.

The user stays in charge: a mode chosen by hand (HUD, extension, dashboard)
holds until the planned block changes, Exam mode is never switched off
automatically, and a plan older than 10 minutes (app closed) changes nothing.
This module has no I/O, so it is tested directly.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

PLAN_STALE_SEC = 10 * 60

# Planner category -> daemon mode
CATEGORY_MODE = {
    "dsa": "Deep", "project": "Deep", "placement": "Deep", "career": "Deep",
    "awareness": "Deep", "lab": "Deep",
    "class": "Balanced", "mentoring": "Balanced", "cir": "Balanced",
    "break": "Light", "routine": "Light", "personal": "Light",
}
FREE_TIME_MODE = "Balanced"
UNPLANNED = "Unplanned"

FOCUS_LABELS = ("DEEP_FOCUS", "STUDY")


@dataclass
class Plan:
    block_id: str = ""
    title: str = ""
    category: str = ""
    end_time: str = ""            # "18:30", for messages
    next_title: str = ""
    next_start: str = ""
    updated_at: float = 0.0


@dataclass
class Timer:
    state: str = "stopped"        # running | paused | stopped
    title: str = ""
    category: str = ""
    updated_at: float = 0.0


@dataclass
class PlanLink:
    clock: callable = time.time
    enabled: bool = True
    plan: Plan = field(default_factory=Plan)
    timer: Timer = field(default_factory=Timer)
    _override_block: str | None = None     # block during which the user chose a mode

    # ── Input from the app ────────────────────────────────────────────────────

    def update_plan(self, p: dict):
        block_id = p.get("block_id", "")
        if block_id != self.plan.block_id:
            self._override_block = None        # a new block ends a manual choice
        if "auto_mode" in p:
            self.enabled = bool(p["auto_mode"])
        self.plan = Plan(block_id=block_id, title=p.get("title", ""),
                         category=p.get("category", ""), end_time=p.get("end_time", ""),
                         next_title=p.get("next_title", ""), next_start=p.get("next_start", ""),
                         updated_at=self.clock())

    def update_timer(self, p: dict):
        self.timer = Timer(state=p.get("state", "stopped"), title=p.get("title", ""),
                           category=p.get("category", ""), updated_at=self.clock())

    def manual_mode_chosen(self):
        """The user picked a mode by hand: leave it alone until the block changes."""
        self._override_block = self.plan.block_id if self.plan_fresh() else ""

    # ── Decisions ─────────────────────────────────────────────────────────────

    def plan_fresh(self) -> bool:
        return self.plan.updated_at and self.clock() - self.plan.updated_at <= PLAN_STALE_SEC

    def timer_running(self) -> bool:
        return (self.timer.state == "running"
                and self.clock() - self.timer.updated_at <= PLAN_STALE_SEC)

    def current_block(self) -> Plan | None:
        return self.plan if self.plan_fresh() and self.plan.title else None

    def desired_mode(self, current_mode: str) -> tuple[str, str] | None:
        """(mode, reason) the plan asks for, or None to leave the mode as it is."""
        if not self.enabled or current_mode == "Exam":
            return None
        if self._override_block is not None and (
                not self.plan_fresh() or self._override_block == self.plan.block_id):
            return None
        if self.timer_running():
            return "Deep", f"focus timer: {self.timer.title or 'focus session'}"
        if not self.plan_fresh():
            return None
        block = self.current_block()
        if block is None:
            return FREE_TIME_MODE, "free time"
        mode = CATEGORY_MODE.get(block.category, "Balanced")
        until = f" until {block.end_time}" if block.end_time else ""
        return mode, f"{block.title}{until}"

    def attribution(self) -> tuple[str, str]:
        """(title, category) that the current second of activity belongs to."""
        if self.timer_running():
            return self.timer.title or "Focus session", self.timer.category or "focus"
        block = self.current_block()
        if block:
            return block.title, block.category
        return UNPLANNED, ""

    def reminder(self) -> str:
        """Second line of a distraction warning, naming the plan when there is one."""
        if self.timer_running():
            return f"Your focus timer is running: {self.timer.title or 'focus session'}."
        block = self.current_block()
        if block and CATEGORY_MODE.get(block.category) != "Light":
            until = f" until {block.end_time}" if block.end_time else ""
            return f"You planned {block.title}{until}."
        return "This is not your work. Switch back."

    @staticmethod
    def bucket(label: str) -> str:
        if label in FOCUS_LABELS:
            return "focus"
        if label == "DISTRACTION":
            return "distraction"
        return "neutral"
