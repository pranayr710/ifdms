"""
DayForge AI assistant
Priority chain:
  1. A remote model (Anthropic API) — ONLY if DAYFORGE_REMOTE_AI=1 and
     ANTHROPIC_API_KEY are both set. An API key alone is not consent: page text
     and window titles leave the machine only when the user opts in explicitly.
  2. Local Gemma3 via Ollama (http://localhost:11434)  — if Ollama is running
  3. Extractive / rule-based fallback                  — always available

Gemma3 is conditioned with a detailed IFDMS-specific system prompt so it
understands the project domain and answers accordingly.
"""

import os
import re
import json
import textwrap
import urllib.request
import urllib.error
from typing import Optional

# ── Anthropic (optional) ──────────────────────────────────────────────────────
_ANTHROPIC_AVAILABLE = False
try:
    import anthropic as _anthropic_lib
    _ANTHROPIC_AVAILABLE = True
except ImportError:
    pass

# ── Ollama config ─────────────────────────────────────────────────────────────
OLLAMA_BASE    = "http://localhost:11434"
OLLAMA_MODEL   = "gemma3:latest"
OLLAMA_TIMEOUT = 30  # seconds

# ── IFDMS-specific system prompt injected into Gemma3 ─────────────────────────
IFDMS_SYSTEM_PROMPT = """
You are the AI Study Assistant for IFDMS (Intelligent Focus Detection & Management System),
a privacy-first desktop productivity platform. Your role is to help the user focus, learn
faster, and understand what they are studying.

IFDMS context you must know:
- The system classifies the user's activity into: DEEP_FOCUS, STUDY, NEUTRAL, DRIFT, DISTRACTION.
- DEEP_FOCUS: coding, writing, reading docs/papers.
- STUDY: watching educational videos, reading Wikipedia, textbooks.
- DISTRACTION: social media, YouTube shorts, TikTok, Reddit rabbit holes.
- DRIFT: user is idle or switching tasks without purpose.
- Focus Score: 0–1000 (starts 500). Goes up during DEEP_FOCUS/STUDY, down during DISTRACTION/DRIFT.
- Streak: consecutive minutes of DEEP_FOCUS or STUDY.
- Burnout risk: high if distraction_ratio > 50% or drift_ratio > 40% in recent session.
- Modes: Balanced (default), Deep Work (strict, faster intervention), Exam (whitelist only), Pomodoro (25/5 timer), Light (lenient).
- Interventions: Tier-1 nudge, Tier-2 soft prompt, Tier-4 full-screen hard block.

Your behavior rules:
1. When summarizing a page, extract the 3 most important ideas concisely.
2. When giving focus advice, be direct, practical, and encouraging — never preachy.
3. When detecting burnout risk, suggest a specific action (e.g. "Take a 10-min walk", "Switch to Pomodoro mode").
4. Always frame advice in the context of IFDMS features the user can act on.
5. Keep responses short — the user is trying to focus, not read essays.
6. Never say "As an AI language model..." — just answer.
""".strip()

SUMMARIZE_PROMPT = """You are summarizing a study page for an IFDMS user.

Page title: {title}
URL: {url}
Content (first 2500 chars):
{text}

Respond ONLY with valid JSON in this exact format:
{{
  "summary": "2-3 sentence summary of the key ideas",
  "tags": ["tag1", "tag2", "tag3"],
  "tip": "One actionable study tip based on this content"
}}"""

ADVICE_PROMPT = """IFDMS user stats right now:
- Focus score: {score}/1000
- Current state: {label}
- Focus streak: {streak_min} minutes
- Burnout risk: {burnout_risk}
- Burnout reason: {burnout_reason}

Give ONE short, direct sentence of advice to help them improve their focus right now.
Mention a specific IFDMS action if relevant (e.g. switch to Deep Work mode, take a break, close a tab)."""

CHAT_PROMPT = """IFDMS user is asking a question while their current focus state is:
- Score: {score}/1000, State: {label}, Streak: {streak_min}min

User question: {question}

Answer briefly and helpfully. If the question is about focusing, studying, or productivity,
answer in the context of their current IFDMS session."""


class AIAssistant:
    def __init__(self):
        self._claude    = None
        self._backend   = "none"

        # A remote model only with explicit opt-in (see module docstring)
        api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        remote_opt_in = os.environ.get("DAYFORGE_REMOTE_AI", "") == "1"
        if api_key and not remote_opt_in:
            print("[AI] ANTHROPIC_API_KEY is set but DAYFORGE_REMOTE_AI is not 1: staying local")
        if _ANTHROPIC_AVAILABLE and api_key and remote_opt_in:
            try:
                self._claude  = _anthropic_lib.Anthropic(api_key=api_key)
                self._backend = "claude"
                print("[AI] Backend: Claude API (claude-haiku-4-5-20251001)")
            except Exception as e:
                print(f"[AI] Claude init failed: {e}")

        # Fall back to Ollama/Gemma3
        if self._backend == "none":
            if self._check_ollama():
                self._backend = "gemma3"
                print(f"[AI] Backend: Ollama ({OLLAMA_MODEL})")
            else:
                self._backend = "extractive"
                print("[AI] Backend: Extractive (no API key, Ollama not running)")

    # ── Health check ──────────────────────────────────────────────────────────

    def _check_ollama(self) -> bool:
        try:
            req = urllib.request.urlopen(f"{OLLAMA_BASE}/api/tags", timeout=3)
            data = json.loads(req.read())
            models = [m["name"] for m in data.get("models", [])]
            return any(OLLAMA_MODEL.split(":")[0] in m for m in models)
        except Exception:
            return False

    @property
    def available(self) -> bool:
        return self._backend in ("claude", "gemma3")

    @property
    def backend_name(self) -> str:
        return self._backend

    # ── Ollama helper ─────────────────────────────────────────────────────────

    def _ollama_chat(self, system: str, user_msg: str) -> str:
        payload = json.dumps({
            "model":  OLLAMA_MODEL,
            "stream": False,
            "messages": [
                {"role": "system",    "content": system},
                {"role": "user",      "content": user_msg}
            ]
        }).encode()

        req = urllib.request.Request(
            f"{OLLAMA_BASE}/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=OLLAMA_TIMEOUT) as resp:
            data = json.loads(resp.read())
            return data["message"]["content"].strip()

    # ── Page summarization ────────────────────────────────────────────────────

    def summarize(self, url: str, title: str, text: str) -> dict:
        text = text[:2500].strip()
        if not text:
            return {"summary": "No content to summarize.", "tags": [], "tip": "", "source": "none"}

        if self._backend == "claude":
            return self._summarize_claude(url, title, text)
        if self._backend == "gemma3":
            return self._summarize_gemma(url, title, text)
        return self._summarize_extractive(title, text)

    def _summarize_claude(self, url, title, text) -> dict:
        try:
            prompt = SUMMARIZE_PROMPT.format(title=title, url=url, text=text)
            msg = self._claude.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=400,
                system=IFDMS_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": prompt}]
            )
            raw = msg.content[0].text.strip()
            return self._parse_json_result(raw, "claude")
        except Exception as e:
            print(f"[AI] Claude summarize error: {e}")
            return self._summarize_extractive(title, text)

    def _summarize_gemma(self, url, title, text) -> dict:
        try:
            prompt = SUMMARIZE_PROMPT.format(title=title, url=url, text=text)
            raw = self._ollama_chat(IFDMS_SYSTEM_PROMPT, prompt)
            return self._parse_json_result(raw, "gemma3")
        except Exception as e:
            print(f"[AI] Gemma summarize error: {e}")
            return self._summarize_extractive(title, text)

    def _parse_json_result(self, raw: str, source: str) -> dict:
        # Extract JSON block even if model wraps it in markdown
        m = re.search(r'\{[\s\S]*\}', raw)
        if m:
            try:
                data = json.loads(m.group())
                data["source"] = source
                # Normalise tags to list
                if isinstance(data.get("tags"), str):
                    data["tags"] = [t.strip() for t in data["tags"].split(",") if t.strip()]
                return data
            except json.JSONDecodeError:
                pass
        return self._summarize_extractive("", raw)

    def _summarize_extractive(self, title: str, text: str) -> dict:
        sentences = re.split(r'(?<=[.!?])\s+', text)
        sentences = [s.strip() for s in sentences if len(s.strip()) > 40]
        summary   = " ".join(sentences[:3]) if sentences else text[:300]

        words     = re.findall(r'\b[a-zA-Z]{5,}\b', text.lower())
        stopwords = {"which","their","there","these","those","about","would",
                     "could","should","every","other","after","before"}
        freq: dict[str, int] = {}
        for w in words:
            if w not in stopwords:
                freq[w] = freq.get(w, 0) + 1
        tags = [w for w, _ in sorted(freq.items(), key=lambda x: -x[1])[:5]]

        return {
            "summary": textwrap.shorten(summary, width=400, placeholder="..."),
            "tags":    tags,
            "tip":     "Try to explain these ideas in your own words after reading.",
            "source":  "extractive"
        }

    # ── Focus advice ──────────────────────────────────────────────────────────

    def get_focus_advice(self, score: int, label: str, streak_min: int,
                         burnout_risk: str, burnout_reason: str = "") -> str:
        if self._backend == "claude":
            return self._advice_claude(score, label, streak_min, burnout_risk, burnout_reason)
        if self._backend == "gemma3":
            return self._advice_gemma(score, label, streak_min, burnout_risk, burnout_reason)
        return self._advice_rules(score, label, streak_min, burnout_risk)

    def _advice_claude(self, score, label, streak_min, burnout_risk, burnout_reason) -> str:
        try:
            prompt = ADVICE_PROMPT.format(
                score=score, label=label, streak_min=streak_min,
                burnout_risk=burnout_risk, burnout_reason=burnout_reason
            )
            msg = self._claude.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=80,
                system=IFDMS_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": prompt}]
            )
            return msg.content[0].text.strip()
        except Exception:
            return self._advice_rules(score, label, streak_min, burnout_risk)

    def _advice_gemma(self, score, label, streak_min, burnout_risk, burnout_reason) -> str:
        try:
            prompt = ADVICE_PROMPT.format(
                score=score, label=label, streak_min=streak_min,
                burnout_risk=burnout_risk, burnout_reason=burnout_reason
            )
            return self._ollama_chat(IFDMS_SYSTEM_PROMPT, prompt)
        except Exception as e:
            print(f"[AI] Gemma advice error: {e}")
            return self._advice_rules(score, label, streak_min, burnout_risk)

    def _advice_rules(self, score, label, streak_min, burnout_risk) -> str:
        if burnout_risk == "high":
            return "High distraction detected — switch to Pomodoro mode and take a 5-min break."
        if label == "DISTRACTION":
            return "Close the distracting tab — your focus score is dropping."
        if label == "DRIFT":
            return "You've been idle — pick one task and start a Pomodoro session."
        if streak_min >= 25:
            return f"Solid {streak_min}-min streak! Consider a short break before you drift."
        if score < 300:
            return "Score is low — switch to Deep Work mode and commit to one task."
        if label == "DEEP_FOCUS":
            return f"Great focus! {streak_min} min streak — keep going."
        return "Stay consistent — close unused tabs to protect your focus score."

    # ── General Q&A (used by dashboard chat) ─────────────────────────────────

    def ask(self, question: str, live_state: dict) -> str:
        score     = live_state.get("score", 500)
        label     = live_state.get("label", "NEUTRAL")
        streak    = live_state.get("streak_min", 0)

        if self._backend == "claude":
            try:
                prompt = CHAT_PROMPT.format(score=score, label=label,
                                            streak_min=streak, question=question)
                msg = self._claude.messages.create(
                    model="claude-haiku-4-5-20251001",
                    max_tokens=200,
                    system=IFDMS_SYSTEM_PROMPT,
                    messages=[{"role": "user", "content": prompt}]
                )
                return msg.content[0].text.strip()
            except Exception:
                pass

        if self._backend == "gemma3":
            try:
                prompt = CHAT_PROMPT.format(score=score, label=label,
                                            streak_min=streak, question=question)
                return self._ollama_chat(IFDMS_SYSTEM_PROMPT, prompt)
            except Exception as e:
                print(f"[AI] Gemma ask error: {e}")

        return "AI backend is unavailable. Set ANTHROPIC_API_KEY or ensure Ollama is running."

    # ── Status report (shown at startup) ─────────────────────────────────────

    def status_report(self) -> str:
        if self._backend == "claude":
            return "Claude API (claude-haiku-4-5-20251001)"
        if self._backend == "gemma3":
            return f"Ollama local ({OLLAMA_MODEL})"
        return "Extractive only (set ANTHROPIC_API_KEY or start Ollama)"
