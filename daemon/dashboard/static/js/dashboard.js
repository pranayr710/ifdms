// IFDMS Dashboard JS — Hackathon Edition

const API = "/api";

// Every API call carries the token the page was served with (see dashboard/app.py).
const TOKEN = document.querySelector('meta[name="dayforge-token"]')?.content || "";
const _fetch = window.fetch.bind(window);
window.fetch = (url, opts = {}) =>
  _fetch(url, { ...opts, headers: { ...(opts.headers || {}), "X-DayForge-Token": TOKEN } });
const LABEL_COLOR = {
  DEEP_FOCUS:"#2ecc71", STUDY:"#2ecc71",
  NEUTRAL:"#f1c40f", DRIFT:"#e67e22", DISTRACTION:"#e74c3c"
};

let scoreChart = null, weekChart = null, forecastChart = null;

// ── Toast ─────────────────────────────────────────────────────────────────────

function toast(msg, type = "info", duration = 5000) {
  const area = document.getElementById("toast-area");
  const el   = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  area.appendChild(el);
  setTimeout(() => el.remove(), duration);
}

// ── Live ring ─────────────────────────────────────────────────────────────────

function drawRing(canvasId, score, color, size = 100) {
  const canvas = document.getElementById(canvasId);
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const r = size / 2 - 10;
  ctx.clearRect(0, 0, size, size);
  ctx.beginPath(); ctx.arc(size/2, size/2, r, 0, Math.PI*2);
  ctx.strokeStyle = "#1e1e35"; ctx.lineWidth = 10; ctx.stroke();
  const pct = Math.max(0, Math.min(1, score / 1000));
  ctx.beginPath();
  ctx.arc(size/2, size/2, r, -Math.PI/2, -Math.PI/2 + pct*Math.PI*2);
  ctx.strokeStyle = color; ctx.lineWidth = 10; ctx.lineCap = "round"; ctx.stroke();
}

// ── Live state polling ────────────────────────────────────────────────────────

let _lastLabel = "";
let _lastBurnout = "low";
let _lastLoop   = "";

async function pollLive() {
  try {
    const res = await fetch(`${API}/live`);
    const d   = await res.json();
    const color = LABEL_COLOR[d.label] || "#4a90e2";

    // Score ring
    drawRing("liveRing", d.score ?? 500, color);
    document.getElementById("live-score").textContent  = d.score ?? 500;
    document.getElementById("live-score").style.color  = color;
    document.getElementById("live-label").textContent  = (d.label||"NEUTRAL").replace("_"," ");
    document.getElementById("live-label").style.color  = color;
    document.getElementById("live-window").textContent = d.window || "—";
    document.getElementById("live-streak").textContent = `Streak: ${d.streak_min ?? 0} min`;
    document.getElementById("nav-label").textContent   = (d.label||"NEUTRAL").replace("_"," ");
    document.getElementById("nav-label").style.color   = color;
    document.getElementById("nav-tab-count").textContent = `${d.tab_count||0} tabs`;
    document.getElementById("nav-switches").textContent  = `${d.context_switches||0} sw/m`;
    document.getElementById("live-dot").classList.add("active");

    // Burnout badge
    const burnoutEl = document.getElementById("burnout-badge");
    if (d.burnout_risk === "high") {
      burnoutEl.classList.remove("hidden");
      if (_lastBurnout !== "high") toast("⚠ Burnout risk detected — consider a break.", "warn");
    } else {
      burnoutEl.classList.add("hidden");
    }
    _lastBurnout = d.burnout_risk;

    // Loop alert
    const loopEl = document.getElementById("loop-alert");
    if (d.loop) {
      loopEl.textContent = "🔁 " + d.loop;
      loopEl.classList.remove("hidden");
    } else {
      loopEl.classList.add("hidden");
    }

    // Pomodoro status
    const pomo = d.pomodoro || {};
    const pomoEl = document.getElementById("pomo-status");
    if (pomo.active) {
      const min = Math.floor((pomo.remaining_sec||0)/60);
      const sec = String((pomo.remaining_sec||0)%60).padStart(2,"0");
      const phase = {"work":"🍅 Focus","break":"☕ Break","long_break":"🌿 Long Break"}[pomo.phase]||"";
      pomoEl.textContent = `${phase} — ${min}:${sec} remaining (Round ${pomo.round})`;
      pomoEl.classList.remove("hidden");
    } else {
      pomoEl.classList.add("hidden");
    }

    // Mode buttons
    if (d.mode) {
      document.querySelectorAll(".mode-btn").forEach(b => b.classList.toggle("active", b.dataset.mode === d.mode));
    }

    // Tab overload color warning
    const tabEl = document.getElementById("nav-tab-count");
    tabEl.style.color = (d.tab_count||0) > 15 ? "#e74c3c" : "#555570";

  } catch(e) {
    document.getElementById("live-dot").classList.remove("active");
    document.getElementById("nav-label").textContent = "OFFLINE";
  }
}

// ── Score history ─────────────────────────────────────────────────────────────

async function loadScoreHistory(hours = 2) {
  try {
    const data = await fetch(`${API}/score_history?hours=${hours}`).then(r=>r.json());
    const labels = data.map(d => new Date(d.timestamp+"Z").toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"}));
    const scores = data.map(d => d.score);
    const colors = data.map(d => LABEL_COLOR[d.label] || "#4a90e2");

    if (scoreChart) {
      // Update in-place — avoids full Chart.js destroy+reconstruct cost
      scoreChart.data.labels                              = labels;
      scoreChart.data.datasets[0].data                   = scores;
      scoreChart.data.datasets[0].pointBackgroundColor   = colors;
      scoreChart.update("none");   // "none" skips animation
    } else {
      const ctx = document.getElementById("scoreChart").getContext("2d");
      scoreChart = new Chart(ctx, {
        type: "line",
        data: {
          labels,
          datasets: [{
            label:"Focus Score", data:scores,
            borderColor:"#4a90e2", backgroundColor:"rgba(74,144,226,0.07)",
            pointBackgroundColor:colors, pointRadius:3,
            tension:0.35, fill:true
          }]
        },
        options: {
          responsive:true, animation:false,
          plugins:{legend:{display:false}},
          scales:{
            x:{ticks:{color:"#555570",maxTicksLimit:12}, grid:{color:"#1e1e35"}},
            y:{min:0,max:1000, ticks:{color:"#555570"}, grid:{color:"#1e1e35"}}
          }
        }
      });
    }
  } catch {}
}

// ── Timeline ──────────────────────────────────────────────────────────────────

async function loadTimeline() {
  try {
    const data = await fetch(`${API}/timeline`).then(r=>r.json());
    const bar  = document.getElementById("timeline-bar");
    const lbls = document.getElementById("timeline-labels");
    bar.innerHTML = ""; lbls.innerHTML = "";

    if (!data.length) {
      bar.style.background = "var(--border)";
      bar.innerHTML = `<div style="width:100%;display:flex;align-items:center;justify-content:center;color:#555;font-size:12px">No data yet</div>`;
      return;
    }

    const total = data.length;
    for (const ev of data) {
      const seg = document.createElement("div");
      seg.className = "tl-seg";
      seg.style.cssText = `width:${100/total}%;background:${LABEL_COLOR[ev.label]||"#333"};`;
      const t = new Date(ev.timestamp+"Z").toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"});
      seg.title = `${t} — ${ev.label} (${Math.round(ev.score)})`;
      bar.appendChild(seg);
    }

    // Hour labels: show ~6 evenly spaced
    const step = Math.max(1, Math.floor(total / 6));
    for (let i = 0; i < total; i += step) {
      const span = document.createElement("span");
      span.textContent = new Date(data[i].timestamp+"Z").toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"});
      lbls.appendChild(span);
    }
  } catch {}
}

// ── Focus Forecast ────────────────────────────────────────────────────────────

async function loadForecast() {
  try {
    const data = await fetch(`${API}/forecast`).then(r=>r.json());
    const labels = data.map(d => `${String(d.hour).padStart(2,"0")}:00`);
    const values = data.map(d => Math.round((d.focus_ratio||0)*100));
    const colors = values.map(v => v > 60 ? "rgba(46,204,113,0.75)" : v > 35 ? "rgba(241,196,15,0.6)" : "rgba(74,74,100,0.4)");
    const borderColors = colors.map(c => c.replace(/[\d.]+\)$/, "1)"));

    if (forecastChart) {
      forecastChart.data.labels = labels;
      forecastChart.data.datasets[0].data = values;
      forecastChart.data.datasets[0].backgroundColor = colors;
      forecastChart.data.datasets[0].borderColor = borderColors;
      forecastChart.update("none");
    } else {
    const ctx = document.getElementById("forecastChart").getContext("2d");
    forecastChart = new Chart(ctx, {
      type:"bar",
      data:{
        labels,
        datasets:[{label:"Focus %", data:values, backgroundColor:colors, borderColor:borderColors, borderWidth:1}]
      },
      options:{
        responsive:true,
        plugins:{legend:{display:false}},
        scales:{
          x:{ticks:{color:"#555570",maxTicksLimit:12}, grid:{color:"#1e1e35"}},
          y:{min:0,max:100, ticks:{color:"#555570",callback:v=>v+"%"}, grid:{color:"#1e1e35"}}
        }
      }
    });
    } // end else (first-time chart creation)

    // Best hours chips
    const best = data.filter(d=>d.focus_ratio>0.55 && d.samples>5)
                     .sort((a,b)=>b.focus_ratio-a.focus_ratio).slice(0,4);
    const bestEl = document.getElementById("best-hours");
    if (best.length) {
      bestEl.innerHTML = "<span style='color:#555;font-size:11px;margin-right:8px'>Best hours:</span>" +
        best.map(d=>`<span class="best-hour-chip">${String(d.hour).padStart(2,"0")}:00 (${Math.round(d.focus_ratio*100)}%)</span>`).join("");
    } else {
      bestEl.innerHTML = `<span style="color:#555;font-size:12px">Not enough history yet — keep using IFDMS!</span>`;
    }
  } catch {}
}

// ── Weekly chart ──────────────────────────────────────────────────────────────

async function loadWeekly() {
  try {
    const data = await fetch(`${API}/stats/week`).then(r=>r.json());
    const labels   = data.map(d=>d.day?.slice(5));
    const focus    = data.map(d=>((d.focus_events/Math.max(d.total_events,1))*100).toFixed(1));
    const distract = data.map(d=>((d.distract_events/Math.max(d.total_events,1))*100).toFixed(1));

    if (weekChart) {
      weekChart.data.labels = labels;
      weekChart.data.datasets[0].data = focus;
      weekChart.data.datasets[1].data = distract;
      weekChart.update("none");
    } else {
    const ctx = document.getElementById("weekChart").getContext("2d");
    weekChart = new Chart(ctx,{
      type:"bar",
      data:{labels, datasets:[
        {label:"Focus %",      data:focus,    backgroundColor:"rgba(46,204,113,0.7)"},
        {label:"Distraction %",data:distract, backgroundColor:"rgba(231,76,60,0.7)"}
      ]},
      options:{
        responsive:true,
        plugins:{legend:{labels:{color:"#aaa",font:{family:"Courier New"}}}},
        scales:{
          x:{ticks:{color:"#555570"},grid:{color:"#1e1e35"}},
          y:{min:0,max:100,ticks:{color:"#555570",callback:v=>v+"%"},grid:{color:"#1e1e35"}}
        }
      }
    });
    } // else
  } catch {}
}

// ── Heatmap ───────────────────────────────────────────────────────────────────

async function loadHeatmap() {
  try {
    const data = await fetch(`${API}/heatmap`).then(r=>r.json());
    const map  = {};
    for (const d of data) map[`${d.hour}_${d.dow}`] = d.focus_ratio;

    const container = document.getElementById("heatmap-container");
    const dowLabels = document.getElementById("heatmap-dow");
    container.innerHTML = ""; dowLabels.innerHTML = "";

    // Hour labels across top
    for (let h=0;h<24;h++) {
      const s = document.createElement("span");
      s.textContent = h%3===0 ? String(h).padStart(2,"0") : "";
      dowLabels.appendChild(s);
    }

    const DAYS = ["Sun","Mon","Tue","Wed","Thu","Fri","Sat"];
    for (let dow=0;dow<7;dow++) {
      for (let h=0;h<24;h++) {
        const ratio = map[`${String(h).padStart(2,"0")}_${dow}`] ?? 0;
        const cell  = document.createElement("div");
        cell.className = "hm-cell";
        cell.style.background = ratio > 0.05
          ? `rgba(46,204,113,${0.12 + ratio*0.88})`
          : "var(--border)";
        cell.setAttribute("data-tip",`${DAYS[dow]} ${h}:00 — ${Math.round(ratio*100)}% focus`);
        container.appendChild(cell);
      }
    }
  } catch {}
}

// ── Today stats ───────────────────────────────────────────────────────────────

async function loadToday() {
  try {
    const d = await fetch(`${API}/stats/today`).then(r=>r.json());
    document.getElementById("stat-focus-ratio").textContent = ((d.focus_ratio||0)*100).toFixed(0)+"%";
    document.getElementById("stat-focus-min").textContent   = Math.round(d.total_focus_min||0)+"m";
    document.getElementById("stat-distracts").textContent   = d.distraction_count||0;
    document.getElementById("stat-score").textContent       = Math.round(d.total_score||500);
  } catch {}
}

// ── Personal records ──────────────────────────────────────────────────────────

async function loadRecords() {
  try {
    const d = await fetch(`${API}/records`).then(r=>r.json());
    document.getElementById("pr-score").textContent   = d.best_score||0;
    document.getElementById("pr-session").textContent = (d.longest_session_min||0)+"m";
    document.getElementById("pr-hours").textContent   = (d.total_focus_hours||0)+"h";
    document.getElementById("pr-badges").textContent  = d.badges_unlocked||0;
  } catch {}
}

// ── Achievements ──────────────────────────────────────────────────────────────

let _badgesLoaded = new Set();

async function loadAchievements() {
  try {
    const data = await fetch(`${API}/achievements`).then(r=>r.json());
    const grid = document.getElementById("achievements-grid");
    grid.innerHTML = data.map(b => {
      const cl = b.unlocked ? "badge-card unlocked" : "badge-card";
      const rarityStyle = `background:${b.color}22;color:${b.color};border:1px solid ${b.color}44`;
      const time = b.unlocked_at ? `<div class="badge-time">${b.unlocked_at.slice(0,10)}</div>` : "";
      return `<div class="${cl}" id="badge-${b.id}">
        <div class="badge-icon">${b.icon}</div>
        <div class="badge-name" style="color:${b.unlocked?b.color:'#555'}">${b.name}</div>
        <div class="badge-desc">${b.description}</div>
        <span class="badge-rarity" style="${rarityStyle}">${b.rarity}</span>
        ${time}
      </div>`;
    }).join("");
    // Track already-shown
    data.filter(b=>b.unlocked).forEach(b=>_badgesLoaded.add(b.id));
  } catch {}
}

// Live badge unlock animation
function flashBadge(badgeId, name, icon, rarity) {
  if (_badgesLoaded.has(badgeId)) return;
  _badgesLoaded.add(badgeId);
  toast(`${icon} Achievement Unlocked — ${name}!`, "badge", 7000);
  // Re-load achievements to show it
  setTimeout(loadAchievements, 500);
}

// ── Distractions ──────────────────────────────────────────────────────────────

async function loadDistractions() {
  try {
    const data = await fetch(`${API}/top_distractions`).then(r=>r.json());
    const el   = document.getElementById("distraction-list");
    el.innerHTML = data.length
      ? data.map(d=>`<div class="list-item">
          <span class="domain">${d.url||"(unknown)"}</span>
          <span class="hits">${d.hits}×</span>
          <button class="del-btn" onclick="quickBlock('${domainFrom(d.url)}')">🚫</button>
        </div>`).join("")
      : `<div style="color:#555;font-size:12px;padding:8px">No distractions logged yet.</div>`;
  } catch {}
}

function domainFrom(url) {
  try { return new URL(url).hostname.replace(/^www\./,""); } catch { return url; }
}

// ── Blocklist ─────────────────────────────────────────────────────────────────

async function loadBlocklist() {
  try {
    const data = await fetch(`${API}/blocklist`).then(r=>r.json());
    const el   = document.getElementById("blocklist-items");
    const active = data.filter(d=>d.active);
    el.innerHTML = active.map(d=>`<div class="list-item">
        <span class="domain">${d.domain}</span>
        <span class="hits">${d.reason||""}</span>
        <button class="del-btn" onclick="removeBlock('${d.domain}')">✕</button>
      </div>`).join("") || `<div style="color:#555;font-size:12px;padding:8px">Blocklist is empty.</div>`;
  } catch {}
}

async function addBlock() {
  const input  = document.getElementById("block-input");
  const domain = input.value.trim().toLowerCase().replace(/^https?:\/\/(www\.)?/,"").split("/")[0];
  if (!domain) return;
  await fetch(`${API}/blocklist`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({domain,reason:"manual"})});
  input.value="";
  loadBlocklist();
  toast(`🔒 Blocked: ${domain}`, "info");
}
async function quickBlock(domain) {
  await fetch(`${API}/blocklist`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({domain,reason:"distraction"})});
  loadBlocklist();
  toast(`🔒 Blocked: ${domain}`, "info");
}
async function removeBlock(domain) {
  const res = await fetch(`${API}/blocklist/${encodeURIComponent(domain)}`,{method:"DELETE"});
  if (res.status === 403) {
    const d = await res.json().catch(()=>({}));
    toast(d.error || "🔒 Blocklist is locked while Strict Mode is on.", "warn");
    return;
  }
  loadBlocklist();
}

// ── Power Blocking: strict mode, app blocks, schedules ───────────────────────

let _strictState = { enabled: false, hosts_available: false };

async function loadPowerBlocking() {
  try {
    const s = await fetch(`${API}/strict_mode`).then(r=>r.json());
    _strictState = s;
    const btn  = document.getElementById("strict-btn");
    const hint = document.getElementById("strict-hint");
    btn.textContent = s.enabled ? "🛡 Disable Strict Mode" : "Enable Strict Mode";
    btn.style.borderColor = s.enabled ? "#e74c3c" : "";
    btn.style.color       = s.enabled ? "#e74c3c" : "";
    hint.textContent = s.enabled
      ? (s.hosts_available
          ? "Strict mode ON — blocklist enforced in EVERY browser via the system hosts file. Lists are locked."
          : "Strict mode ON — lists are locked. Run the backend as Administrator to also block all browsers at network level.")
      : "Strict mode blocks listed domains in every browser (hosts file) and locks all lists so you can't cheat mid-session.";

    const apps = await fetch(`${API}/apps`).then(r=>r.json());
    document.getElementById("app-items").innerHTML = apps.length
      ? apps.map(a=>`<div class="list-item">
          <span class="domain">${a}</span>
          <button class="del-btn" onclick="removeApp('${a}')">✕</button>
        </div>`).join("")
      : `<div style="color:#555;font-size:12px;padding:8px">No blocked apps.</div>`;

    const sch = await fetch(`${API}/schedules`).then(r=>r.json());
    const dayNames = {"0,1,2,3,4,5,6":"Daily","0,1,2,3,4":"Weekdays","5,6":"Weekends"};
    document.getElementById("sched-items").innerHTML = sch.length
      ? sch.map(x=>`<div class="list-item">
          <span class="domain">${x.domain}</span>
          <span class="hits">${x.start_time}–${x.end_time} ${dayNames[x.days]||""}</span>
          <button class="del-btn" onclick="removeSchedule(${x.id})">✕</button>
        </div>`).join("")
      : `<div style="color:#555;font-size:12px;padding:8px">No schedules yet.</div>`;
  } catch {}
}

async function toggleStrict() {
  const res = await fetch(`${API}/strict_mode`, {
    method:"POST", headers:{"Content-Type":"application/json"},
    body: JSON.stringify({enabled: !_strictState.enabled})
  });
  const d = await res.json();
  toast(d.enabled ? "🛡 Strict Mode ON — lists locked, all-browser blocking active." : "Strict Mode off.", "info", 4000);
  loadPowerBlocking();
}

async function addApp() {
  const input = document.getElementById("app-input");
  const name  = input.value.trim().toLowerCase();
  if (!name) return;
  await fetch(`${API}/apps`, {method:"POST", headers:{"Content-Type":"application/json"},
                              body: JSON.stringify({process: name})});
  input.value = "";
  loadPowerBlocking();
  toast(`🚫 App blocked: ${name}`, "info", 3000);
}

async function removeApp(name) {
  const res = await fetch(`${API}/apps/${encodeURIComponent(name)}`, {method:"DELETE"});
  if (res.status === 403) { toast("🔒 Locked while Strict Mode is on.", "warn"); return; }
  loadPowerBlocking();
}

async function addSchedule() {
  const domain = document.getElementById("sched-domain").value.trim().toLowerCase();
  const start  = document.getElementById("sched-start").value.trim();
  const end    = document.getElementById("sched-end").value.trim();
  const days   = document.getElementById("sched-days").value;
  if (!domain || !/^\d{2}:\d{2}$/.test(start) || !/^\d{2}:\d{2}$/.test(end)) {
    toast("Enter a domain and times as HH:MM (e.g. 09:00).", "warn");
    return;
  }
  await fetch(`${API}/schedules`, {method:"POST", headers:{"Content-Type":"application/json"},
                                    body: JSON.stringify({domain, start, end, days})});
  document.getElementById("sched-domain").value = "";
  loadPowerBlocking();
  toast(`⏰ Scheduled block added: ${domain} ${start}–${end}`, "info", 4000);
}

async function removeSchedule(id) {
  const res = await fetch(`${API}/schedules/${id}`, {method:"DELETE"});
  if (res.status === 403) { toast("🔒 Locked while Strict Mode is on.", "warn"); return; }
  loadPowerBlocking();
}

// ── Sessions ──────────────────────────────────────────────────────────────────

async function loadSessions() {
  try {
    const data = await fetch(`${API}/sessions`).then(r=>r.json());
    document.getElementById("sessions-body").innerHTML = data.map(s=>`<tr>
        <td>#${s.id}</td>
        <td>${s.start_time?.slice(0,16)||"—"}</td>
        <td>${s.duration_min!=null?s.duration_min+"m":"active"}</td>
        <td><span style="color:var(--accent)">${s.mode||"—"}</span></td>
        <td>${Math.round(s.final_score||0)}</td>
      </tr>`).join("");
  } catch {}
}

// ── Summaries ─────────────────────────────────────────────────────────────────

async function loadSummaries() {
  try {
    const data = await fetch(`${API}/summaries`).then(r=>r.json());
    const el   = document.getElementById("summaries-list");
    if (!data.length) {
      el.innerHTML=`<div style="color:#555;font-size:12px;padding:8px">AI will summarize study pages automatically as you browse.</div>`;return;
    }
    el.innerHTML = data.map(s=>`<div class="summary-card">
      <div class="summary-url">${s.url||s.title}</div>
      <div class="summary-text">${escHtml(s.summary||"")}</div>
      <div class="summary-tags">${(Array.isArray(s.tags)?s.tags:(s.tags||"").split(",")).filter(Boolean).map(t=>`<span class="summary-tag">${t}</span>`).join("")}</div>
      ${s.tip?`<div class="summary-tip">💡 ${escHtml(s.tip)}</div>`:""}
    </div>`).join("");
  } catch {}
}

// ── AI advice ─────────────────────────────────────────────────────────────────

async function loadAdvice() {
  try {
    const d = await fetch(`${API}/advice`).then(r=>r.json());
    document.getElementById("live-advice").textContent = d.advice||"";
  } catch {}
}

async function loadAIStatus() {
  try {
    const d = await fetch(`${API}/ai_status`).then(r=>r.json());
    const badge = document.getElementById("ai-badge");
    if (d.backend==="claude")  { badge.textContent="Claude API"; badge.className="ai-backend-badge claude"; }
    else if (d.backend==="gemma3") { badge.textContent="Gemma3 Local"; badge.className="ai-backend-badge gemma"; }
    else { badge.textContent="extractive"; badge.className="ai-backend-badge none"; }
  } catch {}
}

// ── AI Chat ───────────────────────────────────────────────────────────────────

function appendBubble(role, text, backend) {
  const box = document.getElementById("chat-messages");
  const el  = document.createElement("div");
  el.className = `chat-bubble ${role}`;
  if (role==="ai") {
    const tag = backend ? `<div class="ai-tag">${backend}</div>` : "";
    // replace \n → <br> so multi-line AI responses render correctly in innerHTML
    el.innerHTML = tag + escHtml(text).replace(/\n/g, "<br>");
  } else { el.textContent = text; }
  box.appendChild(el);
  box.scrollTop = box.scrollHeight;
  return el;
}

function escHtml(s) {
  return (s||"").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
}

async function sendChat() {
  const input = document.getElementById("chat-input");
  const q = input.value.trim();
  if (!q) return;
  input.value = "";
  appendBubble("user", q);
  const thinking = appendBubble("thinking", "thinking...", "");
  try {
    const res  = await fetch(`${API}/ask`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({question:q})});
    const data = await res.json();
    thinking.remove();
    appendBubble("ai", data.answer||data.error||"No response.", data.backend);
  } catch(e) {
    thinking.remove();
    appendBubble("ai","Could not reach AI backend.","");
  }
}
document.addEventListener("DOMContentLoaded",()=>{
  document.getElementById("chat-input").addEventListener("keydown",e=>{
    if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();sendChat();}
  });
});

// ── Mode buttons ──────────────────────────────────────────────────────────────

document.addEventListener("DOMContentLoaded",()=>{
  document.querySelectorAll(".mode-btn").forEach(btn=>{
    btn.addEventListener("click",async()=>{
      await fetch(`${API}/mode`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({mode:btn.dataset.mode})});
      document.querySelectorAll(".mode-btn").forEach(b=>b.classList.remove("active"));
      btn.classList.add("active");
      toast(`Mode switched to ${btn.dataset.mode}`,"info",3000);
    });
  });
  document.getElementById("history-range").addEventListener("change",e=>loadScoreHistory(parseInt(e.target.value)));
});

// ── Reclaim focus ─────────────────────────────────────────────────────────────

async function reclaimFocus() {
  await fetch(`${API}/reclaim`,{method:"POST"});
  toast("🧹 Reclaim command sent — distracting tabs will be closed.", "info", 4000);
}

// ── SSE / live badge notifications (poll) ────────────────────────────────────

async function checkNewBadges() {
  try {
    const data = await fetch(`${API}/achievements`).then(r=>r.json());
    for (const b of data) {
      if (b.unlocked && !_badgesLoaded.has(b.id)) {
        flashBadge(b.id, b.name, b.icon, b.rarity);
      }
    }
  } catch {}
}

// ── Privacy ──────────────────────────────────────────────────────────────────

async function deleteAllData() {
  if (!confirm("Delete all sessions, events, summaries and badges? Your blocklist and settings stay.")) return;
  const res = await fetch(`${API}/data/delete_all`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ confirm: "delete" })
  });
  const d = await res.json();
  toast(res.ok ? `Deleted ${d.rows_deleted} rows of history` : (d.error || "Delete failed"));
  init();
}

// ── Stop the daemon ──────────────────────────────────────────────────────────

async function stopDaemon() {
  if (!confirm("Stop DayForge? Blocked sites and apps are unblocked and hidden windows restored.")) return;
  try {
    await fetch(`${API}/shutdown`, { method: "POST" });
    document.body.innerHTML = "<p style='font-family:sans-serif;padding:40px;color:#aaa'>" +
      "DayForge stopped. Sites and apps are unblocked. You can close this tab.</p>";
  } catch {
    toast("Could not reach the daemon: it may already be stopped");
  }
}

// ── Extension pairing code ───────────────────────────────────────────────────

async function loadPairingCode() {
  try {
    const d = await fetch(`${API}/pairing_code`).then(r => r.json());
    if (d.code) document.getElementById("nav-pair").textContent = `pair code ${d.code}`;
  } catch {}
}

// ── Init ──────────────────────────────────────────────────────────────────────

async function init() {
  await Promise.all([
    pollLive(), loadToday(), loadRecords(), loadScoreHistory(), loadWeekly(),
    loadHeatmap(), loadTimeline(), loadForecast(), loadDistractions(),
    loadBlocklist(), loadSessions(), loadSummaries(), loadAIStatus(), loadAchievements(),
    loadPowerBlocking(), loadPairingCode()
  ]);
  loadAdvice();
}

init();

// Refresh intervals
setInterval(pollLive,    3000);
setInterval(loadTimeline,10000);
setInterval(loadAdvice,  60000);
setInterval(checkNewBadges, 15000);
setInterval(loadPairingCode, 30000);
setInterval(()=>{ loadScoreHistory(parseInt(document.getElementById("history-range").value)); loadToday(); loadDistractions(); }, 30000);
setInterval(()=>{ loadSessions(); loadSummaries(); loadBlocklist(); loadRecords(); loadForecast(); loadPowerBlocking(); }, 90000);
