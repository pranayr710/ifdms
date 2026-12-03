import sqlite3
import os
import threading
from datetime import date, datetime

class DBManager:
    def __init__(self, db_path="ifdms.db"):
        self.db_path = db_path
        self._local  = threading.local()   # one connection per thread
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        """Return (and lazily create) a per-thread persistent SQLite connection.

        Using a persistent connection instead of opening/closing on every call
        eliminates ~1 800 connection cycles per hour on the 2-second hot path.
        WAL mode allows concurrent readers while the main loop writes.
        """
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.db_path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn
        return conn

    def _migrate_db(self):
        """Safe schema migration — adds new columns without touching existing data.
        Called after _init_db so fresh and pre-existing DBs both converge to
        the current schema.  sqlite3 raises OperationalError if the column
        already exists; that's fine — we just skip it.
        """
        migrations = [
            ("daily_summaries", "total_focus_min",    "REAL DEFAULT 0"),
            ("daily_summaries", "longest_streak_min", "REAL DEFAULT 0"),
        ]
        conn = self._conn()
        for table, col, definition in migrations:
            try:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {definition}")
                conn.commit()
            except sqlite3.OperationalError:
                pass  # column already exists — safe to ignore

    def _init_db(self):
        with self._conn() as conn:
            c = conn.cursor()
            c.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    start_time DATETIME DEFAULT CURRENT_TIMESTAMP,
                    end_time DATETIME,
                    duration_min INTEGER,
                    final_score REAL,
                    mode TEXT,
                    notes TEXT
                );

                CREATE TABLE IF NOT EXISTS activity_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id INTEGER,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                    app_name TEXT,
                    url TEXT,
                    label TEXT,
                    score_delta REAL,
                    FOREIGN KEY(session_id) REFERENCES sessions(id)
                );

                CREATE TABLE IF NOT EXISTS browser_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id INTEGER,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                    url TEXT,
                    title TEXT,
                    time_spent_sec REAL,
                    label TEXT,
                    FOREIGN KEY(session_id) REFERENCES sessions(id)
                );

                CREATE TABLE IF NOT EXISTS distraction_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id INTEGER,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                    trigger_app TEXT,
                    tier_reached INTEGER,
                    dismissed BOOLEAN,
                    FOREIGN KEY(session_id) REFERENCES sessions(id)
                );

                CREATE TABLE IF NOT EXISTS daily_summaries (
                    date DATE PRIMARY KEY,
                    focus_ratio REAL,
                    peak_window TEXT,
                    distraction_count INTEGER,
                    total_score REAL,
                    total_focus_min REAL,
                    longest_streak_min REAL
                );

                CREATE TABLE IF NOT EXISTS blocklist (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    domain TEXT UNIQUE NOT NULL,
                    reason TEXT,
                    active INTEGER DEFAULT 1,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS whitelist (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    domain TEXT UNIQUE NOT NULL,
                    category TEXT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS learned_patterns (
                    domain TEXT NOT NULL,
                    label TEXT NOT NULL,
                    count INTEGER DEFAULT 0,
                    total INTEGER DEFAULT 0,
                    last_seen DATETIME DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (domain, label)
                );

                CREATE TABLE IF NOT EXISTS page_summaries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT,
                    title TEXT,
                    summary TEXT,
                    tags TEXT,
                    tip TEXT,
                    source TEXT,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS user_config (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );

                CREATE TABLE IF NOT EXISTS badges (
                    badge_id   TEXT PRIMARY KEY,
                    unlocked_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS timeline_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                    label TEXT,
                    score REAL,
                    context_switches INTEGER DEFAULT 0,
                    tab_count INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS blocked_apps (
                    process TEXT PRIMARY KEY,
                    active INTEGER DEFAULT 1,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );

                -- Seconds focused / neutral / distracted per planned DayForge
                -- block (or "Unplanned"), per day and local hour.
                DROP TABLE IF EXISTS plan_focus;
                CREATE TABLE IF NOT EXISTS plan_focus_hourly (
                    date TEXT NOT NULL,
                    hour INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    category TEXT DEFAULT '',
                    focus_sec REAL DEFAULT 0,
                    neutral_sec REAL DEFAULT 0,
                    distraction_sec REAL DEFAULT 0,
                    PRIMARY KEY (date, hour, title)
                );

                -- Which site took distracted time from which planned block.
                CREATE TABLE IF NOT EXISTS plan_distractions (
                    date TEXT NOT NULL,
                    title TEXT NOT NULL,
                    category TEXT DEFAULT '',
                    site TEXT NOT NULL,
                    seconds REAL DEFAULT 0,
                    PRIMARY KEY (date, title, site)
                );

                CREATE TABLE IF NOT EXISTS block_schedules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    domain TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    days TEXT NOT NULL,
                    active INTEGER DEFAULT 1,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );
            """)
            conn.commit()
        self._migrate_db()   # add any new columns to pre-existing databases

    # ── Sessions ──────────────────────────────────────────────────────────────

    def create_session(self, mode: str) -> int:
        with self._conn() as conn:
            c = conn.cursor()
            c.execute("INSERT INTO sessions (final_score, mode) VALUES (500.0, ?)", (mode,))
            conn.commit()
            return c.lastrowid

    def close_session(self, session_id: int, final_score: float):
        with self._conn() as conn:
            c = conn.cursor()
            c.execute("""
                UPDATE sessions
                SET end_time = CURRENT_TIMESTAMP,
                    duration_min = CAST((julianday('now') - julianday(start_time)) * 1440 AS INTEGER),
                    final_score = ?
                WHERE id = ?
            """, (final_score, session_id))
            conn.commit()

    # ── Activity events ───────────────────────────────────────────────────────

    def insert_activity_event(self, session_id: int, app_name: str, url: str,
                               label: str, score_delta: float):
        with self._conn() as conn:
            conn.execute("""
                INSERT INTO activity_events (session_id, app_name, url, label, score_delta)
                VALUES (?, ?, ?, ?, ?)
            """, (session_id, app_name, url, label, score_delta))
            conn.commit()

    def insert_browser_event(self, session_id: int, url: str, title: str,
                              time_spent_sec: float, label: str):
        with self._conn() as conn:
            conn.execute("""
                INSERT INTO browser_events (session_id, url, title, time_spent_sec, label)
                VALUES (?, ?, ?, ?, ?)
            """, (session_id, url, title, time_spent_sec, label))
            conn.commit()

    def get_recent_events(self, session_id: int, limit: int = 60) -> list:
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT label, score_delta, timestamp FROM activity_events
                WHERE session_id = ? ORDER BY id DESC LIMIT ?
            """, (session_id, limit)).fetchall()
            return [dict(r) for r in rows]

    # ── Distraction events ────────────────────────────────────────────────────

    def insert_distraction_event(self, session_id: int, trigger_app: str,
                                  tier: int, dismissed: bool = False):
        with self._conn() as conn:
            conn.execute("""
                INSERT INTO distraction_events (session_id, trigger_app, tier_reached, dismissed)
                VALUES (?, ?, ?, ?)
            """, (session_id, trigger_app, tier, dismissed))
            conn.commit()

    # ── Daily summaries ───────────────────────────────────────────────────────

    def upsert_daily_summary(self, focus_ratio: float, peak_window: str,
                              distraction_count: int, total_score: float,
                              total_focus_min: float, longest_streak_min: float):
        today = date.today().isoformat()
        with self._conn() as conn:
            conn.execute("""
                INSERT INTO daily_summaries
                    (date, focus_ratio, peak_window, distraction_count, total_score,
                     total_focus_min, longest_streak_min)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(date) DO UPDATE SET
                    focus_ratio = excluded.focus_ratio,
                    peak_window = excluded.peak_window,
                    distraction_count = excluded.distraction_count,
                    total_score = excluded.total_score,
                    total_focus_min = excluded.total_focus_min,
                    longest_streak_min = excluded.longest_streak_min
            """, (today, focus_ratio, peak_window, distraction_count,
                  total_score, total_focus_min, longest_streak_min))
            conn.commit()

    # ── Blocklist / Whitelist ─────────────────────────────────────────────────

    def get_blocklist(self) -> list:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, domain, reason, active, created_at FROM blocklist ORDER BY id DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def add_to_blocklist(self, domain: str, reason: str = "") -> int:
        with self._conn() as conn:
            c = conn.cursor()
            c.execute("""
                INSERT INTO blocklist (domain, reason) VALUES (?, ?)
                ON CONFLICT(domain) DO UPDATE SET active=1, reason=excluded.reason
            """, (domain, reason))
            conn.commit()
            return c.lastrowid

    def remove_from_blocklist(self, domain: str):
        with self._conn() as conn:
            conn.execute("UPDATE blocklist SET active=0 WHERE domain=?", (domain,))
            conn.commit()

    def get_active_blocklist_domains(self) -> list:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT domain FROM blocklist WHERE active=1"
            ).fetchall()
            return [r["domain"] for r in rows]

    def get_whitelist(self) -> list:
        with self._conn() as conn:
            rows = conn.execute("SELECT domain, category FROM whitelist").fetchall()
            return [dict(r) for r in rows]

    def add_to_whitelist(self, domain: str, category: str = ""):
        with self._conn() as conn:
            conn.execute("""
                INSERT INTO whitelist (domain, category) VALUES (?, ?)
                ON CONFLICT(domain) DO UPDATE SET category=excluded.category
            """, (domain, category))
            conn.commit()

    # ── Blocked applications ──────────────────────────────────────────────────

    def get_blocked_apps(self) -> list:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT process FROM blocked_apps WHERE active=1 ORDER BY process"
            ).fetchall()
            return [r["process"] for r in rows]

    def add_blocked_app(self, process: str):
        with self._conn() as conn:
            conn.execute("""
                INSERT INTO blocked_apps (process) VALUES (?)
                ON CONFLICT(process) DO UPDATE SET active=1
            """, (process,))
            conn.commit()

    def remove_blocked_app(self, process: str):
        with self._conn() as conn:
            conn.execute("UPDATE blocked_apps SET active=0 WHERE process=?", (process,))
            conn.commit()

    # ── Scheduled blocks ──────────────────────────────────────────────────────

    def get_schedules(self) -> list:
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT id, domain, start_time, end_time, days
                FROM block_schedules WHERE active=1 ORDER BY id DESC
            """).fetchall()
            return [dict(r) for r in rows]

    def add_schedule(self, domain: str, start_time: str, end_time: str, days: str) -> int:
        with self._conn() as conn:
            c = conn.cursor()
            c.execute("""
                INSERT INTO block_schedules (domain, start_time, end_time, days)
                VALUES (?, ?, ?, ?)
            """, (domain, start_time, end_time, days))
            conn.commit()
            return c.lastrowid

    def remove_schedule(self, sched_id: int):
        with self._conn() as conn:
            conn.execute("UPDATE block_schedules SET active=0 WHERE id=?", (sched_id,))
            conn.commit()

    # ── Adaptive learning ─────────────────────────────────────────────────────

    def upsert_learned_pattern(self, domain: str, label: str, count: int, total: int):
        with self._conn() as conn:
            conn.execute("""
                INSERT INTO learned_patterns (domain, label, count, total, last_seen)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(domain, label) DO UPDATE SET
                    count = count + ?,
                    total = total + ?,
                    last_seen = CURRENT_TIMESTAMP
            """, (domain, label, count, total, count, total))
            conn.commit()

    def get_learned_patterns(self) -> list:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT domain, label, count, total FROM learned_patterns"
            ).fetchall()
            return [(r["domain"], r["label"], r["count"], r["total"]) for r in rows]

    # ── Page summaries ────────────────────────────────────────────────────────

    def insert_page_summary(self, url: str, title: str, summary: str,
                             tags: list, tip: str, source: str):
        with self._conn() as conn:
            conn.execute("""
                INSERT INTO page_summaries (url, title, summary, tags, tip, source)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (url, title, summary, ",".join(tags), tip, source))
            conn.commit()

    def get_recent_summaries(self, limit: int = 5) -> list:
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT url, title, summary, tags, tip, source, timestamp
                FROM page_summaries ORDER BY id DESC LIMIT ?
            """, (limit,)).fetchall()
            return [dict(r) for r in rows]

    # ── Dashboard analytics ───────────────────────────────────────────────────

    def get_today_stats(self) -> dict:
        today = date.today().isoformat()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM daily_summaries WHERE date=?", (today,)
            ).fetchone()
            if row:
                return dict(row)

            # Compute on the fly from today's events
            rows = conn.execute("""
                SELECT label, score_delta FROM activity_events
                WHERE DATE(timestamp) = ?
            """, (today,)).fetchall()

            if not rows:
                return {"focus_ratio": 0, "distraction_count": 0, "total_score": 500,
                        "total_focus_min": 0, "longest_streak_min": 0, "date": today}

            total = len(rows)
            focus = sum(1 for r in rows if r["label"] in ("DEEP_FOCUS", "STUDY"))
            distract = sum(1 for r in rows if r["label"] == "DISTRACTION")
            total_score = sum(r["score_delta"] for r in rows) + 500
            focus_min = (focus * 2) / 60  # 2s per event

            return {
                "date": today,
                "focus_ratio": round(focus / total, 2) if total else 0,
                "distraction_count": distract,
                "total_score": round(total_score, 1),
                "total_focus_min": round(focus_min, 1),
                "longest_streak_min": 0
            }

    def get_weekly_stats(self) -> list:
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT DATE(timestamp) as day,
                       COUNT(*) as total_events,
                       SUM(CASE WHEN label IN ('DEEP_FOCUS','STUDY') THEN 1 ELSE 0 END) as focus_events,
                       SUM(CASE WHEN label='DISTRACTION' THEN 1 ELSE 0 END) as distract_events,
                       SUM(score_delta) as score_sum
                FROM activity_events
                WHERE timestamp >= DATE('now', '-7 days')
                GROUP BY day ORDER BY day ASC
            """).fetchall()
            return [dict(r) for r in rows]

    def get_hourly_heatmap(self) -> list:
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT strftime('%H', timestamp) as hour,
                       strftime('%w', timestamp) as dow,
                       AVG(CASE WHEN label IN ('DEEP_FOCUS','STUDY') THEN 1.0 ELSE 0.0 END) as focus_ratio
                FROM activity_events
                WHERE timestamp >= DATE('now', '-30 days')
                GROUP BY hour, dow
            """).fetchall()
            return [dict(r) for r in rows]

    def get_top_distractions(self, limit: int = 10) -> list:
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT url, COUNT(*) as hits
                FROM activity_events
                WHERE label='DISTRACTION' AND url != ''
                GROUP BY url ORDER BY hits DESC LIMIT ?
            """, (limit,)).fetchall()
            return [dict(r) for r in rows]

    def get_score_history(self, hours: int = 2) -> list:
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT timestamp, score_delta, label
                FROM activity_events
                WHERE timestamp >= DATETIME('now', ? )
                ORDER BY timestamp ASC
            """, (f'-{hours} hours',)).fetchall()
            # Reconstruct running score
            running = 500.0
            result = []
            for r in rows:
                running = max(0, min(1000, running + r["score_delta"]))
                result.append({
                    "timestamp": r["timestamp"],
                    "score": round(running, 1),
                    "label": r["label"]
                })
            return result

    # ── Retention and deletion ───────────────────────────────────────────────

    # Tables that record what the user did, with the column that dates each row.
    # Settings (blocklist, whitelist, blocked apps, schedules, config) are not history.
    # ── DayForge planner link ─────────────────────────────────────────────────

    def add_plan_focus(self, title: str, category: str, bucket: str, seconds: float,
                       site: str = "", now: datetime | None = None):
        """Book `seconds` of activity against a planned block; a distracted second
        also records which site it went to."""
        now = now or datetime.now()
        day, hour = now.date().isoformat(), now.hour
        col = {"focus": "focus_sec", "neutral": "neutral_sec",
               "distraction": "distraction_sec"}[bucket]
        title, category = title[:200], category[:32]
        with self._conn() as conn:
            conn.execute(f"""
                INSERT INTO plan_focus_hourly (date, hour, title, category, {col})
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(date, hour, title) DO UPDATE
                SET {col} = {col} + excluded.{col}, category = excluded.category
            """, (day, hour, title, category, seconds))
            if bucket == "distraction" and site:
                conn.execute("""
                    INSERT INTO plan_distractions (date, title, category, site, seconds)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(date, title, site) DO UPDATE SET seconds = seconds + excluded.seconds
                """, (day, title, category, site[:100], seconds))

    def get_block_summary(self, title: str, day: str | None = None) -> dict:
        """Measured minutes for one planned block today."""
        day = day or date.today().isoformat()
        with self._conn() as conn:
            r = conn.execute("""
                SELECT COALESCE(SUM(focus_sec), 0) f, COALESCE(SUM(neutral_sec), 0) n,
                       COALESCE(SUM(distraction_sec), 0) d
                FROM plan_focus_hourly WHERE date = ? AND title = ?
            """, (day, title)).fetchone()
        return {"focus_min": round(r["f"] / 60, 1), "neutral_min": round(r["n"] / 60, 1),
                "distraction_min": round(r["d"] / 60, 1)}

    def plan_rows(self, days: int, today: str | None = None) -> list:
        """plan_focus_hourly rows of the last `days` days (including today)."""
        today = today or date.today().isoformat()
        with self._conn() as conn:
            return [dict(r) for r in conn.execute("""
                SELECT * FROM plan_focus_hourly
                WHERE date > DATE(?, ?) AND date <= ?
            """, (today, f"-{days} days", today))]

    def plan_distraction_rows(self, days: int, today: str | None = None) -> list:
        today = today or date.today().isoformat()
        with self._conn() as conn:
            return [dict(r) for r in conn.execute("""
                SELECT category, site, SUM(seconds) AS seconds FROM plan_distractions
                WHERE date > DATE(?, ?) AND date <= ?
                GROUP BY category, site
            """, (today, f"-{days} days", today))]

    def get_planner_stats(self, day: str | None = None) -> dict:
        """What the planner shows: measured focus for the day per planned block,
        per hour and what distracted most; a 7-day report; and coach suggestions.
        Days and hours are local time (SQLite stores CURRENT_TIMESTAMP in UTC)."""
        from core.coach import suggestions, weekly_report
        day = day or date.today().isoformat()
        with self._conn() as conn:
            blocks = [dict(r) for r in conn.execute("""
                SELECT title, MAX(category) AS category,
                       ROUND(SUM(focus_sec) / 60.0, 1)       AS focus_min,
                       ROUND(SUM(neutral_sec) / 60.0, 1)     AS neutral_min,
                       ROUND(SUM(distraction_sec) / 60.0, 1) AS distraction_min
                FROM plan_focus_hourly WHERE date = ?
                GROUP BY title
                ORDER BY SUM(focus_sec + neutral_sec + distraction_sec) DESC
            """, (day,))]
            hourly = [dict(r) for r in conn.execute("""
                SELECT CAST(strftime('%H', timestamp, 'localtime') AS INTEGER) AS hour,
                       ROUND(SUM(CASE WHEN label IN ('DEEP_FOCUS','STUDY') THEN 2 ELSE 0 END) / 60.0, 1) AS focus_min,
                       ROUND(SUM(CASE WHEN label = 'DISTRACTION' THEN 2 ELSE 0 END) / 60.0, 1) AS distraction_min
                FROM activity_events WHERE DATE(timestamp, 'localtime') = ?
                GROUP BY hour ORDER BY hour
            """, (day,))]
            top = [dict(r) for r in conn.execute("""
                SELECT trigger_app AS title, ROUND(COUNT(*) * 2 / 60.0, 1) AS minutes
                FROM distraction_events
                WHERE DATE(timestamp, 'localtime') = ? AND trigger_app != ''
                GROUP BY trigger_app ORDER BY COUNT(*) DESC LIMIT 5
            """, (day,))]
        total = {k: round(sum(b[k] for b in blocks), 1)
                 for k in ("focus_min", "neutral_min", "distraction_min")}
        rows14 = self.plan_rows(14, day)
        sites7 = self.plan_distraction_rows(7, day)
        return {"date": day, **total, "blocks": blocks, "hourly": hourly,
                "top_distractions": top,
                "week": weekly_report(self.plan_rows(7, day), rows14, day),
                "coach": suggestions(rows14, sites7)}

    HISTORY_TABLES = {
        "activity_events":    "timestamp",
        "browser_events":     "timestamp",
        "distraction_events": "timestamp",
        "page_summaries":     "timestamp",
        "timeline_events":    "timestamp",
        "daily_summaries":    "date",
        "learned_patterns":   "last_seen",
        "sessions":           "start_time",
        "badges":             "unlocked_at",
        "plan_focus_hourly":  "date",
        "plan_distractions":  "date",
    }

    def purge_older_than(self, days: int) -> int:
        """Delete history older than `days` days. Returns the number of rows removed."""
        removed = 0
        with self._conn() as conn:
            for table, col in self.HISTORY_TABLES.items():
                if table == "badges":
                    continue   # achievements are kept until the user deletes everything
                cur = conn.execute(
                    f"DELETE FROM {table} WHERE {col} < DATETIME('now', ?)", (f"-{int(days)} days",))
                removed += cur.rowcount
            conn.commit()
        return removed

    def delete_all_history(self) -> int:
        """'Delete all my data': every history table emptied. Settings are kept."""
        removed = 0
        with self._conn() as conn:
            for table in self.HISTORY_TABLES:
                removed += conn.execute(f"DELETE FROM {table}").rowcount
            conn.commit()
        # Deleted rows stay readable in free pages until the file is rewritten.
        # In WAL mode VACUUM writes the new file into the log first, so the
        # checkpoint afterwards is what actually replaces the old pages (and empties the log).
        conn.execute("VACUUM")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return removed

    def get_recent_sessions(self, limit: int = 10) -> list:
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT id, start_time, end_time, duration_min, final_score, mode
                FROM sessions ORDER BY id DESC LIMIT ?
            """, (limit,)).fetchall()
            return [dict(r) for r in rows]

    # ── Achievements ─────────────────────────────────────────────────────────

    def unlock_badge(self, badge_id: str):
        with self._conn() as conn:
            conn.execute("""
                INSERT OR IGNORE INTO badges (badge_id) VALUES (?)
            """, (badge_id,))
            conn.commit()

    def get_unlocked_badge_ids(self) -> list:
        with self._conn() as conn:
            rows = conn.execute("SELECT badge_id FROM badges").fetchall()
            return [r["badge_id"] for r in rows]

    def get_all_badges(self) -> list:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT badge_id, unlocked_at FROM badges ORDER BY unlocked_at DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    # ── Timeline ──────────────────────────────────────────────────────────────

    def insert_timeline_event(self, label: str, score: float,
                               context_switches: int = 0, tab_count: int = 0):
        with self._conn() as conn:
            conn.execute("""
                INSERT INTO timeline_events (label, score, context_switches, tab_count)
                VALUES (?, ?, ?, ?)
            """, (label, score, context_switches, tab_count))
            conn.commit()

    def get_today_timeline(self) -> list:
        today = date.today().isoformat()
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT timestamp, label, score, context_switches, tab_count
                FROM timeline_events
                WHERE DATE(timestamp) = ?
                ORDER BY timestamp ASC
            """, (today,)).fetchall()
            return [dict(r) for r in rows]

    def get_focus_forecast(self) -> list:
        """Return average focus ratio per hour-of-day from last 30 days."""
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT CAST(strftime('%H', timestamp) AS INTEGER) as hour,
                       AVG(CASE WHEN label IN ('DEEP_FOCUS','STUDY') THEN 1.0 ELSE 0.0 END) as focus_ratio,
                       COUNT(*) as samples
                FROM timeline_events
                WHERE timestamp >= DATETIME('now', '-30 days')
                GROUP BY hour
                ORDER BY hour ASC
            """).fetchall()
            return [dict(r) for r in rows]

    def get_personal_records(self) -> dict:
        with self._conn() as conn:
            best_score = conn.execute(
                "SELECT MAX(final_score) as v FROM sessions"
            ).fetchone()
            longest_session = conn.execute(
                "SELECT MAX(duration_min) as v FROM sessions WHERE duration_min IS NOT NULL"
            ).fetchone()
            total_focus = conn.execute(
                "SELECT SUM(total_focus_min) as v FROM daily_summaries"
            ).fetchone()
            badge_count = conn.execute(
                "SELECT COUNT(*) as v FROM badges"
            ).fetchone()
            return {
                "best_score":     int(best_score["v"] or 0),
                "longest_session_min": int(longest_session["v"] or 0),
                "total_focus_hours": round((total_focus["v"] or 0) / 60, 1),
                "badges_unlocked": badge_count["v"] or 0
            }

    # ── Config ────────────────────────────────────────────────────────────────

    def get_config(self, key: str, default: str = "") -> str:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT value FROM user_config WHERE key=?", (key,)
            ).fetchone()
            return row["value"] if row else default

    def set_config(self, key: str, value: str):
        with self._conn() as conn:
            conn.execute("""
                INSERT INTO user_config (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
            """, (key, value))
            conn.commit()
