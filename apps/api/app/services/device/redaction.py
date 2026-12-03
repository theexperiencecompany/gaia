"""Server-side OTP redaction for device-originated text.

Every string that leaves the device bridge (device tool results, run_on_device
output and event payloads) passes through here before it reaches the model or a
trigger. A message is only treated as carrying a code when it names one ("OTP",
"verification code", "कोड", ...); within such a message the 4-8 digit or 6-8
character tokens are replaced with [OTP hidden]. Ordinary messages without a keyword are never touched, and
phone numbers, dates, times, decimals and alphabetic words are protected even
when a keyword is present.
"""

from __future__ import annotations

import re
from typing import Final

OTP_REDACTED_PLACEHOLDER: Final[str] = "[OTP hidden]"

_ENGLISH_KEYWORDS: Final[tuple[str, ...]] = (
    "security code",
    "login code",
    "auth code",
    "one-time",
    "one time",
    "verification",
    "passcode",
    "password",
    "verify",
    "2fa",
    "mfa",
    "otp",
    "pin",
    "code",
)

_HINDI_KEYWORDS: Final[tuple[str, ...]] = (
    "ओ.टी.पी",
    "वन टाइम",
    "सत्यापन",
    "पासवर्ड",
    "ओटीपी",
    "कोड",
    "पिन",
)

_HINGLISH_KEYWORDS: Final[tuple[str, ...]] = ("satyapan", "kod", "pasward")

_ENGLISH_KEYWORD_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:" + "|".join(re.escape(word) for word in _ENGLISH_KEYWORDS) + r")\b",
    re.IGNORECASE,
)
_HINGLISH_KEYWORD_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:" + "|".join(re.escape(word) for word in _HINGLISH_KEYWORDS) + r")\b",
    re.IGNORECASE,
)

_GOOGLE_FORM_RE: Final[str] = r"(?<![0-9A-Za-z])[Gg]-\d{6}(?![0-9A-Za-z])"
_HYPHENATED_RE: Final[str] = r"(?<![0-9A-Za-z])\d{3}-\d{3}(?!\d)(?!-\d)"
_PLAIN_TOKEN_RE: Final[str] = r"(?<![0-9A-Za-z])(?:[0-9A-Za-z]{6,8}|\d{4,8})(?![0-9A-Za-z])"

_CANDIDATE_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?P<google>{_GOOGLE_FORM_RE})"
    rf"|(?P<hyphen>{_HYPHENATED_RE})"
    rf"|(?P<plain>{_PLAIN_TOKEN_RE})"
)

# Protected shapes, matched per message so a candidate token that falls inside
# one of them is left alone even when an OTP keyword is present.
_DATE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{4}|\d{1,2}\.\d{1,2}\.\d{4})\b"
)
_TIME_RE: Final[re.Pattern[str]] = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_PHONE_RE: Final[re.Pattern[str]] = re.compile(r"\+?\d[\d\s().-]{8,}\d")


def _has_otp_keyword(text: str) -> bool:
    """Return whether the message names a code in English, Hindi or Hinglish."""
    if _ENGLISH_KEYWORD_RE.search(text) or _HINGLISH_KEYWORD_RE.search(text):
        return True
    return any(keyword in text for keyword in _HINDI_KEYWORDS)


def _protected_spans(text: str) -> list[tuple[int, int]]:
    """Return character spans of dates, times and phone numbers in the message."""
    spans: list[tuple[int, int]] = []
    for pattern in (_DATE_RE, _TIME_RE, _PHONE_RE):
        spans.extend((match.start(), match.end()) for match in pattern.finditer(text))
    return spans


def _is_decimal_part(text: str, start: int, end: int) -> bool:
    """Return whether the token is the integer or fractional part of a decimal."""
    after = text[end : end + 2]
    before = text[max(0, start - 2) : start]
    after_is_fraction = len(after) == 2 and after[0] == "." and after[1].isdigit()
    before_is_fraction = len(before) == 2 and before[1] == "." and before[0].isdigit()
    return after_is_fraction or before_is_fraction


def _is_protected(text: str, match: re.Match[str], kind: str, spans: list[tuple[int, int]]) -> bool:
    """Return whether a candidate token must survive redaction."""
    if kind != "plain":
        return False

    token = match.group(kind)
    if not any(character.isdigit() for character in token):
        return True

    start, end = match.span()
    if _is_decimal_part(text, start, end):
        return True
    return any(span_start <= start and end <= span_end for span_start, span_end in spans)


def redact_otp_text(text: str, *, allow_otp: bool = False) -> str:
    """Replace OTP-like tokens in a keyword-bearing message with the placeholder.

    A message with no OTP keyword is returned untouched, so ordinary text
    ("Your order #123456 shipped") is never altered. Within a message that does
    name a code, each candidate 4-8 digit or 6-8 alphanumeric token is replaced
    unless it is a phone number, date, time, decimal or alphabetic word.
    """
    if allow_otp or not text or not _has_otp_keyword(text):
        return text

    spans = _protected_spans(text)
    parts: list[str] = []
    cursor = 0
    for match in _CANDIDATE_RE.finditer(text):
        kind = match.lastgroup
        if kind is None or _is_protected(text, match, kind, spans):
            continue
        start, end = match.span()
        parts.append(text[cursor:start])
        parts.append(OTP_REDACTED_PLACEHOLDER)
        cursor = end

    if cursor == 0:
        return text
    parts.append(text[cursor:])
    return "".join(parts)


def redact_device_value(value: object, *, allow_otp: bool = False) -> object:
    """Recursively redact OTPs from a device payload's string values; allow_otp returns it unchanged.

    Dict keys and non-string leaves are left untouched; dicts, lists and tuples
    are rebuilt with redacted children.
    """
    if allow_otp:
        return value
    if isinstance(value, str):
        return redact_otp_text(value)
    if isinstance(value, dict):
        return {key: redact_device_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_device_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_device_value(item) for item in value)
    return value
