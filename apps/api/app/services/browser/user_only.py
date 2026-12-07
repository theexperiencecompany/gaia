"""Which browser steps are only the user's to take: the one owner of that rule, deterministic and pure.

A human check (a CAPTCHA widget, its frame, an "I'm not a robot" box) is the
user's to pass; the browser's own security warning (a certificate error, a
Safe Browsing page) is never clicked through; a password or one-time-code field
takes only what the user gave. Decided from the page's raw facts (elements.PageElement), as
irreversible.py decides final steps. The browser host's CDP gate applies it: a click on a
human check or a warning is refused, and only GAIA types into a password or code field,
from the user's own secret or words (typed_by_gaia_only).
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from app.constants.browser import UserOnlyStep
from app.services.browser.elements import PageElement
from app.services.browser.irreversible import FIELD_TAGS

#: The scheme of the browser's own error and warning pages (Chrome's interstitials).
BROWSER_ERROR_SCHEMES = frozenset({"chrome-error"})
#: Hosts that serve human-check widgets, matched on a frame's src or a frame document's URL.
HUMAN_CHECK_HOSTS = (
    "google.com/recaptcha",
    "recaptcha.net",
    "hcaptcha.com",
    "challenges.cloudflare.com",
    "arkoselabs.com",
    "funcaptcha.com",
    "geetest.com",
)
#: Container ids and classes the widgets mark themselves with (g-recaptcha, h-captcha, cf-turnstile, ...).
HUMAN_CHECK_MARKS = ("captcha", "turnstile", "cf-chl", "challenge-form", "geetest", "arkose")
#: What a human check's own label says.
HUMAN_CHECK_PHRASES = (
    "i'm not a robot",
    "i am not a robot",
    "im not a robot",
    "verify you are human",
    "verify that you are human",
    "i am human",
    "captcha",
)
#: The autocomplete hint a one-time-code field carries.
ONE_TIME_CODE_AUTOCOMPLETE = "one-time-code"
#: What a code field's label says (Code, OTP, Verification code, 2FA code, Security code).
_CODE_LABEL = re.compile(r"\b(?:code|otp|one[- ]time|verification|2fa|passcode)\b", re.IGNORECASE)
#: The inputmodes a code field types in.
CODE_INPUTMODES = frozenset({"numeric", "decimal"})
#: A field this short with a code label holds a code, not a sentence.
CODE_MAX_LENGTH = 10


def _from_widget_host(url: str) -> bool:
    lowered = url.lower()
    return any(host in lowered for host in HUMAN_CHECK_HOSTS)


def _is_human_check(element: PageElement) -> bool:
    texts = (element.label, *element.toggle_texts)
    return (
        _from_widget_host(element.frame_src)
        or _from_widget_host(element.document_url)
        or any(mark in token for token in element.ancestry for mark in HUMAN_CHECK_MARKS)
        or any(phrase in text.lower() for text in texts for phrase in HUMAN_CHECK_PHRASES)
    )


def is_security_warning(element: PageElement) -> bool:
    """Whether the element lives on the browser's own error or warning page, not the site's."""
    return urlsplit(element.document_url).scheme in BROWSER_ERROR_SCHEMES


def is_one_time_code_field(element: PageElement) -> bool:
    """Whether the field takes a one-time code: its autocomplete says so, or a code label on a short numeric field."""
    if element.autocomplete == ONE_TIME_CODE_AUTOCOMPLETE:
        return True
    short = element.inputmode in CODE_INPUTMODES or 0 < element.max_length <= CODE_MAX_LENGTH
    return element.tag in FIELD_TAGS and short and bool(_CODE_LABEL.search(element.label))


def typed_by_gaia_only(element: PageElement) -> UserOnlyStep | None:
    """Return why only GAIA may type into the field (a password or one-time-code field); None for any other."""
    if element.is_password:
        return UserOnlyStep.PASSWORD_FIELD
    if is_one_time_code_field(element):
        return UserOnlyStep.ONE_TIME_CODE
    return None


def user_only_step(element: PageElement) -> UserOnlyStep | None:
    """Return why clicking the element is the user's step alone; None when the executor may."""
    if is_security_warning(element):
        return UserOnlyStep.SECURITY_WARNING
    if _is_human_check(element):
        return UserOnlyStep.HUMAN_CHECK
    return None
