import re
import time

from core.matching import brand_of, has_any_word, has_word, host_in, host_of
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
        "ecosia.org", "startpage.com", "search.brave.com", "perplexity.ai",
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


# ── Added rules (see core/matching.py for why matching is by word / host) ────

# Programs that are coding or terminal work whatever their window title says.
CODING_PROCESSES = frozenset({
    "code.exe", "code - insiders.exe", "cursor.exe", "windsurf.exe", "zed.exe",
    "idea64.exe", "pycharm64.exe", "webstorm64.exe", "clion64.exe", "goland64.exe",
    "rider64.exe", "phpstorm64.exe", "datagrip64.exe", "studio64.exe", "devenv.exe",
    "eclipse.exe", "sublime_text.exe", "notepad++.exe", "atom.exe",
    "windowsterminal.exe", "wt.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
    "mintty.exe", "git-bash.exe", "bash.exe", "wsl.exe", "vim.exe", "nvim.exe", "emacs.exe",
})

# Editor/terminal names as whole words in a non-browser window title.
CODING_TITLE_WORDS = frozenset({
    "visual studio code", "visual studio", "intellij idea", "pycharm", "webstorm",
    "android studio", "eclipse ide", "sublime text", "neovim", "jupyterlab",
    "windows powershell", "command prompt", "git bash",
})

# Learning and coding sites by the name they put in the page title, so they are
# recognised even when the extension is not connected and there is no URL
# (a Coursera reading is titled "Reading: ... | Coursera").
STUDY_TITLE_SITES = frozenset({
    "coursera", "udemy", "edx", "khan academy", "nptel", "swayam", "leetcode",
    "geeksforgeeks", "stack overflow", "github", "gitlab", "w3schools", "mdn web docs",
    "codechef", "codeforces", "hackerrank", "hackerearth", "atcoder", "kaggle",
    "colaboratory", "google colab", "jupyter", "overleaf", "notion", "wikipedia",
    "programiz", "javatpoint", "tutorialspoint", "freecodecamp", "codecademy",
    "datacamp", "pluralsight", "linkedin learning", "brilliant", "scaler",
    "unacademy", "neetcode", "takeuforward", "interviewbit", "exercism",
    "the odin project", "cs50", "mit opencourseware", "google docs", "google scholar",
    "arxiv", "researchgate", "devdocs", "python.org documentation",
})

# Idle limits: without input for this long, the user has drifted away...
IDLE_DRIFT_SEC = 120
# ...unless they are reading or watching study material, which needs no input.
READING_IDLE_SEC = 15 * 60
WATCHING_IDLE_SEC = 2 * 60 * 60
# Browser state older than this is ignored (the extension disconnected).
BROWSER_STATE_MAX_AGE_SEC = 10


class IntentClassifier:
    def __init__(self):
        self._extra_distraction: set = set()
        self._extra_focus: set = set()
        self._blocked_domains: set = set()   # explicitly user-blocked domains
        self._allowed: tuple = ()             # work sites for the planned block

    def update_adaptive_rules(self, distraction_domains: set, focus_domains: set):
        self._extra_distraction = distraction_domains
        self._extra_focus = focus_domains

    def update_blocklist(self, blocked_domains: list):
        """Treat user-blocked domains as DISTRACTION immediately, not just on next navigation."""
        self._blocked_domains = set(blocked_domains)

    def set_allowed(self, domains) -> None:
        """Sites that count as work during the current planned block
        (e.g. youtube.com in a lecture block), whatever the other rules say."""
        self._allowed = tuple(domains)

    def is_blocked_url(self, url: str) -> bool:
        return host_in(host_of(url), self._blocked_domains)

    def classify(self, snapshot: ActivitySnapshot,
                 browser: BrowserState = None) -> str:
        process = (snapshot.process_name or "").lower()
        title_lower = (snapshot.window_title or "").lower()
        browser_is_foreground = process in _BROWSER_PROCS

        # The extension's URL, only while the browser is in front and the
        # extension has reported recently. Otherwise classify by title alone.
        url = ""
        if browser_is_foreground:
            fresh = browser and browser.url and (
                time.time() - (browser.last_updated or 0) <= BROWSER_STATE_MAX_AGE_SEC)
            if fresh:
                url = browser.url.lower()
            elif snapshot.browser_url:
                url = snapshot.browser_url.lower()
        host = host_of(url)

        if browser and browser.exam_mode:
            return self._classify_exam_mode(host, title_lower, process)

        label = self._classify_active(process, title_lower, host, browser_is_foreground,
                                      snapshot.bg_distraction)

        # ── Idle ──────────────────────────────────────────────────────────────
        # Reading an article or watching a lecture involves no typing. Study
        # content keeps its label for 15 minutes of no input (2 hours if audio is
        # playing); anything else drifts after 2 minutes.
        idle = snapshot.idle_time_sec
        if idle > IDLE_DRIFT_SEC:
            if label in ("DEEP_FOCUS", "STUDY"):
                limit = WATCHING_IDLE_SEC if snapshot.audio_playing else READING_IDLE_SEC
                if idle <= limit:
                    return label
            return "DRIFT"
        return label

    def _classify_active(self, process: str, title_lower: str, host: str,
                         browser_is_foreground: bool, bg_distraction: bool) -> str:
        # ── Coding tools: by program, not by words like "code" in a title ─────
        if process in CODING_PROCESSES:
            return "DEEP_FOCUS"
        if not browser_is_foreground and has_any_word(title_lower, CODING_TITLE_WORDS):
            return "DEEP_FOCUS"

        # ── Allowed for this planned block (DayForge per-block rules) ─────────
        if self._allowed and (
                (host and host_in(host, self._allowed)) or
                (browser_is_foreground and has_any_word(
                    title_lower, [b for b in map(brand_of, self._allowed) if b]))):
            return "STUDY"

        # ── YouTube: judged by the video title, before the blocklist ──────────
        # youtube.com may be blocklisted, but lectures and study music are not
        # distractions.
        if host_in(host, ("youtube.com", "youtu.be")) or has_word(title_lower, "youtube"):
            if has_any_word(title_lower, ConceptRules.MUSIC_KEYWORDS):
                return "NEUTRAL"
            words = set(_WORD_RE.findall(title_lower))
            if ConceptRules.STUDY_KEYWORDS & words:
                return "STUDY"
            if has_any_word(title_lower, ConceptRules.STUDY_PHRASES):
                return "STUDY"
            return "DISTRACTION"

        # ── The user's blocklist ──────────────────────────────────────────────
        if host and host_in(host, self._blocked_domains):
            return "DISTRACTION"

        # ── Known sites by URL ────────────────────────────────────────────────
        if host and host_in(host, ConceptRules.DISTRACTION_SITES):
            return "DISTRACTION"
        if host and host_in(host, ConceptRules.STUDY_SITES):
            return "DEEP_FOCUS"

        # ── Known sites by title (no URL, e.g. extension not paired) ──────────
        if has_any_word(title_lower, ConceptRules.DISTRACTION_TITLE_KW):
            return "DISTRACTION"
        if browser_is_foreground and has_any_word(title_lower, STUDY_TITLE_SITES):
            return "DEEP_FOCUS"

        # ── What the user's own history says about this site ─────────────────
        if host and host_in(host, self._extra_distraction):
            return "DISTRACTION"
        if host and host_in(host, self._extra_focus):
            return "DEEP_FOCUS"

        # ── Study pages on other sites: by the words in the title ─────────────
        # Two study words, or one study phrase. One word is not enough outside
        # YouTube: "build", "guide" or "project" appear on shopping and news pages.
        if browser_is_foreground:
            words = set(_WORD_RE.findall(title_lower))
            if len(ConceptRules.STUDY_KEYWORDS & words) >= 2 or \
                    has_any_word(title_lower, ConceptRules.STUDY_PHRASES):
                return "STUDY"

        if host and host_in(host, ConceptRules.NEUTRAL_SITES):
            return "NEUTRAL"

        # A distracting window visible behind a non-browser app: soft drift.
        if bg_distraction and not browser_is_foreground:
            return "DRIFT"
        return "NEUTRAL"

    def _classify_exam_mode(self, host: str, title: str, process: str) -> str:
        """Exam mode: only whitelisted educational content counts as focus."""
        if host and host_in(host, ConceptRules.EXAM_FOCUS_SITES):
            return "DEEP_FOCUS"
        if process in CODING_PROCESSES:
            return "DEEP_FOCUS"
        return "NEUTRAL"
