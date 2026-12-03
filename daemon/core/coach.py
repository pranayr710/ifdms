"""
The weekly report and the coach's suggestions, from what the daemon measured
per planned block (plan_focus_hourly) and where distracted time went
(plan_distractions). Pure functions over rows, so they are tested directly.

Every suggestion is backed by a number the user can check, needs enough data
to mean something (no advice from one bad afternoon), and at most five are
shown, most actionable first.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from core.plan_link import CATEGORY_MODE

MIN_HOUR_MIN = 30          # an hour of day needs this much data to be judged
MIN_BLOCK_MIN = 60         # a block needs this much over the period
MIN_BLOCK_DAYS = 3
MIN_SITE_MIN = 30          # a site must take this much in a week to be named
MAX_SUGGESTIONS = 5

CATEGORY_LABEL = {
    "dsa": "DSA", "project": "project", "placement": "placement", "career": "career",
    "awareness": "tech awareness", "lab": "lab", "class": "class", "mentoring": "mentoring",
    "cir": "CIR", "break": "break", "routine": "routine", "personal": "personal",
    "focus": "focus-timer", "": "unplanned",
}

# Sites the daemon recognises by name in a window title, for "block it" actions
KNOWN_SITES = {
    "youtube": "youtube.com", "instagram": "instagram.com", "reddit": "reddit.com",
    "facebook": "facebook.com", "netflix": "netflix.com", "twitter": "x.com",
    "twitch": "twitch.tv", "whatsapp": "web.whatsapp.com", "discord": "discord.com",
    "hotstar": "hotstar.com", "prime video": "primevideo.com", "tiktok": "tiktok.com",
    "snapchat": "snapchat.com", "9gag": "9gag.com",
}


def _light(category: str) -> bool:
    return CATEGORY_MODE.get(category) == "Light"


def _ratio(f: float, n: float, d: float) -> float:
    t = f + n + d
    return f / t if t else 0.0


def _hour_label(h: int) -> str:
    return f"{h}:00"


def hour_profile(rows: list) -> dict[int, tuple[float, float]]:
    """hour -> (focus ratio, minutes) over all rows."""
    acc = defaultdict(lambda: [0.0, 0.0, 0.0])
    for r in rows:
        a = acc[r["hour"]]
        a[0] += r["focus_sec"]; a[1] += r["neutral_sec"]; a[2] += r["distraction_sec"]
    return {h: (_ratio(*a), sum(a) / 60) for h, a in acc.items()}


def best_and_worst_hours(rows: list, n: int = 3) -> tuple[list, list]:
    """Hours of the day with enough data, best and worst by focus ratio. Each
    side gets at most half of the judged hours, so no hour is both."""
    prof = sorted([(h, r, m) for h, (r, m) in hour_profile(rows).items() if m >= MIN_HOUR_MIN],
                  key=lambda x: (-x[1], x[0]))
    k = min(n, len(prof) // 2)
    fmt = lambda x: {"hour": x[0], "focus_pct": round(x[1] * 100), "minutes": round(x[2])}
    best = [fmt(x) for x in prof[:k]]
    worst = [fmt(x) for x in reversed(prof[len(prof) - k:])] if k else []
    return best, worst


def weekly_report(rows7: list, rows14: list, today: str) -> dict:
    """Last 7 days: minutes per day and per category, and the best/worst hours
    of the day (from 14 days, for enough data)."""
    end = date.fromisoformat(today)
    days = {(end - timedelta(days=i)).isoformat(): [0.0, 0.0, 0.0] for i in range(6, -1, -1)}
    cats = defaultdict(lambda: [0.0, 0.0, 0.0])
    for r in rows7:
        v = (r["focus_sec"], r["neutral_sec"], r["distraction_sec"])
        if r["date"] in days:
            for i in range(3):
                days[r["date"]][i] += v[i]
        c = cats[r["category"] or ""]
        for i in range(3):
            c[i] += v[i]
    best, worst = best_and_worst_hours(rows14)
    tf, tn, td = (sum(d[i] for d in days.values()) for i in range(3))
    return {
        "days": [{"date": k, "focus_min": round(v[0] / 60, 1), "neutral_min": round(v[1] / 60, 1),
                  "distraction_min": round(v[2] / 60, 1)} for k, v in days.items()],
        "categories": sorted(
            [{"category": k or "unplanned", "label": CATEGORY_LABEL.get(k, k),
              "focus_min": round(v[0] / 60, 1), "neutral_min": round(v[1] / 60, 1),
              "distraction_min": round(v[2] / 60, 1), "focus_pct": round(_ratio(*v) * 100)}
             for k, v in cats.items()],
            key=lambda c: -(c["focus_min"] + c["neutral_min"] + c["distraction_min"])),
        "focus_min": round(tf / 60, 1),
        "distraction_min": round(td / 60, 1),
        "focus_pct": round(_ratio(tf, tn, td) * 100),
        "best_hours": best,
        "worst_hours": worst,
    }


def suggestions(rows14: list, sites7: list) -> list[dict]:
    """Coach suggestions: [{kind, text, action?}], most actionable first."""
    out_sites, out_weak, out_time, out_best = [], [], [], []

    # 1. A site eating a kind of block -> offer to block it during those blocks
    for s in sorted(sites7, key=lambda s: -s["seconds"]):
        mins = s["seconds"] / 60
        cat = s["category"] or ""
        if mins < MIN_SITE_MIN or _light(cat) or cat in ("", "focus"):
            continue
        domain = KNOWN_SITES.get(s["site"], s["site"] if "." in s["site"] else "")
        label = CATEGORY_LABEL.get(cat, cat)
        name = domain or s["site"]
        item = {"kind": "block_site",
                "text": f"{name} took {round(mins)} min from your {label} blocks this week."}
        if domain:
            item["text"] += f" Block it during {label} blocks?"
            item["action"] = {"type": "block_site", "category": cat, "domain": domain}
        out_sites.append(item)

    # Per block title: totals, days, and per-hour profile
    by_title = defaultdict(list)
    for r in rows14:
        if r["title"] != "Unplanned" and not _light(r["category"]):
            by_title[r["title"]].append(r)
    profile = hour_profile(rows14)
    good_hours = sorted([h for h, (ratio, m) in profile.items() if m >= MIN_HOUR_MIN and ratio >= 0.6],
                        key=lambda h: -profile[h][0])

    for title, rs in by_title.items():
        f = sum(r["focus_sec"] for r in rs); n = sum(r["neutral_sec"] for r in rs)
        d = sum(r["distraction_sec"] for r in rs)
        days = len({r["date"] for r in rs})
        ratio = _ratio(f, n, d)
        # 2. A block that keeps failing -> point at the hours that work
        if days >= MIN_BLOCK_DAYS and (f + n + d) / 60 >= MIN_BLOCK_MIN and ratio < 0.5:
            text = f"“{title}” has been {round(ratio * 100)}% focused over {days} days."
            better = [h for h in good_hours if profile[h][0] >= ratio + 0.2][:2]
            if better:
                spots = " and ".join(_hour_label(h) for h in sorted(better))
                text += (f" You focus best around {spots} "
                         f"({round(profile[better[0]][0] * 100)}%). Try moving it there.")
            out_weak.append({"kind": "weak_block", "text": text})
            continue
        # 3. Same block, good at one time and bad at another
        hp = hour_profile(rs)
        judged = [(h, r) for h, (r, m) in hp.items() if m >= MIN_HOUR_MIN]
        good = [x for x in judged if x[1] >= 0.6]
        bad = [x for x in judged if x[1] <= 0.35]
        if good and bad:
            g = max(good, key=lambda x: x[1]); b = min(bad, key=lambda x: x[1])
            out_time.append({"kind": "time_of_day", "text":
                             f"“{title}” goes well at {_hour_label(g[0])} ({round(g[1] * 100)}% focused) "
                             f"but not at {_hour_label(b[0])} ({round(b[1] * 100)}%)."})

    # 4. Where the user's best hours are
    best, _ = best_and_worst_hours(rows14)
    best = [b for b in best if b["focus_pct"] >= 60]
    if len(best) >= 2:
        hours = ", ".join(_hour_label(b["hour"]) for b in sorted(best, key=lambda b: b["hour"]))
        out_best.append({"kind": "best_hours", "text":
                         f"Your best hours are {hours} ({min(b['focus_pct'] for b in best)}%+ focused). "
                         "Put your hardest work there."})

    return (out_sites + out_weak + out_time + out_best)[:MAX_SUGGESTIONS]
