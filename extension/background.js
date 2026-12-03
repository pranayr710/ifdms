// DayForge extension — background service worker
//
// AUTH: the daemon refuses any WebSocket whose first message is not
// {type:"hello", token} (or, once, {type:"pair", code}). The token is obtained by
// pairing: the user types the 6-digit code shown on the daemon's dashboard into
// the popup, and the daemon answers with the token, kept in chrome.storage.local.
//
// PRIVACY: page text is read only on sites the user turned summaries on for in
// the popup ("page_text_domains"); everywhere else request_page_content is ignored.
//
// KEY FIX: Chrome MV3 alarms have a 1-minute MINIMUM. We cannot use alarms
// for 2-second polling. Instead, content.js opens a long-lived port which
// keeps the service worker alive, and we use setInterval() for real-time
// polling. The keepalive port reconnects automatically if the SW is restarted.

const WS_URL    = "ws://127.0.0.1:8765";
const POLL_MS   = 2000;

let ws          = null;
let wsReady     = false;     // true only after the daemon accepted us
let authToken   = null;
let pendingPairCode = null;  // set by the popup; sent instead of the token once
let reconnectTimer  = null;

// Keepalive ports from content scripts (keeps SW alive)
const keepalivePorts = new Set();

// ── State ─────────────────────────────────────────────────────────────────────
let activeTabInfo = { url: "", title: "", tabId: null, startTime: Date.now() };
let examMode      = false;
let grayscaleActive = false;
let blocklist     = new Set();
let whitelist     = new Set(["localhost", "127.0.0.1"]);

let sessionStats = {
  contextSwitches: 0,
  switchTimes:     [],    // ring buffer of last 60 timestamps
  tabCount:        0,
};

// ── Event-based tab counter (replaces expensive chrome.tabs.query({}) every 2s) ─
// Initialise once; keep in sync via onCreated / onRemoved events.
chrome.tabs.query({}, tabs => { sessionStats.tabCount = tabs.length; });
chrome.tabs.onCreated.addListener(() => sessionStats.tabCount++);
chrome.tabs.onRemoved.addListener(() => {
  sessionStats.tabCount = Math.max(0, sessionStats.tabCount - 1);
});

// ── Keepalive port (content script → background) ──────────────────────────────
// This is what keeps the service worker alive for real-time operation.

chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== "ifdms-keepalive") return;
  keepalivePorts.add(port);
  port.onDisconnect.addListener(() => keepalivePorts.delete(port));
});

// ── WebSocket ─────────────────────────────────────────────────────────────────

const CLOSE_AUTH_FAILED = 4001;

function setPairState(state) {
  chrome.storage.local.set({ pair_state: state });
  chrome.runtime.sendMessage({ type: "pair_state", payload: { state } }).catch(() => {});
}

// ── Fail open when the daemon is gone ────────────────────────────────────────
// Blocking rules live in Chrome, not in the daemon, so they used to outlive it:
// after the daemon stopped or crashed, blocked sites (and, in Exam mode, the
// whole web) stayed blocked. Now they are removed when the daemon says it is
// stopping, and also after it has been unreachable for a minute. An alarm is
// used because the service worker itself may be shut down in between.

const DAEMON_GONE_ALARM = "dayforge-daemon-gone";

async function liftAllBlocking() {
  examMode = false;
  blocklist.clear();
  try {
    const existing = await chrome.declarativeNetRequest.getDynamicRules();
    if (existing.length) {
      await chrome.declarativeNetRequest.updateDynamicRules({
        removeRuleIds: existing.map(r => r.id), addRules: [] });
    }
  } catch {}
  if (grayscaleActive) toggleGrayscale(false);
}

function armDaemonGoneAlarm() {
  chrome.alarms.get(DAEMON_GONE_ALARM, a => {
    if (!a) chrome.alarms.create(DAEMON_GONE_ALARM, { delayInMinutes: 1 });
  });
}

chrome.alarms.onAlarm.addListener(a => {
  if (a.name === DAEMON_GONE_ALARM && !wsReady) liftAllBlocking();
});

armDaemonGoneAlarm();     // a fresh service worker is not connected yet either

function hostMatches(url, domain) {
  let host;
  try { host = new URL(url).hostname.toLowerCase().replace(/^www\./, ""); }
  catch { return false; }
  const d = domain.toLowerCase().replace(/^www\./, "");
  return host === d || host.endsWith("." + d);
}

function scheduleReconnect() {
  clearTimeout(reconnectTimer);
  reconnectTimer = setTimeout(connectWS, 3000);
}

async function connectWS() {
  clearTimeout(reconnectTimer);
  const { daemon_token } = await chrome.storage.local.get("daemon_token");
  authToken = daemon_token || null;
  if (!authToken && !pendingPairCode) {
    setPairState("unpaired");      // nothing to authenticate with: wait for the popup
    return;
  }
  try { ws?.close(); } catch {}
  const sock = new WebSocket(WS_URL);
  ws = sock;

  sock.onopen = () => {
    sock.send(JSON.stringify(pendingPairCode
      ? { type: "pair", code: pendingPairCode }
      : { type: "hello", token: authToken }));
  };
  sock.onmessage = (e) => {
    let msg;
    try { msg = JSON.parse(e.data); } catch { return; }
    if (msg.type === "welcome" || msg.type === "paired") {
      if (msg.type === "paired") {
        authToken = msg.payload?.token || null;
        chrome.storage.local.set({ daemon_token: authToken });
        pendingPairCode = null;
      }
      wsReady = true;
      chrome.alarms.clear(DAEMON_GONE_ALARM);
      setPairState("paired");
      send({ type: "extension_connected", payload: { version: "2.1" } });
      startPolling();
      return;
    }
    try { handleBackendMsg(msg); } catch {}
  };
  sock.onclose = (e) => {
    if (sock !== ws) return;       // an older socket we already replaced
    wsReady = false;
    armDaemonGoneAlarm();
    if (e.code === CLOSE_AUTH_FAILED) {
      // A wrong code, or a token the daemon no longer knows: retrying cannot help.
      if (pendingPairCode) {
        pendingPairCode = null;
        setPairState("wrong_code");
      } else {
        chrome.storage.local.remove("daemon_token");
        setPairState("unpaired");
      }
      return;
    }
    scheduleReconnect();           // daemon not running: keep trying
  };
  sock.onerror = () => { try { sock.close(); } catch {} };
}

/** Called from the popup with the code from the dashboard. */
function pairWithCode(code) {
  pendingPairCode = String(code || "").trim();
  setPairState("pairing");
  connectWS();
}

function send(obj) {
  if (wsReady && ws?.readyState === WebSocket.OPEN)
    ws.send(JSON.stringify(obj));
}

// ── Polling loop (replaces broken alarm approach) ────────────────────────────

let _pollTimer = null;

function startPolling() {
  if (_pollTimer) clearInterval(_pollTimer);
  _pollTimer = setInterval(broadcastState, POLL_MS);
}

// ── Backend message handler ───────────────────────────────────────────────────

function handleBackendMsg({ type, payload }) {
  switch (type) {
    case "block_command":    applyBlockRule(payload.domain, payload.action); break;
    case "daemon_stopping":  liftAllBlocking();                               break;
    case "sync_blocklist":   rebuildBlockRules(payload.domains || []);       break;
    case "set_exam_mode":    setExamMode(payload.enabled, payload.whitelist); break;
    case "nudge":
      showNudge(payload.message);
      chrome.runtime.sendMessage({ type: "nudge", payload }).catch(() => {});
      break;
    case "trigger_grayscale": toggleGrayscale(payload.enabled);              break;
    case "reclaim_focus":     reclaimFocus(false);                            break;

    // Close any currently-open tabs for newly blocked domains immediately —
    // declarativeNetRequest only stops future navigations, not existing tabs.
    case "close_blocked_tabs": {
      const domains = payload.domains || [];
      if (!domains.length) break;
      chrome.tabs.query({}).then(tabs => {
        for (const tab of tabs) {
          const url = (tab.url || "").toLowerCase();
          if (domains.some(d => hostMatches(url, d))) {
            chrome.tabs.remove(tab.id).catch(() => {});
          }
        }
      }).catch(() => {});
      break;
    }
    case "request_page_content": extractAndSendPage(payload.tabId || activeTabInfo.tabId); break;
    case "loop_detected":
    case "burnout_warning":
    case "badge_unlocked":
      // Forward to popup (if open)
      chrome.runtime.sendMessage({ type, payload }).catch(() => {});
      break;
    case "state_update": {
      // Cache for popup
      chrome.storage.local.set({ last_state: payload });

      // ── Live badge showing focus score + colour ───────────────────────────
      const _score = payload.current_score ?? 0;
      const _label = payload.label ?? "NEUTRAL";
      const _badgeColors = {
        DEEP_FOCUS:  [46,  204, 113, 255],   // green
        STUDY:       [46,  204, 113, 255],   // green
        NEUTRAL:     [241, 196,  15, 255],   // yellow
        DRIFT:       [230, 126,  34, 255],   // orange
        DISTRACTION: [231,  76,  60, 255],   // red
      };
      chrome.action.setBadgeText({
        text: _score >= 1000 ? "MAX" : String(_score)
      });
      chrome.action.setBadgeBackgroundColor({
        color: _badgeColors[_label] || [74, 144, 226, 255]
      });

      // Forward live update to popup (if open)
      chrome.runtime.sendMessage({ type: "state_update", payload }).catch(() => {});

      // Auto grayscale on DISTRACTION
      const shouldGray = _label === "DISTRACTION";
      if (shouldGray !== grayscaleActive) toggleGrayscale(shouldGray);
      break;
    }
  }
}

// ── Tab tracking ──────────────────────────────────────────────────────────────

chrome.tabs.onActivated.addListener(async ({ tabId }) => {
  const tab = await chrome.tabs.get(tabId).catch(() => null);
  if (tab) switchActiveTab(tab);
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (tab.active && changeInfo.status === "complete") switchActiveTab(tab);
});

function switchActiveTab(tab) {
  const elapsed = (Date.now() - activeTabInfo.startTime) / 1000;
  if (activeTabInfo.url && elapsed > 1)
    send({ type: "tab_left", payload: { url: activeTabInfo.url, title: activeTabInfo.title, time_spent_sec: elapsed } });

  const now = Date.now();
  if (activeTabInfo.url !== (tab.url || "")) {
    sessionStats.contextSwitches++;
    sessionStats.switchTimes.push(now);
    // Keep only last 60 entries
    if (sessionStats.switchTimes.length > 60) sessionStats.switchTimes.shift();
  }
  activeTabInfo = { url: tab.url || "", title: tab.title || "", tabId: tab.id, startTime: now };
}

// ── Periodic broadcast ────────────────────────────────────────────────────────

async function broadcastState() {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab) return;

    // tabCount is maintained by onCreated/onRemoved listeners — no query needed.
    const now    = Date.now();
    const recent = sessionStats.switchTimes.filter(t => now - t < 60000).length;
    const idle   = await chrome.idle.queryState(30);

    send({
      type: "browser_update",
      payload: {
        url:                  tab.url   || "",
        title:                tab.title || "",
        tab_id:               tab.id,
        time_on_tab_sec:      (now - activeTabInfo.startTime) / 1000,
        idle:                 idle !== "active",
        exam_mode:            examMode,
        tab_count:            sessionStats.tabCount,
        context_switch_rate:  recent,   // switches in last 60s
        total_switches:       sessionStats.contextSwitches,
      }
    });
  } catch {}
}

// ── Blocking via declarativeNetRequest ────────────────────────────────────────

async function applyBlockRule(domain, action) {
  action === "block" ? blocklist.add(domain) : blocklist.delete(domain);
  await rebuildBlockRules([...blocklist]);
}

async function rebuildBlockRules(domains) {
  try {
    const existing   = await chrome.declarativeNetRequest.getDynamicRules();
    const removeIds  = existing.map(r => r.id).filter(id => id < 9000);

    // Two rules per domain so BOTH bare (youtube.com) and subdomain
    // (www.youtube.com, m.youtube.com) are caught.
    // Previous code only had *://*.domain/* which missed bare domain.
    const addRules = [];
    domains.forEach((d, i) => {
      const base = 1000 + i * 2;
      const action = { type: "redirect", redirect: { extensionPath: "/blocked.html" } };
      addRules.push({ id: base,     priority: 1, action,
        condition: { urlFilter: `*://${d}/*`,    resourceTypes: ["main_frame"] } });
      addRules.push({ id: base + 1, priority: 1, action,
        condition: { urlFilter: `*://*.${d}/*`,  resourceTypes: ["main_frame"] } });
    });

    await chrome.declarativeNetRequest.updateDynamicRules({ removeRuleIds: removeIds, addRules });

    // declarativeNetRequest only blocks NEW navigations — existing open tabs
    // stay alive.  Close them now so blocking takes effect immediately.
    if (domains.length) {
      const allTabs = await chrome.tabs.query({}).catch(() => []);
      for (const tab of allTabs) {
        const url = (tab.url || "").toLowerCase();
        if (!url.startsWith("http")) continue;   // skip chrome:// newtab etc.
        // Whole hostnames: "x.com" must not close a dropbox.com tab
        if (domains.some(d => hostMatches(url, d))) {
          chrome.tabs.remove(tab.id).catch(() => {});
        }
      }
    }
  } catch {}
}

async function setExamMode(enabled, wl = []) {
  examMode = enabled;
  try {
    if (enabled) {
      await chrome.declarativeNetRequest.updateDynamicRules({
        removeRuleIds: [9999],
        addRules: [{
          id: 9999, priority: 10,
          action: { type: "redirect", redirect: { extensionPath: "/blocked.html" } },
          condition: { urlFilter: "*://*/*", excludedDomains: [...whitelist, ...wl], resourceTypes: ["main_frame"] }
        }]
      });
    } else {
      await chrome.declarativeNetRequest.updateDynamicRules({ removeRuleIds: [9999], addRules: [] });
    }
  } catch {}
  send({ type: "exam_mode_ack", payload: { enabled } });
}

// ── Grayscale via scripting ───────────────────────────────────────────────────

async function toggleGrayscale(enable) {
  grayscaleActive = enable;
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true }).catch(() => [null]);
  if (!tab || !tab.id) return;
  // Only inject into http/https pages
  if (!/^https?:/.test(tab.url || "")) return;
  try {
    await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: (on) => {
        const ID = "ifdms-gs";
        if (on && !document.getElementById(ID)) {
          const s   = document.createElement("style");
          s.id      = ID;
          s.textContent = "html{filter:grayscale(100%) !important;transition:filter .5s}";
          document.head.appendChild(s);
        } else if (!on) {
          document.getElementById(ID)?.remove();
        }
      },
      args: [enable]
    });
  } catch {}
}

// ── Reclaim Focus ─────────────────────────────────────────────────────────────

const DISTRACT_HOSTS = [
  // Social media
  "reddit.com","instagram.com","twitter.com","x.com","tiktok.com",
  "facebook.com","9gag.com","twitch.tv","snapchat.com",
  "pinterest.com","tumblr.com","linkedin.com",
  // Video (non-study)
  "youtube.com","netflix.com","hulu.com","disneyplus.com",
  "primevideo.com","hotstar.com","crunchyroll.com",
  // Misc time-wasters
  "buzzfeed.com","dailymail.co.uk","tmz.com","espn.com",
];

// Words that mark a YouTube tab as clearly educational.
// Kept STRICT — common words like "history","science","guide","project" are
// excluded because they appear in too many non-educational videos and cause
// legitimate distracting tabs to be incorrectly spared.
const STUDY_KW = [
  "tutorial","lecture","course","explained","deep dive","crash course",
  "programming","algorithm","python","java","javascript","typescript",
  "react","angular","vue","nodejs","golang","rust","kotlin","swift",
  "cpp","data structure","machine learning","sql","database","bootcamp",
  "workshop","masterclass","from scratch","full course","step by step",
  "stanford","mit","nptel","freecodecamp","leetcode","hackerrank",
];

// A tab is only spared if its title/URL contains 2+ study keywords,
// reducing false-positives from generic words like "project" or "guide".
function _isStudyTab(tab) {
  const text = ((tab.title || "") + " " + (tab.url || "")).toLowerCase();
  const matches = STUDY_KW.filter(kw => text.includes(kw)).length;
  return matches >= 2;
}

// force=true  → user explicitly clicked Reclaim; close ALL distraction tabs
//              regardless of whether they look educational.
// force=false → system-triggered; spare clearly educational YouTube tabs.
async function reclaimFocus(force = false) {
  const tabs = await chrome.tabs.query({}).catch(() => []);
  const toClose = tabs.filter(t => {
    const url = (t.url || "").toLowerCase();
    if (!DISTRACT_HOSTS.some(h => hostMatches(url, h))) return false;
    // Only spare educational tabs for automatic (non-forced) reclaim
    if (!force && hostMatches(url, "youtube.com") && _isStudyTab(t)) return false;
    return true;
  });

  // Close tabs individually so a single pinned/protected tab can't abort the
  // whole batch.  chrome.tabs.remove(array) fails atomically on any error.
  let closed = 0;
  for (const tab of toClose) {
    try {
      await chrome.tabs.remove(tab.id);
      closed++;
    } catch { /* pinned or already closed — skip */ }
  }

  const reclaimPayload = { closed };
  send({ type: "reclaim_complete", payload: reclaimPayload });
  chrome.runtime.sendMessage({ type: "reclaim_complete", payload: reclaimPayload }).catch(() => {});
}

// ── Nudge overlay ─────────────────────────────────────────────────────────────

async function showNudge(message) {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true }).catch(() => [null]);
  if (!tab?.id || !/^https?:/.test(tab.url || "")) return;
  try {
    await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: (msg) => {
        if (document.getElementById("ifdms-nudge")) return;
        const sty = document.createElement("style");
        sty.textContent = "@keyframes ifdms-in{from{transform:translateX(110%);opacity:0}to{transform:none;opacity:1}}";
        document.head.appendChild(sty);
        const el = document.createElement("div");
        el.id = "ifdms-nudge";
        el.style.cssText = "position:fixed;top:20px;right:20px;z-index:2147483647;background:#12121a;color:#e74c3c;font-family:monospace;font-size:14px;font-weight:bold;padding:12px 18px;border-radius:10px;border:2px solid #e74c3c;box-shadow:0 4px 24px rgba(231,76,60,.5);cursor:pointer;animation:ifdms-in .3s ease;";
        el.textContent = "⚡ " + msg;
        el.onclick = () => el.remove();
        document.body.appendChild(el);
        setTimeout(() => el.remove?.(), 6000);
      },
      args: [message]
    });
  } catch {}
}

// ── Page content extraction ───────────────────────────────────────────────────

async function extractAndSendPage(tabId) {
  if (!tabId) return;
  try {
    // Off unless the user turned summaries on for this site in the popup.
    const tab = await chrome.tabs.get(tabId);
    const host = new URL(tab.url || "about:blank").hostname;
    const { page_text_domains = [] } = await chrome.storage.local.get("page_text_domains");
    if (!host || !page_text_domains.includes(host)) return;
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId },
      func:   () => ({ text: document.body?.innerText?.slice(0, 3000) || "", title: document.title, url: location.href })
    });
    if (result) send({ type: "page_content", payload: result });
  } catch {}
}

// ── Relay popup messages to backend via WS ───────────────────────────────────
// popup.js uses chrome.runtime.sendMessage for mode + exam actions; background
// must catch them here and forward over the WS connection to the Python backend.

chrome.runtime.onMessage.addListener((msg) => {
  switch (msg.type) {
    case "set_mode":
    case "exam_mode_toggle":
      send(msg);
      break;

    // Direct reclaim from popup — bypasses Flask/WS pipeline entirely.
    // This is the primary path: works even if the WS is not connected.
    case "reclaim_focus_direct":
      reclaimFocus(true);   // force=true — user explicitly chose to reclaim
      break;

    case "pair_with_code":
      pairWithCode(msg.code);
      break;
  }
});

// ── Boot ──────────────────────────────────────────────────────────────────────
connectWS();
