"""The classifier and the matching rules behind it. These cover the cases that
were reported broken: Coursera not recognised, "x.com" matching dropbox.com,
words like "decode" counting as coding, and reading going DRIFT after 2 minutes."""

import time

import pytest

from core.classifier import IntentClassifier
from core.matching import brand_of, has_word, host_matches, host_of
from core.models import ActivitySnapshot, BrowserState


def snap(title, process="chrome.exe", idle=0.0, audio=False, bg=False):
    return ActivitySnapshot(timestamp=time.time(), window_title=title, process_name=process,
                            browser_url=None, kb_events_sec=0.0, mouse_delta=0.0,
                            idle_time_sec=idle, audio_playing=audio, bg_distraction=bg)


def tab(url, title="", age=0.0, exam=False):
    return BrowserState(url=url, title=title, last_updated=time.time() - age, exam_mode=exam)


@pytest.fixture
def clf():
    return IntentClassifier()


# ── matching helpers ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("url,host", [
    ("https://www.coursera.org/learn/ml", "coursera.org"),
    ("HTTPS://M.YouTube.com/watch?v=1", "m.youtube.com"),
    ("coursera.org/learn", "coursera.org"),
    ("", ""),
])
def test_host_of(url, host):
    assert host_of(url) == host


def test_host_matches_whole_labels_only():
    assert host_matches("m.youtube.com", "youtube.com")
    assert host_matches("x.com", "x.com")
    assert not host_matches("dropbox.com", "x.com")
    assert not host_matches("notyoutube.com", "youtube.com")


def test_has_word_is_whole_word():
    assert has_word("Learn Git in 10 minutes", "git")
    assert not has_word("Digital marketing", "git")
    assert not has_word("Decode this QR", "code")
    assert has_word("C++ tutorial", "c++")


def test_brand_of_skips_short_names():
    assert brand_of("web.whatsapp.com") == "whatsapp"
    assert brand_of("bbc.co.uk") == ""          # 3 letters: too short to match titles
    assert brand_of("youtube.com") == "youtube"
    assert brand_of("x.com") == ""


# ── study sites ──────────────────────────────────────────────────────────────

def test_coursera_by_url(clf):
    assert clf.classify(snap("Week 2 | Coursera"),
                        tab("https://www.coursera.org/learn/ml/lecture/1")) == "DEEP_FOCUS"


def test_coursera_by_title_without_extension(clf):
    # Extension not paired: no URL at all, only the window title
    assert clf.classify(snap("Supervised Machine Learning | Coursera - Google Chrome")) \
        in ("DEEP_FOCUS", "STUDY")


def test_stale_extension_url_is_ignored(clf):
    # The extension last reported Instagram a minute ago; the title says Coursera
    assert clf.classify(snap("Week 2 | Coursera - Google Chrome"),
                        tab("https://instagram.com/", age=60)) in ("DEEP_FOCUS", "STUDY")


def test_study_article_on_unknown_site(clf):
    assert clf.classify(snap("Python tutorial: decorators explained - Google Chrome")) == "STUDY"


# ── false positives that used to happen ──────────────────────────────────────

def test_blocklisted_x_com_does_not_catch_dropbox(clf):
    clf.update_blocklist(["x.com"])
    assert clf.classify(snap("Files - Dropbox"), tab("https://www.dropbox.com/home")) != "DISTRACTION"
    assert clf.classify(snap("Home / X"), tab("https://x.com/home")) == "DISTRACTION"


@pytest.mark.parametrize("title", ["Decode QR codes online", "Digital marketing basics",
                                   "Anatomy of a scandal"])
def test_substrings_are_not_coding(clf, title):
    assert clf.classify(snap(title, process="notepad.exe")) != "DEEP_FOCUS"


def test_editor_is_focus_by_process(clf):
    assert clf.classify(snap("main.py - ifdms", process="Code.exe")) == "DEEP_FOCUS"


def test_youtube_lecture_vs_entertainment(clf):
    assert clf.classify(snap("MIT 6.006 Lecture 1 - YouTube"),
                        tab("https://www.youtube.com/watch?v=1")) == "STUDY"
    assert clf.classify(snap("Funny cats compilation - YouTube"),
                        tab("https://www.youtube.com/watch?v=2")) == "DISTRACTION"


# ── idle ─────────────────────────────────────────────────────────────────────

def test_reading_without_typing_stays_focused(clf):
    s = snap("Week 2 | Coursera - Google Chrome", idle=300)
    assert clf.classify(s) in ("DEEP_FOCUS", "STUDY")


def test_long_lecture_with_audio_stays_focused(clf):
    s = snap("MIT 6.006 Lecture 1 - YouTube", idle=3000, audio=True)
    assert clf.classify(s, tab("https://www.youtube.com/watch?v=1")) == "STUDY"


def test_idle_on_neutral_page_drifts(clf):
    assert clf.classify(snap("Weather today - Google Chrome", idle=300)) == "DRIFT"


def test_away_for_a_long_time_drifts_even_on_study(clf):
    assert clf.classify(snap("Week 2 | Coursera - Google Chrome", idle=3600)) == "DRIFT"
