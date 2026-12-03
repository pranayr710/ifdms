// DayForge extension popup

const DASHBOARD_URL = "http://127.0.0.1:5000";

let state = {
  score: 500,
  label: "CONNECTING",
  color: "#4a90e2",
  window: "",
  streak: 0,
  tabCount: 0,
  contextSwitches: 0,
  examMode: false,
  connected: false
};

const colorMap = {
  DEEP_FOCUS: "#2ecc71",
  STUDY: "#2ecc71",
  NEUTRAL: "#f1c40f",
  DRIFT: "#e67e22",
  DISTRACTION: "#e74c3c",
  CONNECTING: "#4a90e2"
};

// ─── Canvas ring ─────────────────────────────────────────────────────────────

function drawRing(score, color) {
  const canvas = document.getElementById("ring");
  const ctx = canvas.getContext("2d");
  const cx = 50, cy = 50, r = 38;
  ctx.clearRect(0, 0, 100, 100);

  // Background ring
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.strokeStyle = "#1e1e2e";
  ctx.lineWidth = 10;
  ctx.stroke();

  // Score arc
  const pct = score / 1000;
  ctx.beginPath();
  ctx.arc(cx, cy, r, -Math.PI / 2, -Math.PI / 2 + pct * Math.PI * 2);
  ctx.strokeStyle = color;
  ctx.lineWidth = 10;
  ctx.lineCap = "round";
  ctx.stroke();
}

// ─── UI update ────────────────────────────────────────────────────────────────

function updateUI() {
  const color = colorMap[state.label] || "#fff";

  document.getElementById("dot").classList.toggle("connected", state.connected);
  document.getElementById("score-val").textContent = state.score;
  document.getElementById("score-val").style.color = color;

  const badge = document.getElementById("intent-badge");
  badge.textContent = state.label.replace(/_/g, " ");
  badge.style.color = color;

  document.getElementById("streak").textContent = `Streak: ${state.streak} min`;
  document.getElementById("window-info").textContent = state.window || "—";
  document.getElementById("tab-count").textContent = state.tabCount;
  document.getElementById("switch-count").textContent = state.contextSwitches;

  drawRing(state.score, color);

  // Exam toggle
  const sw = document.getElementById("exam-switch");
  sw.classList.toggle("on", state.examMode);

  // Cache score for blocked.html
  localStorage.setItem("ifdms_score", state.score);
}

function showAlert(msg, color) {
  const el = document.getElementById("alert-banner");
  el.style.display  = "block";
  el.style.color    = color || "#e74c3c";
  el.style.borderColor = color || "#e74c3c";
  el.style.background  = color ? color + "22" : "#2a1a1a";
  el.textContent    = msg;
  clearTimeout(el._timer);
  el._timer = setTimeout(() => { el.style.display = "none"; }, 8000);
}

// ─── Listen for messages from background ─────────────────────────────────────

chrome.runtime.onMessage.addListener((msg) => {
  const p = msg.payload || {};
  switch (msg.type) {
    case "state_update":
      state.score           = p.current_score    ?? state.score;
      state.label           = p.label            ?? state.label;
      state.window          = p.active_window    ?? state.window;
      state.streak          = p.streak_min       ?? state.streak;
      state.color           = p.ambient_color    ?? state.color;
      state.tabCount        = p.tab_count        ?? state.tabCount;
      state.contextSwitches = p.context_switches ?? state.contextSwitches;
      state.connected = true;
      updateUI();
      break;
    case "loop_detected":
      showAlert(`🔄 Loop detected on ${p.domain} (${p.visits}×)`, "#e67e22");
      break;
    case "burnout_warning":
      showAlert("🔥 Burnout risk! Take a break.", "#e74c3c");
      break;
    case "nudge":
      showAlert(`💡 ${p.message || "Stay focused!"}`, "#f1c40f");
      break;
    case "badge_unlocked":
      showAlert(`${p.icon || "🏆"} ${p.name || "Achievement unlocked!"}`, "#f1c40f");
      break;
    case "reclaim_complete":
      showAlert(
        p.closed ? `✅ Closed ${p.closed} distracting tab(s)` : "✅ No distracting tabs found",
        "#2ecc71"
      );
      break;
  }
});

// Pull latest state from background on open
chrome.storage.local.get("last_state", (res) => {
  if (res.last_state) {
    const p = res.last_state;
    state.score           = p.current_score    ?? 500;
    state.label           = p.label            ?? "NEUTRAL";
    state.window          = p.active_window    ?? "";
    state.streak          = p.streak_min       ?? 0;
    state.tabCount        = p.tab_count        ?? 0;
    state.contextSwitches = p.context_switches ?? 0;
    state.connected = true;
    updateUI();
  } else {
    updateUI();
  }
});

// ─── Mode buttons ─────────────────────────────────────────────────────────────

document.querySelectorAll(".mode-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".mode-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    chrome.runtime.sendMessage({ type: "set_mode", payload: { mode: btn.dataset.mode } });
  });
});

// ─── Exam toggle ─────────────────────────────────────────────────────────────

document.getElementById("exam-toggle").addEventListener("click", () => {
  state.examMode = !state.examMode;
  chrome.runtime.sendMessage({
    type: "exam_mode_toggle",
    payload: { enabled: state.examMode }
  });
  updateUI();
});

// ─── Reclaim Focus button ─────────────────────────────────────────────────────

document.getElementById("reclaim-btn").addEventListener("click", () => {
  // PRIMARY: message background directly — closes tabs instantly with no
  // Flask→WS round-trip. Works even when the backend is offline.
  chrome.runtime.sendMessage({ type: "reclaim_focus_direct" });
  showAlert("🧹 Reclaiming focus…", "#e67e22");

  // SECONDARY: also notify the daemon for logging (fire-and-forget, non-blocking)
  chrome.storage.local.get("daemon_token", ({ daemon_token }) => {
    if (!daemon_token) return;
    fetch(`${DASHBOARD_URL}/api/reclaim`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-DayForge-Token": daemon_token },
      body: "{}"
    }).catch(() => {});
  });
});

// ─── Pairing with the daemon ─────────────────────────────────────────────────

const PAIR_TEXT = {
  unpaired:   "Not paired. Enter the code shown on the dashboard.",
  pairing:    "Pairing…",
  wrong_code: "That code was wrong or expired. Check the dashboard and try again.",
};

function showPairState(s) {
  const box = document.getElementById("pair-box");
  box.style.display = s === "paired" ? "none" : "block";
  document.getElementById("pair-status").textContent = PAIR_TEXT[s] || PAIR_TEXT.unpaired;
}

chrome.storage.local.get("pair_state", ({ pair_state }) => showPairState(pair_state || "unpaired"));
chrome.runtime.onMessage.addListener((msg) => {
  if (msg.type === "pair_state") showPairState(msg.payload?.state);
});
document.getElementById("pair-btn").addEventListener("click", () => {
  const code = document.getElementById("pair-code").value.trim();
  if (/^\d{6}$/.test(code)) chrome.runtime.sendMessage({ type: "pair_with_code", code });
  else document.getElementById("pair-status").textContent = "The code is 6 digits.";
});

// ─── Page summaries: per-site opt-in ─────────────────────────────────────────

async function currentHost() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  try { return new URL(tab?.url || "").hostname; } catch { return ""; }
}

async function renderSummaryToggle() {
  const host = await currentHost();
  const { page_text_domains = [] } = await chrome.storage.local.get("page_text_domains");
  const on = host && page_text_domains.includes(host);
  const el = document.getElementById("summary-toggle");
  el.textContent = host ? `Page summaries on ${host}: ${on ? "ON" : "off"}` : "Page summaries: not available here";
  el.disabled = !host;
}

document.getElementById("summary-toggle").addEventListener("click", async () => {
  const host = await currentHost();
  if (!host) return;
  const { page_text_domains = [] } = await chrome.storage.local.get("page_text_domains");
  const next = page_text_domains.includes(host)
    ? page_text_domains.filter((d) => d !== host)
    : [...page_text_domains, host];
  await chrome.storage.local.set({ page_text_domains: next });
  renderSummaryToggle();
});
renderSummaryToggle();

// ─── Dashboard link ───────────────────────────────────────────────────────────

document.getElementById("dash-link").addEventListener("click", () => {
  chrome.tabs.create({ url: DASHBOARD_URL });
});

// Initial draw
drawRing(500, "#4a90e2");
