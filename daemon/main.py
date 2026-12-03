import atexit
import os
import signal
import sys
import threading
import time
from datetime import datetime

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from core.monitor import OSMonitor
from core.models import BrowserState
from data.db_manager import DBManager
from network.ws_server import IPCServer
from network.auth import Pairing, load_or_create_token
from core.classifier import IntentClassifier
from core.scoring import FocusScorer
from core.intervention import InterventionEngine
from core.adaptive_learner import AdaptiveLearner
from core.session_manager import SessionManager
from core.ai_assistant import AIAssistant
from core.achievements import AchievementEngine
from core.notifier import Notifier
from core.procrastination import ProcrastinationDetector
from core.os_gatekeeper import OSGatekeeper
from core.plan_link import PlanLink
from core.coach import KNOWN_SITES
from core.matching import brand_of, has_any_word, has_word, host_of
from core.net_blocker import HostsBlocker
from dashboard.app import inject as dash_inject, run_in_thread as dash_run, update_live_state

# ── Bootstrap ─────────────────────────────────────────────────────────────────

DB_PATH = os.path.join(os.path.dirname(__file__), "ifdms.db")

token         = load_or_create_token()
pairing       = Pairing()
ipc           = IPCServer(port=8765, token=token, pairing=pairing)
db            = DBManager(db_path=DB_PATH)
classifier    = IntentClassifier()
scorer        = FocusScorer()
intervention  = InterventionEngine()
learner       = AdaptiveLearner(db)
session_mgr   = SessionManager(ipc)
ai            = AIAssistant()
achievements  = AchievementEngine(db)
notifier      = Notifier()
proc_detector = ProcrastinationDetector()
gatekeeper    = OSGatekeeper()
hosts         = HostsBlocker()   # Cold-Turkey-style all-browser blocking (needs admin)

# History older than this is deleted (0 keeps it forever). See docs/privacy.md.
RETENTION_DAYS = int(os.environ.get("DAYFORGE_RETENTION_DAYS", "30"))
RETENTION_EVERY_TICKS = 6 * 60 * 60 // 2   # every 6 hours at one tick per 2 s


def apply_retention():
    if RETENTION_DAYS > 0:
        removed = db.purge_older_than(RETENTION_DAYS)
        if removed:
            print(f"  [Privacy] Deleted {removed} rows older than {RETENTION_DAYS} days")


apply_retention()
session_id       = db.create_session("Balanced")
context_duration = 0.0
last_label       = "NEUTRAL"
_tick_count      = 0
_burnout_info    = {"burnout_risk": "low", "reason": ""}   # persists between ticks
_prev_tier       = 0                                        # track tier transitions
_last_hard_block = -999                                     # tick when step 4 last acted


def _site_key(browser, title: str) -> str:
    """Where distracted time went: the tab's host, else a site named in the title."""
    if browser and browser.url and time.time() - (browser.last_updated or 0) <= 10:
        host = host_of(browser.url)
        if host:
            return host
    for name, domain in KNOWN_SITES.items():
        if has_word(title, name):
            return domain
    return _site_name(title).lower()


def _site_name(title: str) -> str:
    """'Funny cats - YouTube - Google Chrome' -> 'YouTube'."""
    parts = [p.strip() for p in (title or "").replace("|", " - ").split(" - ") if p.strip()]
    browsers = {"google chrome", "microsoft edge", "brave", "mozilla firefox", "opera"}
    parts = [p for p in parts if p.lower() not in browsers]
    return (parts[-1] if parts else "this window")[:40]

# Browser state from extension
_context_switches = 0
_tab_count        = 0

# Streak milestones already notified this session
_streak_notified = set()

# Throttle OS-level block enforcement so we don't spam every 2s
_last_block_enforce = 0.0

# Inject into Flask dashboard
intervention.set_threshold(session_mgr.get_distraction_threshold())   # mode saved last time

# ── Clean stop ────────────────────────────────────────────────────────────────
# Stopping used to work only with Ctrl+C. Closing the console window, a crash or
# the HUD left sites blocked (hosts file, extension rules), Exam-mode apps
# suspended (they look frozen) and windows minimised. shutdown() undoes all of it
# and runs once, whichever way the daemon stops.

_stop_requested = threading.Event()
_shutdown_done  = threading.Event()
monitor: "OSMonitor | None" = None


def request_stop(reason: str = ""):
    """Ask the main loop to stop; the cleanup runs on the main thread."""
    if not _stop_requested.is_set():
        print(f"\n  Stopping ({reason or 'requested'})...")
    _stop_requested.set()
    if monitor:
        monitor.stop()


def shutdown():
    if _shutdown_done.is_set():
        return
    _shutdown_done.set()
    for step in (
        lambda: ipc.broadcast_sync({"type": "daemon_stopping", "payload": {}}),
        gatekeeper.shutdown,                 # resume suspended apps, restore windows
        hosts.clear,                         # never leave stale hosts-file entries
        lambda: db.close_session(session_id, scorer.score),
    ):
        try:
            step()
        except Exception as e:               # keep undoing the rest
            print(f"  [shutdown] {e}")
    time.sleep(0.3)                          # let daemon_stopping reach the extension
    print("DayForge daemon stopped. Sites and apps are unblocked.")


atexit.register(shutdown)


def _install_stop_handlers():
    signal.signal(signal.SIGINT, lambda *_: request_stop("Ctrl+C"))
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, lambda *_: request_stop("Ctrl+Break"))
    if os.name == "nt":
        # Closing the console window, logging off or shutting down: Windows gives
        # the process about 5 seconds, so clean up right here in the handler.
        import ctypes
        HandlerRoutine = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)

        def _on_console_event(event):
            if event in (2, 5, 6):           # CLOSE, LOGOFF, SHUTDOWN
                request_stop("window closed")
                shutdown()
                return 1
            return 0                         # Ctrl+C / Ctrl+Break: the signal handlers

        global _console_handler              # keep a reference or ctypes frees it
        _console_handler = HandlerRoutine(_on_console_event)
        ctypes.windll.kernel32.SetConsoleCtrlHandler(_console_handler, True)


dash_inject(db, ai, session_mgr, achievements, gatekeeper, hosts, token=token, pairing=pairing,
            on_shutdown=request_stop, on_mode=lambda m: on_mode_change(m))

# Seed the WS server's pending-blocklist so the extension gets it on every
# (re)connect — without this, a browser restart left the blocklist empty.
ipc.set_pending_blocklist(db.get_active_blocklist_domains())

# The DayForge planner's view of "now" (see core/plan_link.py)
plan = PlanLink()

# Blocked apps cache — refreshed by sync_blocking_rules() every 60 s
_blocked_apps: set = set()


def _scheduled_domains_now() -> list:
    """Domains whose block schedule is active right now."""
    now  = datetime.now()
    day  = now.weekday()                 # Monday = 0
    hhmm = now.strftime("%H:%M")
    out = []
    for s in db.get_schedules():
        days = {int(x) for x in str(s["days"]).split(",") if x.strip().isdigit()}
        if day not in days:
            continue
        start, end = s["start_time"], s["end_time"]
        # Overnight windows (e.g. 22:00–06:00) wrap past midnight
        in_window = (start <= hhmm < end) if start <= end else (hhmm >= start or hhmm < end)
        if in_window:
            out.append(s["domain"])
    return out


def sync_blocking_rules():
    """Recompute the effective blocklist (manual + scheduled) and push it to
    every enforcement layer: extension, classifier, gatekeeper, hosts file."""
    global _blocked_apps
    # Manual + scheduled + this planned block's own rules, minus what the block allows
    plan_blocked, plan_allowed = plan.rules()
    effective = sorted((set(db.get_active_blocklist_domains()) | set(_scheduled_domains_now())
                        | set(plan_blocked)) - set(plan_allowed))
    classifier.set_allowed(plan_allowed)
    gatekeeper.set_allowed(plan_allowed)
    ipc.broadcast_sync({"type": "sync_blocklist", "payload": {"domains": effective}})
    classifier.update_blocklist(effective)
    gatekeeper.update_blocklist_keywords(effective)
    _blocked_apps = {a if a.endswith(".exe") else a + ".exe" for a in db.get_blocked_apps()}
    # Strict mode → hosts-file enforcement in EVERY browser (needs admin)
    if db.get_config("strict_mode", "0") == "1" and hosts.available:
        hosts.apply(effective)
    else:
        hosts.clear()


sync_blocking_rules()   # blocked domains enforced from tick 1

COLOR_MAP = {
    "DEEP_FOCUS":  "#2ECC71",
    "STUDY":       "#2ECC71",
    "NEUTRAL":     "#F1C40F",
    "DRIFT":       "#E67E22",
    "DISTRACTION": "#E74C3C"
}

# ── IPC callbacks ─────────────────────────────────────────────────────────────

def on_browser_update(browser: BrowserState):
    global _context_switches, _tab_count
    _context_switches = getattr(browser, "context_switch_rate", _context_switches)
    _tab_count        = getattr(browser, "tab_count", _tab_count)


def on_page_content(payload: dict):
    url   = payload.get("url", "")
    title = payload.get("title", "")
    text  = payload.get("text", "")
    if not text:
        return

    # Summarising can take seconds (a model call). This callback runs on the
    # WebSocket thread, so doing it inline stalled every other message.
    def _work():
        try:
            result = ai.summarize(url, title, text)
            db.insert_page_summary(url, title, result["summary"],
                                   result.get("tags", []), result.get("tip", ""),
                                   result.get("source", "extractive"))
            ipc.broadcast_sync({"type": "page_summary", "payload": result})
        except Exception as e:
            print(f"  [summary] {e}")
    threading.Thread(target=_work, daemon=True, name="ifdms-summary").start()


def on_mode_change(mode: str, payload: dict = None):
    plan.manual_mode_chosen()       # a hand-picked mode beats the plan until the block ends
    if mode == "Pomodoro" and payload:
        work_min  = int(payload.get("pomo_work_min",  25))
        break_min = int(payload.get("pomo_break_min", 5))
        session_mgr.set_mode(mode, work_min=work_min, break_min=break_min)
    else:
        session_mgr.set_mode(mode)
    intervention.set_threshold(session_mgr.get_distraction_threshold())


def on_exam_toggle(enabled: bool):
    if enabled:
        session_mgr.set_mode("Exam")
        gatekeeper.start_exam_watchdog()
        notifier.notify("Exam Mode ON", "All distracting apps will be blocked.", tag="exam_on")
    else:
        session_mgr.set_mode("Balanced")
        gatekeeper.stop_exam_watchdog()
        gatekeeper.restore_windows()
        notifier.notify("Exam Mode OFF", "Normal mode restored.", tag="exam_off")


def on_reclaim_complete(payload: dict):
    closed = payload.get("closed", 0)
    if closed:
        notifier.notify("Focus Reclaimed", f"Closed {closed} distracting tabs.", tag="reclaim")


def on_user_action(payload: dict):
    action = payload.get("action", "")
    if action == "dismiss_overlay":
        intervention.dismiss()
        gatekeeper.restore_windows()   # un-minimize any windows we forcibly hid

# ── DayForge planner link ─────────────────────────────────────────────────────

def apply_plan_mode():
    """Switch to the mode the plan asks for (see core/plan_link.py)."""
    wanted = plan.desired_mode(session_mgr.mode)
    if not wanted or wanted[0] == session_mgr.mode:
        return
    mode, reason = wanted
    session_mgr.set_mode(mode)
    intervention.set_threshold(session_mgr.get_distraction_threshold())
    print(f"  [Plan] {mode} mode for {reason}")
    notifier.notify(f"{mode} mode", f"For {reason}.", tag="plan_mode", duration=5, cooldown=0)
    ipc.broadcast_sync({"type": "plan_mode", "payload": {"mode": mode, "reason": reason}})


def on_plan_update(payload: dict):
    rules_before = plan.rules()
    ended = plan.update_plan(payload)
    if plan.rules() != rules_before:
        sync_blocking_rules()            # the new block's own blocked/allowed sites
    if ended:
        _block_ended(ended)
    apply_plan_mode()


def _block_ended(block):
    """A planned block just ended: tell the user how it really went."""
    s = db.get_block_summary(block.title)
    total = s["focus_min"] + s["neutral_min"] + s["distraction_min"]
    if total < 5:
        return
    pct = round(100 * s["focus_min"] / total)
    verdict = "well done" if pct >= 60 else "partly focused" if pct >= 25 else "mostly lost"
    print(f"  [Plan] {block.title} ended: {pct}% focused ({s['focus_min']:.0f} of {total:.0f} min)")
    notifier.notify(f"{block.title} ended: {pct}% focused",
                    f"{s['focus_min']:.0f} of {total:.0f} min focused, {verdict}. "
                    "Review it in DayForge.", tag="block_end", duration=8, cooldown=0)


def on_focus_timer(payload: dict):
    plan.update_timer(payload)
    apply_plan_mode()


def on_stats_request() -> dict:
    stats = db.get_planner_stats()
    stats.update(score=round(scorer.score), mode=session_mgr.mode, label=last_label)
    return stats


ipc.on_plan_update(on_plan_update)
ipc.on_focus_timer(on_focus_timer)
ipc.on_stats_request(on_stats_request)

ipc.on_browser_update(on_browser_update)
ipc.on_page_content(on_page_content)
ipc.on_mode_change(on_mode_change)
ipc.on_exam_toggle(on_exam_toggle)
ipc.on_user_action(on_user_action)
ipc.on_reclaim_complete(on_reclaim_complete)

# Wire Pomodoro hooks
session_mgr.on_pomo_round_complete = achievements.on_pomodoro_complete
session_mgr.on_pomo_phase_change   = notifier.pomodoro_phase

# ── Main snapshot handler ─────────────────────────────────────────────────────

def handle_snapshot(snapshot):
    global context_duration, last_label, _tick_count, _burnout_info, _prev_tier

    _tick_count += 1
    if _tick_count % RETENTION_EVERY_TICKS == 0:
        apply_retention()
    browser = ipc.browser_state
    label   = classifier.classify(snapshot, browser)

    if label == last_label:
        context_duration += 2.0
    else:
        context_duration = 0.0
        last_label = label

    score, delta = scorer.tick(label, 2.0)

    # Planner link: the mode follows the plan, and every 2 s is booked against
    # the planned block (only once the planner has connected at least once).
    apply_plan_mode()
    if plan.plan.updated_at or plan.timer.updated_at:
        title, category = plan.attribution()
        bucket = plan.bucket(label)
        site = _site_key(browser, snapshot.window_title) if bucket == "distraction" else ""
        try:
            db.add_plan_focus(title, category, bucket, 2.0, site=site)
        except Exception as e:
            print(f"  [Plan] {e}")
    tier,  msg   = intervention.evaluate(label, 2.0)

    # ── Procrastination detection ─────────────────────────────────────────────
    loop_event = None
    if browser.url:
        loop_event = proc_detector.observe(browser.url, label)
        if loop_event:
            ipc.broadcast_sync({
                "type": "loop_detected",
                "payload": {
                    "pattern": loop_event.pattern,
                    "domain":  loop_event.domain,
                    "message": loop_event.message,
                    "visits":  loop_event.visits,
                }
            })
            notifier.nudge(f"{loop_event.pattern.title()} on {loop_event.domain}")

    # ── Adaptive learning ─────────────────────────────────────────────────────
    if browser.url:
        learner.observe(browser.url, label)
        if _tick_count % 150 == 0:   # every 5 min
            classifier.update_adaptive_rules(
                learner.get_distraction_domains(),
                learner.get_focus_domains()
            )

    # ── Achievements ──────────────────────────────────────────────────────────
    new_badges = achievements.tick(label, score, scorer.streak_sec, session_mgr.mode, delta)
    for badge in new_badges:
        notifier.achievement(badge.name, badge.icon)
        ipc.broadcast_sync({
            "type": "badge_unlocked",
            "payload": {
                "id": badge.id, "name": badge.name,
                "icon": badge.icon, "rarity": badge.rarity
            }
        })
        print(f"  🏆 Achievement: {badge.icon} {badge.name}")

    # ── Streak milestone notifications ────────────────────────────────────────
    streak_min = int(scorer.streak_sec // 60)
    for milestone in [10, 25, 50, 90]:
        if streak_min >= milestone and milestone not in _streak_notified:
            _streak_notified.add(milestone)
            notifier.streak_milestone(milestone)

    # ── Immediate OS enforcement for explicitly blocked domains ─────────────
    # Works WITHOUT the extension — detects blocked site via window title and
    # closes the Chrome window via WM_CLOSE every 10 s while it stays open.
    global _last_block_enforce
    _now = time.time()
    if (label == "DISTRACTION" and
            classifier._blocked_domains and
            (_now - _last_block_enforce) >= 10.0):
        proc_l  = snapshot.process_name.lower()
        _BROWSER_PROCS_SET = {"chrome.exe","msedge.exe","brave.exe","firefox.exe","opera.exe"}
        if proc_l in _BROWSER_PROCS_SET:
            # Whole hostnames and whole words: "x.com" no longer matches
            # dropbox.com, and its title keyword is no longer the letter "x".
            blocked_in_view = (
                classifier.is_blocked_url(browser.url) or
                has_any_word(snapshot.window_title,
                             [b for b in map(brand_of, classifier._blocked_domains) if b])
            )
            if blocked_in_view:
                _last_block_enforce = _now
                # Minimize (not close) for automatic enforcement — non-destructive,
                # other tabs stay safe. User's explicit Reclaim button does the full close.
                gatekeeper._minimize_distraction_windows()
                notifier.notify("Site Blocked",
                                f"Blocked site minimized — click Reclaim Focus to close it.",
                                tag="block_enforce", duration=4)
                print(f"  [Gatekeeper] Minimized blocked window: {snapshot.window_title[:50]}")

    # ── The intervention ladder ───────────────────────────────────────────────
    # 1 notify -> 2 reminder -> 3 warning with a countdown -> 4 close the tab.
    # Each step is a Windows notification and a line in this console, so it
    # works without the HUD or the extension. While the distraction stays in
    # front, step 4 repeats every 30 s: reopening the tab gets it closed again.
    global _last_hard_block
    site = _site_name(snapshot.window_title)
    if tier != _prev_tier and 1 <= tier <= 3:
        left = intervention.seconds_until_block()
        text = {
            1: (f"Distraction: {site}", plan.reminder()),
            2: (f"Reminder: still on {site}", f"The tab will be closed in {left} s."),
            3: (f"Last warning: {site}", f"Closing it in {left} s unless you switch."),
        }[tier]
        notifier.notify(*text, tag=f"tier{tier}", duration=6, urgent=tier == 3, cooldown=10)
    if tier >= 4 and (tier != _prev_tier or _tick_count - _last_hard_block >= 15):   # 30 s
        _last_hard_block = _tick_count
        done = gatekeeper.close_foreground_distraction()
        if done == "closed_tab":
            notifier.notify(f"Closed {site}", "Back to work. It will be closed again if you reopen it.",
                            tag="hard_block", duration=8, urgent=True, cooldown=0)
        elif done == "minimised":
            notifier.notify(f"Minimised {site}", "Back to work.",
                            tag="hard_block", duration=8, urgent=True, cooldown=0)
        else:
            notifier.hard_block(msg)
        print(f"  [Block] {done or 'nothing to close'}: {snapshot.window_title[:60]}")
    if tier != _prev_tier and tier >= 1:
        ipc.broadcast_sync({            # HUD and extension, when they are running
            "type": "trigger_intervention",
            "payload": {"tier": tier, "message": msg or "Distraction limit reached."}
        })
    _prev_tier = tier

    # ── Burnout check (every 3 min) — cache result between checks ────────────
    if _tick_count % 90 == 0:
        _burnout_info = learner.detect_burnout(session_id)
        if _burnout_info["burnout_risk"] == "high":
            notifier.burnout_warning()
            ipc.broadcast_sync({"type": "burnout_warning", "payload": _burnout_info})

    # ── DB storage ────────────────────────────────────────────────────────────
    safe_url = browser.url or snapshot.browser_url or ""
    db.insert_activity_event(session_id, snapshot.process_name, safe_url, label, delta)

    if browser.url and browser.time_on_tab_sec > 5:
        db.insert_browser_event(session_id, browser.url, browser.title,
                                browser.time_on_tab_sec, label)

    if tier >= 1:
        db.insert_distraction_event(session_id, snapshot.window_title, tier)

    # Timeline (every 10s = every 5 ticks)
    if _tick_count % 5 == 0:
        db.insert_timeline_event(label, score, _context_switches, _tab_count)

    # ── Tab overload warning ──────────────────────────────────────────────────
    if _tab_count > 15 and _tick_count % 150 == 0:
        ipc.broadcast_sync({
            "type": "nudge",
            "payload": {"message": f"Tab overload: {_tab_count} tabs open — close some to focus."}
        })
        notifier.notify("Tab Overload", f"{_tab_count} tabs open — this hurts focus.",
                        tag="tab_overload", duration=5)

    # ── Study page — request summarization ────────────────────────────────────
    if label == "STUDY" and context_duration == 2.0 and browser.url:
        ipc.broadcast_sync({"type": "request_page_content",
                            "payload": {"tabId": browser.tab_id}})

    # ── Sync blocking rules: manual + scheduled + apps + hosts (every 60 s) ──
    if _tick_count % 30 == 0:
        sync_blocking_rules()

    # ── App blocklist enforcement (every 10 s) ────────────────────────────────
    if _tick_count % 5 == 0 and _blocked_apps:
        closed_apps = gatekeeper.enforce_app_blocklist(_blocked_apps)
        if closed_apps:
            notifier.notify("App Blocked",
                            f"Closed: {', '.join(sorted(set(closed_apps)))}",
                            tag="app_block", duration=4)
            print(f"  [Gatekeeper] Blocked app terminated: {', '.join(sorted(set(closed_apps)))}")

    # ── Daily summary (every 2 min) ───────────────────────────────────────────
    if _tick_count % 60 == 0:
        _update_daily_summary(score)

    # ── Console ───────────────────────────────────────────────────────────────
    sw_rate = proc_detector.get_context_switch_rate(60)
    step = f" | step {tier}/4" if tier else ""
    print(f"[{_tick_count*2}s] [{label}] Score:{score:.0f}{step} | "
          f"Streak:{streak_min}m | Switches:{sw_rate:.1f}/m | "
          f"Tabs:{_tab_count} | {snapshot.window_title[:45]}")

    # ── Broadcast to HUD & extension ─────────────────────────────────────────
    color = COLOR_MAP.get(label, "#FFFFFF")
    ipc.broadcast_sync({
        "type": "state_update",
        "payload": {
            "current_score":  int(score),
            "label":          label,
            "ambient_color":  color,
            "active_window":  snapshot.window_title,
            "streak_min":     streak_min,
            "tab_count":      _tab_count,
            "context_switches": int(sw_rate),
            "burnout_risk":   _burnout_info["burnout_risk"],
            "mode":           session_mgr.mode,
        }
    })

    # ── Flask live state ──────────────────────────────────────────────────────
    update_live_state({
        "score":            int(score),
        "label":            label,
        "color":            color,
        "streak_min":       streak_min,
        "window":           snapshot.window_title,
        "mode":             session_mgr.mode,
        "tab_count":        _tab_count,
        "context_switches": int(sw_rate),
        "burnout_risk":     _burnout_info["burnout_risk"],
        "pomodoro":         session_mgr.pomodoro_status,
        "loop":             loop_event.message if loop_event else ""
    })


def _update_daily_summary(score):
    try:
        stats = db.get_today_stats()
        db.upsert_daily_summary(
            focus_ratio=stats.get("focus_ratio", 0),
            peak_window="",
            distraction_count=stats.get("distraction_count", 0),
            total_score=score,
            total_focus_min=stats.get("total_focus_min", 0),
            longest_streak_min=scorer.streak_sec / 60
        )
    except Exception:
        pass


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("=" * 60)
    print("  DayForge daemon")
    print("=" * 60)

    ipc.run_in_thread()
    time.sleep(1)

    dash_run(host="127.0.0.1", port=5000)

    print(f"  Dashboard  ->  http://127.0.0.1:5000")
    print(f"  WebSocket  ->  ws://127.0.0.1:8765  (token required)")
    print(f"  Pair the browser extension with code {pairing.code}"
          f"  (valid 10 min; the dashboard always shows the current one)")
    print(f"  AI Backend ->  {ai.status_report()}")
    print(f"  Badges     ->  {len(achievements._unlocked)} already unlocked")
    print(f"  Strict Mode->  {'available (admin)' if hosts.available else 'run as Administrator to block ALL browsers'}")

    print("  Stop       ->  Ctrl+C, close this window, or Stop on the dashboard")
    print("=" * 60)

    monitor = OSMonitor(poll_interval=2.0)
    _install_stop_handlers()
    try:
        monitor.run(callback=handle_snapshot)
    except KeyboardInterrupt:
        pass
    finally:
        shutdown()
