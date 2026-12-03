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


def _sites(raw: str) -> tuple:
    """'youtube.com, www.Reddit.com' -> ('youtube.com', 'reddit.com')"""
    out = []
    for s in (raw or "").split(","):
        s = s.strip().lower()
        s = s.split("://", 1)[-1].split("/", 1)[0]
        s = s[4:] if s.startswith("www.") else s
        if s and "." in s and s not in out:
            out.append(s)
    return tuple(out[:50])


@dataclass
class Plan:
    block_id: str = ""
    title: str = ""
    category: str = ""
    end_time: str = ""            # "18:30", for messages
    next_title: str = ""
    next_start: str = ""
    block_sites: tuple = ()       # extra sites blocked during this block
    allow_sites: tuple = ()       # sites that count as work during this block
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

    def update_plan(self, p: dict) -> Plan | None:
        """Store the plan. Returns the block that just ended, if a block with a
        title was replaced by a different one (for the end-of-block summary)."""
        block_id = p.get("block_id", "")
        ended = None
        if block_id != self.plan.block_id:
            self._override_block = None        # a new block ends a manual choice
            if self.plan.title and self.plan_fresh():
                ended = self.plan
        if "auto_mode" in p:
            self.enabled = bool(p["auto_mode"])
        self.plan = Plan(block_id=block_id, title=p.get("title", ""),
                         category=p.get("category", ""), end_time=p.get("end_time", ""),
                         next_title=p.get("next_title", ""), next_start=p.get("next_start", ""),
                         block_sites=_sites(p.get("block_sites", "")),
                         allow_sites=_sites(p.get("allow_sites", "")),
                         updated_at=self.clock())
        return ended

    def rules(self) -> tuple[tuple, tuple]:
        """(blocked, allowed) sites for the block in progress; nothing once stale."""
        block = self.current_block()
        if not block:
            return (), ()
        return block.block_sites, block.allow_sites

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
