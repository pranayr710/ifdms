"""
IFDMS Analytics Dashboard — Flask REST API + served HTML.
Runs on http://127.0.0.1:5000 in a background thread.
"""

import os
import sys
import json
import threading

# Allow imports from backend root
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from flask import Flask, jsonify, request, render_template, abort
from flask_cors import CORS

app = Flask(__name__, template_folder="templates", static_folder="static")
CORS(app)

_db           = None   # DBManager instance injected by main.py
_ai           = None   # AIAssistant instance
_session_mgr  = None   # SessionManager
_achievements = None   # AchievementEngine (live instance from main.py)
_gatekeeper   = None   # OSGatekeeper — for OS-level reclaim without extension
_hosts        = None   # HostsBlocker — strict-mode all-browser blocking
_live_state   = {      # Written by main loop
    "score": 500,
    "label": "NEUTRAL",
    "color": "#4a90e2",
    "streak_min": 0,
    "window": "",
    "mode": "Balanced",
    "pomodoro": {}
}


def inject(db, ai_assistant=None, session_manager=None, achievement_engine=None,
           gatekeeper=None, hosts_blocker=None):
    global _db, _ai, _session_mgr, _achievements, _gatekeeper, _hosts
    _db           = db
    _ai           = ai_assistant
    _session_mgr  = session_manager
    _achievements = achievement_engine
    _gatekeeper   = gatekeeper
    _hosts        = hosts_blocker


def _strict_on() -> bool:
    return bool(_db and _db.get_config("strict_mode", "0") == "1")


def update_live_state(state: dict):
    _live_state.update(state)


# ── Pages ─────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


# ── Live state ────────────────────────────────────────────────────────────────

@app.route("/api/live")
def api_live():
    return jsonify(_live_state)


# ── Stats ─────────────────────────────────────────────────────────────────────

@app.route("/api/stats/today")
def api_today():
    if not _db:
        return jsonify({"error": "DB not ready"}), 503
    return jsonify(_db.get_today_stats())


@app.route("/api/stats/week")
def api_week():
    if not _db:
        return jsonify({"error": "DB not ready"}), 503
    return jsonify(_db.get_weekly_stats())


@app.route("/api/heatmap")
def api_heatmap():
    if not _db:
        return jsonify({"error": "DB not ready"}), 503
    return jsonify(_db.get_hourly_heatmap())


@app.route("/api/score_history")
def api_score_history():
    if not _db:
        return jsonify({"error": "DB not ready"}), 503
    hours = request.args.get("hours", 2, type=int)
    return jsonify(_db.get_score_history(hours))


@app.route("/api/top_distractions")
def api_top_distractions():
    if not _db:
        return jsonify({"error": "DB not ready"}), 503
    return jsonify(_db.get_top_distractions())


@app.route("/api/sessions")
def api_sessions():
    if not _db:
        return jsonify({"error": "DB not ready"}), 503
    return jsonify(_db.get_recent_sessions())


# ── Blocklist ─────────────────────────────────────────────────────────────────

@app.route("/api/blocklist", methods=["GET"])
def api_blocklist_get():
    if not _db:
        return jsonify([])
    return jsonify(_db.get_blocklist())


def _push_blocklist():
    """Immediately broadcast the current blocklist to the extension via WS."""
    if _session_mgr and _db:
        domains = _db.get_active_blocklist_domains()
        _session_mgr.ipc.broadcast_sync({
            "type": "sync_blocklist",
            "payload": {"domains": domains}
        })


def _close_tabs_for_domains(domains: list):
    """Tell extension to close any currently open tabs for these domains.
    declarativeNetRequest only blocks future navigations — this closes
    already-open tabs so blocking takes effect immediately.
    """
    if _session_mgr and domains:
        _session_mgr.ipc.broadcast_sync({
            "type": "close_blocked_tabs",
            "payload": {"domains": domains}
        })


@app.route("/api/blocklist", methods=["POST"])
def api_blocklist_add():
    if not _db:
        return jsonify({"error": "DB not ready"}), 503
    body = request.get_json(force=True) or {}
    domain = body.get("domain", "").strip().lower()
    reason = body.get("reason", "")
    if not domain:
        return jsonify({"error": "domain required"}), 400
    _db.add_to_blocklist(domain, reason)
    _push_blocklist()              # set up declarativeNetRequest rule
    _close_tabs_for_domains([domain])  # also close already-open tabs NOW
    if _strict_on() and _hosts and _hosts.available:
        _hosts.apply(_db.get_active_blocklist_domains())   # block in ALL browsers now
    return jsonify({"ok": True, "domain": domain})


@app.route("/api/blocklist/<domain>", methods=["DELETE"])
def api_blocklist_remove(domain):
    if not _db:
        return jsonify({"error": "DB not ready"}), 503
    if _strict_on():
        # Cold-Turkey-style locked mode: no un-blocking while strict mode is on
        return jsonify({"error": "Strict mode is ON — the blocklist is locked. "
                                 "Disable strict mode first."}), 403
    _db.remove_from_blocklist(domain)
    _push_blocklist()   # extension removes the rule immediately
    return jsonify({"ok": True})


# ── Power blocking: strict mode, app blocks, schedules ────────────────────────

@app.route("/api/strict_mode", methods=["GET"])
def api_strict_get():
    return jsonify({"enabled": _strict_on(),
                    "hosts_available": bool(_hosts and _hosts.available)})


@app.route("/api/strict_mode", methods=["POST"])
def api_strict_set():
    if not _db:
        return jsonify({"error": "DB not ready"}), 503
    body = request.get_json(force=True) or {}
    enabled = bool(body.get("enabled"))
    _db.set_config("strict_mode", "1" if enabled else "0")
    # Apply hosts-level blocking immediately (full sync incl. schedules ≤60 s)
    if _hosts:
        if enabled and _hosts.available:
            _hosts.apply(_db.get_active_blocklist_domains())
        elif not enabled:
            _hosts.clear()
    return jsonify({"enabled": enabled,
                    "hosts_available": bool(_hosts and _hosts.available)})


@app.route("/api/apps", methods=["GET"])
def api_apps_get():
    if not _db:
        return jsonify([])
    return jsonify(_db.get_blocked_apps())


@app.route("/api/apps", methods=["POST"])
def api_apps_add():
    if not _db:
        return jsonify({"error": "DB not ready"}), 503
    body = request.get_json(force=True) or {}
    proc = body.get("process", "").strip().lower()
    if not proc:
        return jsonify({"error": "process required"}), 400
    if not proc.endswith(".exe"):
        proc += ".exe"
    _db.add_blocked_app(proc)
    return jsonify({"ok": True, "process": proc})


@app.route("/api/apps/<name>", methods=["DELETE"])
def api_apps_remove(name):
    if not _db:
        return jsonify({"error": "DB not ready"}), 503
    if _strict_on():
        return jsonify({"error": "Strict mode is ON — app blocklist is locked."}), 403
    _db.remove_blocked_app(name.strip().lower())
    return jsonify({"ok": True})


@app.route("/api/schedules", methods=["GET"])
def api_schedules_get():
    if not _db:
        return jsonify([])
    return jsonify(_db.get_schedules())


@app.route("/api/schedules", methods=["POST"])
def api_schedules_add():
    if not _db:
        return jsonify({"error": "DB not ready"}), 503
    body   = request.get_json(force=True) or {}
    domain = body.get("domain", "").strip().lower()
    start  = body.get("start", "").strip()
    end    = body.get("end", "").strip()
    days   = body.get("days", "0,1,2,3,4,5,6").strip()
    import re as _re
    if not domain or not _re.fullmatch(r"\d{2}:\d{2}", start) or not _re.fullmatch(r"\d{2}:\d{2}", end):
        return jsonify({"error": "domain and HH:MM start/end required"}), 400
    sid = _db.add_schedule(domain, start, end, days)
    return jsonify({"ok": True, "id": sid})


@app.route("/api/schedules/<int:sid>", methods=["DELETE"])
def api_schedules_remove(sid):
    if not _db:
        return jsonify({"error": "DB not ready"}), 503
    if _strict_on():
        return jsonify({"error": "Strict mode is ON — schedules are locked."}), 403
    _db.remove_schedule(sid)
    return jsonify({"ok": True})


# ── Mode ──────────────────────────────────────────────────────────────────────

@app.route("/api/mode", methods=["GET"])
def api_mode_get():
    mode = _session_mgr.mode if _session_mgr else "Balanced"
    return jsonify({"mode": mode})


@app.route("/api/mode", methods=["POST"])
def api_mode_set():
    body = request.get_json(force=True) or {}
    mode = body.get("mode", "Balanced")
    if _session_mgr:
        _session_mgr.set_mode(mode)
    return jsonify({"ok": True, "mode": mode})


# ── AI summaries ──────────────────────────────────────────────────────────────

@app.route("/api/summaries")
def api_summaries():
    if not _db:
        return jsonify([])
    summaries = _db.get_recent_summaries()
    for s in summaries:
        if s.get("tags"):
            s["tags"] = s["tags"].split(",")
    return jsonify(summaries)


@app.route("/api/advice")
def api_advice():
    if not _ai:
        return jsonify({"advice": "AI assistant not configured."})
    state = _live_state
    advice = _ai.get_focus_advice(
        score=state.get("score", 500),
        label=state.get("label", "NEUTRAL"),
        streak_min=state.get("streak_min", 0),
        burnout_risk=state.get("burnout_risk", "low")
    )
    return jsonify({"advice": advice, "backend": _ai.backend_name if _ai else "none"})


@app.route("/api/ask", methods=["POST"])
def api_ask():
    if not _ai:
        return jsonify({"answer": "AI assistant not available."}), 503
    body     = request.get_json(force=True) or {}
    question = body.get("question", "").strip()
    if not question:
        return jsonify({"error": "question required"}), 400
    answer = _ai.ask(question, _live_state)
    return jsonify({"answer": answer, "backend": _ai.backend_name})


@app.route("/api/ai_status")
def api_ai_status():
    if not _ai:
        return jsonify({"backend": "none", "available": False})
    return jsonify({"backend": _ai.backend_name, "available": _ai.available,
                    "description": _ai.status_report()})


# ── Achievements ──────────────────────────────────────────────────────────────

@app.route("/api/achievements")
def api_achievements():
    if not _db:
        return jsonify([])
    # Use the live engine instance injected from main.py — avoids __new__ bypass
    # and the extra DB round-trip to re-load unlocked IDs.
    if _achievements:
        return jsonify(_achievements.get_all_with_status())
    # Fallback for when the engine wasn't injected (e.g. tests)
    from core.achievements import AchievementEngine
    engine = AchievementEngine.__new__(AchievementEngine)
    engine.db       = _db
    engine._unlocked = set(_db.get_unlocked_badge_ids())
    return jsonify(engine.get_all_with_status())


# ── Timeline ──────────────────────────────────────────────────────────────────

@app.route("/api/timeline")
def api_timeline():
    if not _db:
        return jsonify([])
    return jsonify(_db.get_today_timeline())


# ── Focus Forecast ────────────────────────────────────────────────────────────

@app.route("/api/forecast")
def api_forecast():
    if not _db:
        return jsonify([])
    rows = _db.get_focus_forecast()
    # Fill all 24 hours
    by_hour = {r["hour"]: r for r in rows}
    result = []
    for h in range(24):
        entry = by_hour.get(h, {"hour": h, "focus_ratio": 0, "samples": 0})
        result.append(entry)
    return jsonify(result)


# ── Personal records ──────────────────────────────────────────────────────────

@app.route("/api/records")
def api_records():
    if not _db:
        return jsonify({})
    return jsonify(_db.get_personal_records())


# ── Reclaim focus ─────────────────────────────────────────────────────────────

@app.route("/api/reclaim", methods=["POST"])
def api_reclaim():
    # 1. OS-level: close distraction windows immediately via Win32 (no extension needed)
    if _gatekeeper:
        _gatekeeper.close_distraction_windows()
    # 2. Extension-level: broadcast WS so extension can also close tabs (if connected)
    if _session_mgr:
        _session_mgr.ipc.broadcast_sync({"type": "reclaim_focus", "payload": {}})
    return jsonify({"ok": True})


# ── Server runner ─────────────────────────────────────────────────────────────

def run_server(host="127.0.0.1", port=5000):
    import logging
    log = logging.getLogger("werkzeug")
    log.setLevel(logging.ERROR)
    app.run(host=host, port=port, debug=False, use_reloader=False)


def run_in_thread(host="127.0.0.1", port=5000):
    t = threading.Thread(target=run_server, args=(host, port), daemon=True)
    t.start()
    return t
