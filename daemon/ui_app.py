import sys
import json
import websocket
import threading
import time
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QComboBox, QSpinBox, QDialog,
    QDialogButtonBox, QFormLayout, QSizePolicy
)
from PyQt6.QtCore import Qt, pyqtSignal, QObject, QTimer, QRect
from PyQt6.QtGui import QColor, QPainter, QPen, QFont, QScreen

from network.auth import load_or_create_token

MODES = ["Balanced", "Deep", "Exam", "Pomodoro", "Light"]


# ── Pomodoro setup dialog ──────────────────────────────────────────────────────

class PomodoroSetupDialog(QDialog):
    """Ask the user for work / break durations before starting Pomodoro."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Pomodoro Setup")
        self.setFixedSize(320, 180)
        self.setStyleSheet("background:#12121a; color:#fff; font-family:monospace;")

        form = QFormLayout(self)
        form.setSpacing(14)
        form.setContentsMargins(20, 20, 20, 20)

        lbl_style = "color:#aaa; font-size:12px;"
        spin_style = ("QSpinBox{background:#1e1e2e;color:#fff;border:1px solid #333;"
                      "border-radius:4px;padding:6px;font-size:13px;}"
                      "QSpinBox::up-button,QSpinBox::down-button{width:18px;}")

        self.work_spin = QSpinBox()
        self.work_spin.setRange(5, 120)
        self.work_spin.setValue(25)
        self.work_spin.setSuffix(" min")
        self.work_spin.setStyleSheet(spin_style)

        self.break_spin = QSpinBox()
        self.break_spin.setRange(1, 30)
        self.break_spin.setValue(5)
        self.break_spin.setSuffix(" min")
        self.break_spin.setStyleSheet(spin_style)

        work_lbl  = QLabel("Focus block:")
        break_lbl = QLabel("Short break:")
        work_lbl.setStyleSheet(lbl_style)
        break_lbl.setStyleSheet(lbl_style)

        form.addRow(work_lbl,  self.work_spin)
        form.addRow(break_lbl, self.break_spin)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        btns.setStyleSheet(
            "QPushButton{background:#4A90E2;color:#fff;border-radius:4px;"
            "padding:6px 16px;font-size:12px;}"
            "QPushButton:hover{background:#357ABD;}"
        )
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        form.addRow(btns)

    @property
    def work_minutes(self) -> int:
        return self.work_spin.value()

    @property
    def break_minutes(self) -> int:
        return self.break_spin.value()


# ── WS signal bridge ───────────────────────────────────────────────────────────

class WsSignalBridge(QObject):
    update_signal = pyqtSignal(dict)


# ── Hard-block overlay ─────────────────────────────────────────────────────────

class BlockOverlay(QWidget):
    """Focus-lock card shown at tier 4. It used to cover the whole screen, stay on
    top and accept nothing but a typed phrase, which felt like a frozen PC. It is
    now a centred card: type the phrase, click Unlock, or press Esc."""

    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        # Cooldown: after dismissal, block re-trigger for 65 seconds
        self._cooldown_active = False
        self._cooldown_timer  = QTimer(self)
        self._cooldown_timer.setSingleShot(True)
        self._cooldown_timer.timeout.connect(self._end_cooldown)

        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(20)

        self.msg = QLabel("⛔  FOCUS LOCK")
        self.msg.setStyleSheet(
            "color:#E74C3C;font-size:46px;font-weight:bold;"
            "font-family:monospace;background:transparent;"
        )
        self.msg.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.sub = QLabel("You drifted into a distraction.")
        self.sub.setStyleSheet("color:#aaa;font-size:17px;background:transparent;")
        self.sub.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.hint = QLabel("Type  \"I choose to focus\"  and press Enter  ·  Esc to close")
        self.hint.setStyleSheet("color:#555;font-size:12px;background:transparent;")
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.input_box = QLineEdit()
        self.input_box.setPlaceholderText("I choose to focus")
        self.input_box.setStyleSheet(
            "font-size:18px;padding:14px;border-radius:8px;"
            "background:#1e1e2e;color:#fff;border:2px solid #333;"
        )
        self.input_box.setFixedWidth(500)
        # ── CRITICAL FIX: connect Enter key ──────────────────────────────────
        self.input_box.returnPressed.connect(self.check_unlock)

        self.btn = QPushButton("Unlock")
        self.btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn.setStyleSheet(
            "font-size:17px;padding:13px;background:#4A90E2;color:#fff;"
            "border-radius:8px;font-weight:bold;"
        )
        self.btn.setFixedWidth(500)
        self.btn.clicked.connect(self.check_unlock)

        layout.addWidget(self.msg)
        layout.addWidget(self.sub)
        layout.addSpacing(10)
        layout.addWidget(self.hint)
        layout.addWidget(self.input_box)
        layout.addWidget(self.btn)
        self.hide()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(10, 10, 20, 240))
        p.setPen(QColor("#E74C3C"))
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 14, 14)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.input_box.setText("focus")     # Esc always lets you out
            self.check_unlock()
        else:
            super().keyPressEvent(event)

    def trigger(self, message: str):
        """Show overlay. No-op during post-dismiss cooldown."""
        if self._cooldown_active:
            return
        self.sub.setText(message)
        self.input_box.clear()
        # A card in the middle of the primary screen, not a full-screen wall
        screen: QRect = QApplication.primaryScreen().availableGeometry()
        w, h = 620, 330
        self.setGeometry(screen.x() + (screen.width() - w) // 2,
                         screen.y() + (screen.height() - h) // 2, w, h)
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.input_box.setFocus()

    def check_unlock(self):
        text = self.input_box.text().strip().lower()
        if "focus" in text:
            # ── CRITICAL FIX: showNormal() before hide() ─────────────────────
            self.showNormal()
            self.hide()
            self.input_box.clear()
            # Start cooldown so queued WS messages cannot immediately re-trigger
            self._cooldown_active = True
            self._cooldown_timer.start(65_000)   # 65 seconds
            if hasattr(self, 'main_hud'):
                self.main_hud.send_dismiss_to_backend()

    def _end_cooldown(self):
        self._cooldown_active = False


# ── Custom focus timer dialog ─────────────────────────────────────────────────

class FocusTimerDialog(QDialog):
    """Let the user set a custom focus + break cycle independent of Pomodoro mode."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Set Focus Timer")
        self.setFixedSize(310, 175)
        self.setStyleSheet("background:#12121a;color:#fff;font-family:monospace;")

        form = QFormLayout(self)
        form.setSpacing(12)
        form.setContentsMargins(20, 18, 20, 18)

        spin_style = ("QSpinBox{background:#1e1e2e;color:#fff;border:1px solid #333;"
                      "border-radius:4px;padding:5px;font-size:13px;}"
                      "QSpinBox::up-button,QSpinBox::down-button{width:18px;}")
        lbl = "color:#aaa;font-size:12px;"

        self.focus_spin = QSpinBox()
        self.focus_spin.setRange(1, 240)
        self.focus_spin.setValue(25)
        self.focus_spin.setSuffix(" min")
        self.focus_spin.setStyleSheet(spin_style)

        self.break_spin = QSpinBox()
        self.break_spin.setRange(1, 60)
        self.break_spin.setValue(5)
        self.break_spin.setSuffix(" min")
        self.break_spin.setStyleSheet(spin_style)

        fl = QLabel("Focus for:")
        bl = QLabel("Then break:")
        fl.setStyleSheet(lbl)
        bl.setStyleSheet(lbl)

        form.addRow(fl, self.focus_spin)
        form.addRow(bl, self.break_spin)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        btns.setStyleSheet(
            "QPushButton{background:#2ECC71;color:#000;border-radius:4px;"
            "padding:5px 14px;font-size:12px;font-weight:bold;}"
            "QPushButton:hover{background:#27AE60;}"
        )
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        form.addRow(btns)

    @property
    def focus_minutes(self) -> int:
        return self.focus_spin.value()

    @property
    def break_minutes(self) -> int:
        return self.break_spin.value()


# ── Main HUD ──────────────────────────────────────────────────────────────────

class IFDMS_HUD(QWidget):
    """Compact always-on-top HUD — 260 × 220 px, pinned to bottom-right."""

    _WINDOW_STYLE_NORMAL = "color:#AAAAAA;font-size:10px;"
    _WINDOW_STYLE_WARN   = "color:#E74C3C;font-size:10px;font-weight:bold;"

    def __init__(self):
        super().__init__()
        self.bridge = WsSignalBridge()
        self.bridge.update_signal.connect(self.update_ui)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(260, 220)

        self.block_overlay = BlockOverlay()
        self.block_overlay.main_hud = self
        self.ws_conn       = None
        self.current_color = QColor("#4A90E2")
        self._score        = 500
        self._minimized    = False

        # ── Pomodoro / custom timer countdown state ───────────────────────────
        self._timer_remaining = 0       # seconds left in current phase
        self._timer_phase     = ""      # "focus" | "break" | ""
        self._timer_round     = 0
        self._custom_break_min = 5      # saved from last FocusTimerDialog

        # 1-second tick for countdown display
        self._countdown_timer = QTimer(self)
        self._countdown_timer.setInterval(1000)
        self._countdown_timer.timeout.connect(self._tick_countdown)

        # Auto-clear warning label after 8 s
        self._warn_clear_timer = QTimer(self)
        self._warn_clear_timer.setSingleShot(True)
        self._warn_clear_timer.timeout.connect(self._clear_window_warning)

        self._build_ui()
        self._snap_to_corner()

        self.ws_thread = threading.Thread(target=self._init_ws, daemon=True)
        self.ws_thread.start()

    # ── UI construction ───────────────────────────────────────────────────────

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(3)

        # ── Title row ────────────────────────────────────────────────────────
        title_row = QHBoxLayout()
        title_lbl = QLabel("⚡ DayForge")
        title_lbl.setStyleSheet("color:#4A90E2;font-weight:bold;font-size:12px;letter-spacing:2px;")
        min_btn = QPushButton("—")
        min_btn.setFixedSize(22, 16)
        min_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        min_btn.setStyleSheet(
            "QPushButton{background:transparent;color:#555;border:none;font-size:14px;}"
            "QPushButton:hover{color:#fff;}"
        )
        min_btn.clicked.connect(self._toggle_minimized)
        title_row.addWidget(title_lbl)
        title_row.addStretch()
        title_row.addWidget(min_btn)
        layout.addLayout(title_row)

        # ── Score + label ─────────────────────────────────────────────────────
        score_row = QHBoxLayout()
        self.score_label = QLabel("500")
        self.score_label.setStyleSheet("color:#fff;font-weight:bold;font-size:36px;font-family:monospace;")
        self.intent_label = QLabel("STARTING")
        self.intent_label.setStyleSheet("color:#4A90E2;font-weight:bold;font-size:11px;letter-spacing:1px;")
        self.intent_label.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        score_row.addWidget(self.score_label)
        score_row.addSpacing(6)
        score_row.addWidget(self.intent_label)
        score_row.addStretch()
        layout.addLayout(score_row)

        # ── Streak ────────────────────────────────────────────────────────────
        self.streak_label = QLabel("Streak: 0 min")
        self.streak_label.setStyleSheet("color:#666;font-size:9px;")
        layout.addWidget(self.streak_label)

        # ── Window / warning label  (FIX: style reset on every state_update) ──
        self.window_label = QLabel("")
        self.window_label.setStyleSheet(self._WINDOW_STYLE_NORMAL)
        self.window_label.setWordWrap(True)
        layout.addWidget(self.window_label)

        # ── Timer / Pomodoro countdown ────────────────────────────────────────
        self.timer_label = QLabel("")
        self.timer_label.setStyleSheet("color:#F1C40F;font-size:10px;font-family:monospace;")
        self.timer_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.timer_label)

        # ── Mode selector ─────────────────────────────────────────────────────
        mode_row = QHBoxLayout()
        mode_lbl = QLabel("MODE")
        mode_lbl.setStyleSheet("color:#444;font-size:9px;")
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(MODES)
        self.mode_combo.setStyleSheet(
            "QComboBox{background:#1a1a2a;color:#4A90E2;border:1px solid #333;"
            "padding:3px;border-radius:3px;font-size:10px;}"
            "QComboBox::drop-down{border:none;}"
            "QComboBox QAbstractItemView{background:#1a1a2a;color:#fff;}"
        )
        self.mode_combo.currentTextChanged.connect(self._on_mode_change)
        mode_row.addWidget(mode_lbl)
        mode_row.addWidget(self.mode_combo)
        layout.addLayout(mode_row)

        # ── Action buttons row ────────────────────────────────────────────────
        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)

        btn_style = (
            "QPushButton{background:transparent;border:1px solid #333;"
            "color:#666;padding:3px 5px;border-radius:3px;font-size:9px;}"
            "QPushButton:hover{border-color:%s;color:%s;}"
        )

        timer_btn = QPushButton("⏱ Timer")
        timer_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        timer_btn.setStyleSheet(btn_style % ("#2ECC71", "#2ECC71"))
        timer_btn.clicked.connect(self._open_focus_timer)

        reclaim_btn = QPushButton("🧹 Reclaim")
        reclaim_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reclaim_btn.setStyleSheet(btn_style % ("#E74C3C", "#E74C3C"))
        reclaim_btn.clicked.connect(self._reclaim_focus)

        dash_btn = QPushButton("📊 Dashboard")
        dash_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        dash_btn.setStyleSheet(btn_style % ("#4A90E2", "#4A90E2"))
        dash_btn.clicked.connect(self._open_dashboard)

        btn_row.addWidget(timer_btn)
        btn_row.addWidget(reclaim_btn)
        btn_row.addWidget(dash_btn)
        layout.addLayout(btn_row)

    # ── Countdown logic ───────────────────────────────────────────────────────

    def _tick_countdown(self):
        """Called every second to decrement and display remaining time."""
        if self._timer_remaining <= 0:
            self._countdown_timer.stop()
            self._on_timer_phase_end()
            return
        self._timer_remaining -= 1
        self._refresh_timer_label()

    def _refresh_timer_label(self):
        if self._timer_remaining <= 0 and not self._timer_phase:
            self.timer_label.setText("")
            return
        m, s = divmod(self._timer_remaining, 60)
        icon  = {"focus": "🍅", "break": "☕", "long_break": "🌿",
                 "work": "🍅"}.get(self._timer_phase, "⏱")
        phase = {"focus": "FOCUS", "break": "BREAK", "long_break": "LONG BREAK",
                 "work": "FOCUS"}.get(self._timer_phase, self._timer_phase.upper())
        self.timer_label.setText(f"{icon} {phase}  {m:02d}:{s:02d}"
                                 + (f"  R{self._timer_round}" if self._timer_round else ""))

    def _on_timer_phase_end(self):
        """Fires when a custom focus/break phase finishes."""
        if self._timer_phase == "focus":
            self._show_toast("Break time!", f"Take a {self._custom_break_min}‑minute break 🎉")
            # Auto-start break
            self._timer_phase = "break"
            self._timer_remaining = self._custom_break_min * 60
            self._countdown_timer.start()
        elif self._timer_phase == "break":
            self._show_toast("Break over!", "Time to focus again 🎯")
            self._timer_phase = ""
            self._timer_remaining = 0
            self.timer_label.setText("✅ Timer complete")

    def _show_toast(self, title: str, message: str):
        """Fire a Windows toast notification (non-blocking)."""
        try:
            from core.notifier import Notifier
            Notifier().notify(title, message, tag="custom_timer", duration=8)
        except Exception:
            pass

    # ── UI actions ────────────────────────────────────────────────────────────

    def _open_focus_timer(self):
        dlg = FocusTimerDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self._custom_break_min = dlg.break_minutes
        self._timer_phase      = "focus"
        self._timer_remaining  = dlg.focus_minutes * 60
        self._timer_round      = 0
        self._countdown_timer.start()
        self._refresh_timer_label()

    def _reclaim_focus(self):
        """POST to Flask API — bypasses WS relay so the extension always gets the command."""
        import urllib.request as _ur

        def _post():
            try:
                req = _ur.Request(
                    "http://127.0.0.1:5000/api/reclaim",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST"
                )
                _ur.urlopen(req, timeout=3)
            except Exception:
                pass   # backend not ready — silently ignore

        threading.Thread(target=_post, daemon=True).start()
        # Immediate visual feedback while the command is in flight
        self.window_label.setText("🧹 Reclaiming focus…")
        self.window_label.setStyleSheet("color:#E67E22;font-size:10px;")
        self._warn_clear_timer.start(8_000)

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _snap_to_corner(self):
        screen: QRect = QApplication.primaryScreen().availableGeometry()
        self.move(screen.right() - self.width() - 10,
                  screen.bottom() - self.height() - 10)

    def _toggle_minimized(self):
        if not self._minimized:
            self.showMinimized()
            self._minimized = True
        else:
            self.showNormal()
            self._snap_to_corner()
            self._minimized = False

    def _init_ws(self):
        def on_message(ws, message):
            try:
                self.bridge.update_signal.emit(json.loads(message))
            except Exception:
                pass

        websocket.enableTrace(False)
        while True:
            try:
                # The daemon closes any connection whose first message is not
                # this hello with the token it stores in ~/.dayforge/token.
                token = load_or_create_token()
                ws = websocket.WebSocketApp(
                    "ws://127.0.0.1:8765",
                    on_open=lambda ws: ws.send(json.dumps({"type": "hello", "token": token})),
                    on_message=on_message,
                    on_error=lambda ws, e: None,
                    on_close=lambda ws, c, m: None,
                )
                self.ws_conn = ws
                ws.run_forever()
            except Exception:
                pass
            time.sleep(2)

    def send_dismiss_to_backend(self):
        if self.ws_conn:
            try:
                self.ws_conn.send(json.dumps({
                    "type": "user_action",
                    "payload": {"action": "dismiss_overlay"}
                }))
            except Exception:
                pass

    def _send_ws(self, obj: dict):
        if self.ws_conn:
            try:
                self.ws_conn.send(json.dumps(obj))
            except Exception:
                pass

    def _clear_window_warning(self):
        """Reset window label back to normal style (called 8s after a warning)."""
        self.window_label.setStyleSheet(self._WINDOW_STYLE_NORMAL)

    # ── Mode change ───────────────────────────────────────────────────────────

    def _on_mode_change(self, mode: str):
        if mode == "Pomodoro":
            dlg = PomodoroSetupDialog(self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self._send_ws({
                    "type": "set_mode",
                    "payload": {
                        "mode": mode,
                        "pomo_work_min":  dlg.work_minutes,
                        "pomo_break_min": dlg.break_minutes,
                    }
                })
            else:
                self.mode_combo.blockSignals(True)
                self.mode_combo.setCurrentText("Balanced")
                self.mode_combo.blockSignals(False)
                return
        else:
            self._send_ws({"type": "set_mode", "payload": {"mode": mode}})

    # ── Paint ─────────────────────────────────────────────────────────────────

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        bg = QColor("#0d0d14")
        bg.setAlpha(242)
        p.setBrush(bg)
        pen = QPen(self.current_color)
        pen.setWidth(1)
        p.setPen(pen)
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 10, 10)

    # ── WS message handler ────────────────────────────────────────────────────

    def update_ui(self, data: dict):
        t = data.get("type")

        if t == "state_update":
            p = data["payload"]
            self._score = p.get("current_score", 500)
            self.score_label.setText(str(self._score))
            label = p.get("label", "UNKNOWN").replace("_", " ")
            self.intent_label.setText(label)
            color_hex = p.get("ambient_color", "#FFFFFF")
            self.intent_label.setStyleSheet(
                f"color:{color_hex};font-weight:bold;font-size:11px;letter-spacing:1px;"
            )
            self.current_color = QColor(color_hex)
            self.update()
            win = p.get("active_window", "")
            self.window_label.setText(win[:48] + "…" if len(win) > 48 else win)
            # ── FIX: always reset window label style on state_update ──────────
            self.window_label.setStyleSheet(self._WINDOW_STYLE_NORMAL)
            self._warn_clear_timer.stop()     # cancel any pending auto-clear
            risk       = p.get("burnout_risk", "low")
            risk_icon  = {"medium": " ⚠", "high": " 🔥"}.get(risk, "")
            switches   = p.get("context_switches", 0)
            sw_str     = f"  ·  ↔{switches}/m" if switches > 2 else ""
            self.streak_label.setText(
                f"Streak: {p.get('streak_min', 0)} min  ·  Tabs: {p.get('tab_count', 0)}"
                f"{sw_str}{risk_icon}"
            )

        elif t == "trigger_intervention":
            p    = data.get("payload", {})
            tier = p.get("tier", 1)
            msg  = p.get("message", "")
            if tier >= 4:
                self.block_overlay.trigger(msg)
            else:
                # Show warning in window label; auto-clear after 8 s
                self.window_label.setText(f"⚠ {msg}")
                self.window_label.setStyleSheet(self._WINDOW_STYLE_WARN)
                self._warn_clear_timer.start(8_000)

        elif t == "daemon_stopping":
            # The daemon is shutting down: close the HUD with it instead of
            # leaving a window that reconnects forever.
            self.block_overlay.hide()
            QApplication.quit()

        elif t == "pomodoro_phase":
            # ── FIX: start live countdown from the Pomodoro phase message ─────
            p = data.get("payload", {})
            self._timer_phase     = p.get("phase", "work")
            self._timer_remaining = int(p.get("duration_sec", 0))
            self._timer_round     = p.get("round", 1)
            self._countdown_timer.start()
            self._refresh_timer_label()

        elif t == "mode_changed":
            mode = data.get("payload", {}).get("mode", "Balanced")
            idx  = MODES.index(mode) if mode in MODES else 0
            self.mode_combo.blockSignals(True)
            self.mode_combo.setCurrentIndex(idx)
            self.mode_combo.blockSignals(False)
            # Stop Pomodoro countdown if mode left Pomodoro
            if mode != "Pomodoro":
                self._countdown_timer.stop()
                self._timer_phase = ""
                self._timer_remaining = 0
                self.timer_label.setText("")

        elif t == "reclaim_complete":
            closed = data.get("payload", {}).get("closed", 0)
            msg = f"✅ Closed {closed} distracting tab{'s' if closed != 1 else ''}" if closed else "✅ No distracting tabs found"
            self.window_label.setText(msg)
            self.window_label.setStyleSheet("color:#2ECC71;font-size:10px;")
            self._warn_clear_timer.start(6_000)

        elif t == "nudge":
            msg = data.get("payload", {}).get("message", "")
            if msg:
                self.window_label.setText(f"💡 {msg[:50]}")
                self.window_label.setStyleSheet("color:#F1C40F;font-size:10px;")
                self._warn_clear_timer.start(8_000)

        elif t == "loop_detected":
            p      = data.get("payload", {})
            domain = p.get("domain", "a site")
            visits = p.get("visits", 0)
            self.window_label.setText(f"🔄 Loop: {domain} ({visits}×)")
            self.window_label.setStyleSheet(
                "color:#E67E22;font-size:10px;font-weight:bold;"
            )
            self._warn_clear_timer.start(12_000)

        elif t == "burnout_warning":
            self.window_label.setText("🔥 Burnout risk! Take a proper break.")
            self.window_label.setStyleSheet(
                "color:#E74C3C;font-size:10px;font-weight:bold;"
            )
            self._warn_clear_timer.start(15_000)

        elif t == "badge_unlocked":
            p    = data.get("payload", {})
            icon = p.get("icon", "🏆")
            name = p.get("name", "Achievement")
            self.window_label.setText(f"{icon} {name}!")
            self.window_label.setStyleSheet(
                "color:#F1C40F;font-size:10px;font-weight:bold;"
            )
            self._warn_clear_timer.start(8_000)

    # ── Misc ──────────────────────────────────────────────────────────────────

    def _open_dashboard(self):
        import webbrowser
        webbrowser.open("http://127.0.0.1:5000")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.oldPos = event.globalPosition().toPoint()

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.MouseButton.LeftButton:
            delta = event.globalPosition().toPoint() - self.oldPos
            self.move(self.x() + delta.x(), self.y() + delta.y())
            self.oldPos = event.globalPosition().toPoint()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    hud = IFDMS_HUD()
    hud.show()
    sys.exit(app.exec())
