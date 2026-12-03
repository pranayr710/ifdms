"""
Matching helpers shared by the classifier and the gatekeeper.

Plain substring tests caused most misclassifications: "x.com" matched
dropbox.com, "code" matched "decode" and "QR code", "git" matched "digital",
"atom" matched "anatomy", and a blocklist entry "x.com" became the title
keyword "x", which matched almost every window. Everything here matches whole
hostnames and whole words instead.
"""

from __future__ import annotations

import re
from functools import lru_cache
from urllib.parse import urlsplit


def host_of(url: str) -> str:
    """'https://www.coursera.org/learn/x' -> 'coursera.org' (lowercase, no www.)."""
    if not url:
        return ""
    try:
        host = urlsplit(url if "://" in url else "//" + url).hostname or ""
    except ValueError:
        return ""
    host = host.lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def host_matches(host: str, domain: str) -> bool:
    """True if host is domain or a subdomain of it: m.youtube.com matches youtube.com,
    dropbox.com does not match x.com. A domain written with a path ("docs.google.com")
    or a trailing dot ("docs.") is matched as a host prefix/suffix accordingly."""
    if not host or not domain:
        return False
    d = domain.lower().strip()
    d = d[4:] if d.startswith("www.") else d
    if d.endswith("."):                       # "docs." = any host starting with docs.
        return host.startswith(d)
    return host == d or host.endswith("." + d)


def host_in(host: str, domains) -> bool:
    return any(host_matches(host, d) for d in domains)


@lru_cache(maxsize=4096)
def _word_re(phrase: str) -> re.Pattern:
    # \b does not work next to symbols like "c++" or ".net", so use explicit
    # "not a letter or digit" guards on both sides.
    return re.compile(r"(?<![a-z0-9])" + re.escape(phrase.lower()) + r"(?![a-z0-9])")


def has_word(text: str, phrase: str) -> bool:
    """Whole-word / whole-phrase match, case-insensitive."""
    return bool(text) and bool(_word_re(phrase).search(text.lower()))


def has_any_word(text: str, phrases) -> bool:
    return any(has_word(text, p) for p in phrases)


# Second-level labels that are not a brand: for "x.co.uk" the brand is "x".
_SUFFIX_LABELS = {"co", "com", "org", "net", "ac", "gov", "edu"}


def brand_of(domain: str) -> str:
    """The name a site's window titles usually contain:
    'web.whatsapp.com' -> 'whatsapp', 'youtube.com' -> 'youtube', 'bbc.co.uk' -> 'bbc'.
    Returns '' when the name is too short to match titles safely ('x.com' -> '')."""
    labels = [l for l in domain.lower().strip().split(".") if l]
    if labels and labels[0] == "www":
        labels = labels[1:]
    if len(labels) < 2:
        return ""
    labels = labels[:-1]                         # drop the TLD
    if len(labels) >= 2 and labels[-1] in _SUFFIX_LABELS:
        labels = labels[:-1]                     # co.uk, ac.in, ...
    brand = labels[-1]
    return brand if len(brand) >= 4 else ""
