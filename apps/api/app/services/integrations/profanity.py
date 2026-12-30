"""The offline word check on what a publisher wrote, for an instance with no model to review it."""

import re

# Kept small: a safety net against obvious slurs.
_PROFANITY: frozenset[str] = frozenset(
    {
        "fuck",
        "shit",
        "bitch",
        "cunt",
        "asshole",
        "bastard",
        "dick",
        "pussy",
        "slut",
        "whore",
        "nigger",
        "nigga",
        "faggot",
        "fag",
        "retard",
        "rape",
        "cum",
        "cock",
        "wank",
        "twat",
        "douche",
        "jerkoff",
        "motherfucker",
        "bollocks",
        "bugger",
        "prick",
        "spastic",
        "nazi",
        "kike",
        "spic",
        "chink",
        "coon",
        "dyke",
        "tranny",
    }
)

# Leetspeak / obfuscation normalization so "f.u.c.k", "sh1t", "@ss" are caught.
_LEET = str.maketrans(
    {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"}
)
_NON_ALNUM = re.compile(r"[^a-z0-9]+")

# Terms long enough to match safely as substrings of the separator-collapsed
# text (catches "f u c k" / "f.u.c.k"). Short terms only run as exact tokens
# so they don't flag benign words ("cum" in "document", "fag" in "falcon").
_COLLAPSED_SUBSTRING_TERMS: frozenset[str] = frozenset(
    term for term in _PROFANITY if len(term) >= 4
)


def contains_profanity(text: str) -> bool:
    """Return True if text holds a listed word, spelled plainly or disguised."""
    lowered = text.lower().translate(_LEET)
    collapsed = _NON_ALNUM.sub("", lowered)
    spaced = _NON_ALNUM.sub(" ", lowered)
    tokens = set(spaced.split())
    if tokens & _PROFANITY:
        return True
    return any(word in collapsed for word in _COLLAPSED_SUBSTRING_TERMS)
