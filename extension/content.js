// IFDMS content script — runs in every page context
// Listens for nudge/overlay commands from background, tracks scroll depth
//
// CRITICAL: We hold a long-lived port open so the MV3 service worker stays
// alive for real-time polling (setInterval in background.js requires this).
// Without the port the SW is killed after ~30s and polling stops entirely.

let _keepalivePort = null;
function connectKeepalive() {
  try {
    _keepalivePort = chrome.runtime.connect({ name: "ifdms-keepalive" });
    _keepalivePort.onDisconnect.addListener(() => {
      _keepalivePort = null;
      setTimeout(connectKeepalive, 1000);   // re-connect if SW restarts
    });
  } catch {}
}
connectKeepalive();

let scrollDepth = 0;
let maxScroll = 0;
let scrollTimer = null;

window.addEventListener("scroll", () => {
  const pct = Math.round((window.scrollY / (document.body.scrollHeight - window.innerHeight)) * 100);
  if (pct > maxScroll) maxScroll = pct;
  clearTimeout(scrollTimer);
  scrollTimer = setTimeout(() => {
    chrome.runtime.sendMessage({
      type: "scroll_depth",
      payload: { depth: maxScroll, url: location.href }
    }).catch(() => {});
  }, 2000);
}, { passive: true });

// Video watch-time detection (YouTube, etc.)
let videoTimer = null;
const checkVideo = () => {
  const video = document.querySelector("video");
  if (video && !video.paused) {
    chrome.runtime.sendMessage({
      type: "video_playing",
      payload: { url: location.href, title: document.title, currentTime: video.currentTime }
    }).catch(() => {});
  }
};
setInterval(checkVideo, 10000);

// Listen for messages from background
chrome.runtime.onMessage.addListener((msg) => {
  if (msg.type === "show_nudge") {
    showNudge(msg.message);
  }
});

function showNudge(message) {
  if (document.getElementById("ifdms-nudge")) return;
  const el = document.createElement("div");
  el.id = "ifdms-nudge";
  el.style.cssText = `
    position:fixed;top:20px;right:20px;z-index:2147483647;
    background:#1a1a2e;color:#e74c3c;font-family:monospace;
    font-size:15px;font-weight:bold;padding:14px 20px;
    border-radius:10px;border:2px solid #e74c3c;
    box-shadow:0 4px 20px rgba(231,76,60,0.5);
    cursor:pointer;
  `;
  el.textContent = "⚠ " + message;
  el.onclick = () => el.remove();
  document.body.appendChild(el);
  setTimeout(() => el && el.remove(), 6000);
}
