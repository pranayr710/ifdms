import re
from core.models import ActivitySnapshot, BrowserState

# Compiled once at import time — used in YouTube NLP path
_WORD_RE = re.compile(r'\w+')

# Browser process names on Windows; used to decide whether browser.url is fresh
_BROWSER_PROCS = frozenset({
    "chrome.exe", "msedge.exe", "brave.exe", "firefox.exe",
    "opera.exe", "chromium.exe", "vivaldi.exe",
})


class ConceptRules:
    # Single-word study signals (matched against tokenised title)
    STUDY_KEYWORDS = frozenset({
        # Generic academic / instructional
        "tutorial", "lecture", "course", "explained", "documentation",
        "learn", "programming", "algorithm", "physics", "chemistry",
        "math", "biology", "history", "economics", "science", "study",
        "lesson", "training", "bootcamp", "workshop", "masterclass",
        "fundamentals", "basics", "introduction", "beginner", "advanced",
        "guide", "walkthrough", "project", "implement", "build",
        # Programming languages & frameworks (strong study signal)
        "python", "java", "javascript", "typescript", "react", "angular",
        "vue", "nodejs", "golang", "rust", "kotlin", "swift", "php",
        "ruby", "scala", "dart", "flutter", "android", "ios", "cpp",
        "html", "css", "sql", "nosql", "mongodb", "firebase", "django",
        "flask", "fastapi", "spring", "laravel", "rails", "express",
        # Tech concepts
        "coding", "developer", "software", "engineering", "devops",
        "docker", "kubernetes", "git", "api", "rest", "graphql",
        "database", "ml", "ai", "neural", "blockchain", "cybersecurity",
        "networking", "linux", "bash", "powershell", "regex",
        # Institutions / platforms
        "mit", "stanford", "nptel", "coursera", "udemy", "freecodecamp",
        "leetcode", "hackerrank", "codecademy",
    })

    # Multi-word phrases checked as substrings (not tokenised)
    STUDY_PHRASES = frozenset({
        "how to", "deep dive", "crash course", "from scratch",
        "step by step", "full course", "complete guide", "for beginners",
        "data structure", "machine learning", "web development",
        "full stack", "backend", "frontend", "object oriented",
        "design pattern", "system design", "interview prep",
    })

    DISTRACTION_SITES = frozenset({
        "reddit.com", "instagram.com", "twitter.com", "x.com",
        "tiktok.com", "facebook.com", "9gag.com", "buzzfeed.com",
        "twitch.tv", "discord.com",
    })

    # Title keywords for distraction detection when no URL is available.
    # Kept separate from DISTRACTION_SITES because window titles may contain
    # brand names even when the URL cannot be read (e.g., native apps).
    DISTRACTION_TITLE_KW = frozenset({
        "instagram", "tiktok", "facebook", "reddit", "twitter",
        "shorts", "reels", "9gag", "buzzfeed", "snapchat",
    })

    DEEP_FOCUS_APPS = frozenset({
        "code", "visual studio", "intellij", "pycharm", "vim", "nvim",
        "emacs", "sublime", "atom", "eclipse", "android studio", "xcode",
        "terminal", "cmd", "powershell", "jupyter",
    })

    STUDY_SITES = frozenset({
        # Original
        "notion.so", "github.com", "stackoverflow.com", "chatgpt.com",
        "docs.google.com", "coursera.org", "udemy.com", "edx.org",
        "khanacademy.org", "medium.com", "dev.to", "arxiv.org",
        "wikipedia.org", "w3schools.com", "mdn web docs",
        # Coding / data science environments
        "colab.research.google.com", "kaggle.com", "huggingface.co",
        "replit.com", "codepen.io", "jsfiddle.net", "codesandbox.io",
        "leetcode.com", "hackerearth.com", "codechef.com", "codeforces.com",
        "hackerrank.com", "atcoder.jp", "projecteuler.net",
        # Dev references / learning
        "gitlab.com", "bitbucket.org", "devdocs.io",
        "developer.mozilla.org", "developer.android.com",
        "developer.apple.com", "learn.microsoft.com", "docs.microsoft.com",
        "docs.python.org", "docs.djangoproject.com", "docs.aws.amazon.com",
        "cloud.google.com", "console.cloud.google.com",
        "towardsdatascience.com", "paperswithcode.com",
        "geeksforgeeks.org", "tutorialspoint.com", "javatpoint.com",
        "programiz.com", "exercism.org", "theodinproject.com",
        "deeplearning.ai", "fast.ai", "openai.com",
        # Writing / research
        "overleaf.com", "wolframalpha.com", "scholar.google.com",
        "pubmed.ncbi.nlm.nih.gov", "jstor.org", "researchgate.net",
        # Productivity / work
        "trello.com", "asana.com", "linear.app", "jira.atlassian.com",
        "confluence.atlassian.com", "figma.com", "miro.com",
        "airtable.com", "coda.io", "obsidian.md",
    })

    # Sites that get NEUTRAL (research/search) rather than DISTRACTION
    NEUTRAL_SITES = frozenset({
        "google.com", "bing.com", "duckduckgo.com", "yahoo.com",
        "ecosia.org", "startpage.com", "brave.search", "perplexity.ai",
        "claude.ai", "bard.google.com", "gemini.google.com",
        "xkcd.com", "news.ycombinator.com", "lobste.rs",
    })

    # Sites whitelisted in exam mode as legitimate study resources
    # Study/focus music keywords — presence means NEUTRAL (not DISTRACTION)
    MUSIC_KEYWORDS = frozenset({
        "lofi", "lo-fi", "study music", "focus music", "chill beats",
        "ambient", "instrumental", "piano", "relaxing music",
        "background music", "coding music", "concentration music",
        "meditation", "white noise", "rain sounds", "cafe music",
        "chillhop", "synthwave", "jazz", "classical music",
    })

    EXAM_FOCUS_SITES = frozenset({
        "github.com", "stackoverflow.com", "docs.", "wikipedia.org",
        "arxiv.org", "docs.python.org", "docs.djangoproject.com",
        "developer.mozilla.org", "learn.microsoft.com",
    })


class IntentClassifier:
    def __init__(self):
        self._extra_distraction: set = set()
        self._extra_focus: set = set()
        self._blocked_domains: set = set()   # explicitly user-blocked domains

    def update_adaptive_rules(self, distraction_domains: set, focus_domains: set):
        self._extra_distraction = distraction_domains
        self._extra_focus = focus_domains

    def update_blocklist(self, blocked_domains: list):
        """Treat user-blocked domains as DISTRACTION immediately, not just on next navigation."""
        self._blocked_domains = set(blocked_domains)

    def classify(self, snapshot: ActivitySnapshot,
                 browser: BrowserState = None) -> str:
        # ── URL resolution ────────────────────────────────────────────────────
        # Only trust browser.url when the browser is actually the foreground app.
        # If VS Code / Terminal is active, browser.url is stale (last visited tab)
        # and must not override the window-title-based classification.
        url = ""
        browser_is_foreground = snapshot.process_name.lower() in _BROWSER_PROCS
        if browser_is_foreground:
            if browser and browser.url:
                url = browser.url.lower()
            elif snapshot.browser_url:
                url = (snapshot.browser_url or "").lower()

        title_lower = snapshot.window_title.lower()

        # ── Idle / drift ──────────────────────────────────────────────────────
        if snapshot.idle_time_sec > 120:
            return "DRIFT"

        # ── Exam mode ─────────────────────────────────────────────────────────
        if browser and browser.exam_mode:
            return self._classify_exam_mode(url, title_lower)

        # ── Native coding apps (checked before URL rules) ─────────────────────
        if any(app in title_lower for app in ConceptRules.DEEP_FOCUS_APPS):
            return "DEEP_FOCUS"
        if any(kw in title_lower for kw in ("code", "debug", "compile", "git", "terminal")):
            return "DEEP_FOCUS"

        # ── YouTube content analysis — MUST run before blocklist ──────────────
        # Reason: youtube.com may be in the user's blocklist, but educational
        # videos and study music should never be penalised regardless.
        # The blocklist only applies to clearly non-educational YouTube.
        if "youtube.com" in url or "youtube" in title_lower:
            # Music check FIRST — "lofi beats to study" contains "study" which
            # would match STUDY_KEYWORDS; music wins so score stays at 0 not +1.
            if any(mk in title_lower for mk in ConceptRules.MUSIC_KEYWORDS):
                return "NEUTRAL"  # focus/study music — no penalty, no bonus
            words = set(_WORD_RE.findall(title_lower))
            if ConceptRules.STUDY_KEYWORDS & words:
                return "STUDY"
            if any(ph in title_lower for ph in ConceptRules.STUDY_PHRASES):
                return "STUDY"
            # Non-educational YouTube → DISTRACTION (blocklist or default)
            return "DISTRACTION"

        # ── User blocklist (non-YouTube domains) ──────────────────────────────
        if url and any(d in url for d in self._blocked_domains):
            return "DISTRACTION"

        # ── Adaptive learned rules ────────────────────────────────────────────
        if any(d in url for d in self._extra_distraction):
            return "DISTRACTION"
        if any(f in url for f in self._extra_focus):
            return "DEEP_FOCUS"

        # ── URL-based distraction ─────────────────────────────────────────────
        if any(d in url for d in ConceptRules.DISTRACTION_SITES):
            return "DISTRACTION"

        # ── Title-based distraction (catches social apps without URL) ─────────
        if any(d in title_lower for d in ConceptRules.DISTRACTION_TITLE_KW):
            return "DISTRACTION"

        # ── Known study / work sites ──────────────────────────────────────────
        if any(s in url for s in ConceptRules.STUDY_SITES):
            return "DEEP_FOCUS"

        # ── Search engines / generic browsing → NEUTRAL ───────────────────────
        if any(s in url for s in ConceptRules.NEUTRAL_SITES):
            return "NEUTRAL"

        # ── Background distraction — only penalise native-app context ─────────
        # browser URL is not set (non-browser foreground), so a visible
        # distracting background window is a soft focus drift.
        if snapshot.bg_distraction and not url:
            return "DRIFT"

        return "NEUTRAL"

    def _classify_exam_mode(self, url: str, title: str) -> str:
        """Exam mode: only whitelisted educational content counts as focus."""
        if any(s in url for s in ConceptRules.EXAM_FOCUS_SITES):
            return "DEEP_FOCUS"
        if any(app in title for app in ConceptRules.DEEP_FOCUS_APPS):
            return "DEEP_FOCUS"
        return "NEUTRAL"
