"""Which browser steps are only the user's to take: the one owner of that rule, deterministic and pure.

A human check (a CAPTCHA widget, its frame, an "I'm not a robot" box) is the
user's to pass; the browser's own security warning (a certificate error, a
Safe Browsing page) is never clicked through; a sign-in field is never typed
from a guess; a password the site refused is never sent again; a one-time code
is typed only when the user gave it. Decided from the page's raw facts (driver.page.PageElement), as
irreversible.py decides final steps: browser_act refuses such a step and says
what to do instead, and Jev withholds it.

A run's own stops are decided here too: a URL the user wrote is opened as they
wrote it; their site failing its open and its retry ends the run, which then
opens no site they never gave; and a run stops at its time cap.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import re
from urllib.parse import urlsplit

from app.config.settings import settings
from app.constants.browser_native import (
    SECURITY_WARNING_UNNAMED,
    SERVER_ERROR_STATUS,
    UserOnlyStep,
)
from app.services.browser.native.driver.page import PageElement, PageLoad, SignInPage
from app.services.browser.native.irreversible import FIELD_TAGS, signs_in
from app.utils.sites import PLACEHOLDER

#: The scheme of the browser's own error and warning pages (Chrome's interstitials).
BROWSER_ERROR_SCHEMES = frozenset({"chrome-error"})
#: A web address as a user writes one in a message, up to the space or bracket after it.
_WRITTEN_URL = re.compile(r"https?://[^\s<>\"'()\[\]]+", re.IGNORECASE)
#: What may follow a URL in a sentence without being part of it.
_SENTENCE_END = ".,;:!?"
#: A URL's scheme, which a model may change (http for https) when it repeats the URL.
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)
_WWW = "www."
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
PASSWORD_TYPE = "password"  # nosec B105 -- an <input> type, not a credential
#: The autocomplete hint a one-time-code field carries.
ONE_TIME_CODE_AUTOCOMPLETE = "one-time-code"
#: What a code field's label says (Code, OTP, Verification code, 2FA code, Security code).
_CODE_LABEL = re.compile(r"\b(?:code|otp|one[- ]time|verification|2fa|passcode)\b", re.IGNORECASE)
#: The inputmodes a code field types in.
CODE_INPUTMODES = frozenset({"numeric", "decimal"})
#: A field this short with a code label holds a code, not a sentence.
CODE_MAX_LENGTH = 10


@dataclass(frozen=True)
class Typed:
    """What a typing step puts in: a guess, words the user said, or a secret the site refused."""

    guessed: bool
    from_user: bool
    refused_secret: bool

    @classmethod
    def of(
        cls, text: str, *, guessed: bool, said_by_user: Sequence[str], refused: Sequence[str]
    ) -> Typed:
        """Read what typing text puts in: a guess, the user's own words or secret, or a refused secret."""
        names = set(PLACEHOLDER.findall(text))
        value = text.strip()
        return cls(
            guessed=guessed,
            from_user=bool(names) or any(value in said for said in said_by_user),
            refused_secret=bool(names.intersection(refused)),
        )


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


def _is_sign_in_field(element: PageElement) -> bool:
    if element.input_type == PASSWORD_TYPE:
        return True
    return element.tag in FIELD_TAGS and signs_in(element.form)


def sign_in_refused(page: SignInPage, *, moved: bool) -> bool | None:
    """Judge a sign-in just sent from the page now: True refused, False taken, None not answered yet.

    No password field left means it was taken. An error beside the field, the field
    marked invalid, the sign-in page coming back after the page moved, or the same
    form left with its password emptied, means refused.
    """
    if not page.password_field:
        return False
    if page.password_invalid or page.alert or moved or page.password_empty:
        return True
    return None


def is_one_time_code_field(element: PageElement) -> bool:
    """Whether the field takes a one-time code: its autocomplete says so, or a code label on a short numeric field."""
    if element.autocomplete == ONE_TIME_CODE_AUTOCOMPLETE:
        return True
    short = element.inputmode in CODE_INPUTMODES or 0 < element.max_length <= CODE_MAX_LENGTH
    return element.tag in FIELD_TAGS and short and bool(_CODE_LABEL.search(element.label))


def _typing_step(element: PageElement, typed: Typed) -> UserOnlyStep | None:
    if typed.refused_secret and element.input_type == PASSWORD_TYPE:
        return UserOnlyStep.REFUSED_SECRET
    if typed.guessed and _is_sign_in_field(element):
        return UserOnlyStep.GUESSED_SIGN_IN
    if not typed.from_user and is_one_time_code_field(element):
        return UserOnlyStep.ONE_TIME_CODE
    return None


def user_only_step(element: PageElement, typed: Typed | None = None) -> UserOnlyStep | None:
    """Return why reaching the element (typing typed into it, for a typing step) is the user's step alone; None when the executor may."""
    if is_security_warning(element):
        return UserOnlyStep.SECURITY_WARNING
    if _is_human_check(element):
        return UserOnlyStep.HUMAN_CHECK
    return _typing_step(element, typed) if typed is not None else None


def unreachable(load: PageLoad, failure: str | None) -> str | None:
    """Return why a page just opened was not reached (the browser's error code, the server's 5xx, the load's own error); None when it loaded."""
    if urlsplit(load.url).scheme in BROWSER_ERROR_SCHEMES:
        return load.error_code or failure or SECURITY_WARNING_UNNAMED
    if load.status >= SERVER_ERROR_STATUS:
        return f"HTTP {load.status}"
    return failure


def _bare(url: str) -> str:
    return _SCHEME.sub("", url.strip()).rstrip("/").lower()


def as_written(url: str, said_by_user: tuple[str, ...]) -> str:
    """Return the URL the user wrote that url repeats apart from its scheme, a trailing slash or letter case; else url."""
    wanted = _bare(url)
    written = (
        found.group(0).rstrip(_SENTENCE_END)
        for words in said_by_user
        for found in _WRITTEN_URL.finditer(words)
    )
    return next((theirs for theirs in written if _bare(theirs) == wanted), url)


def users_site(url: str, said_by_user: tuple[str, ...]) -> bool:
    """Whether the URL's site is one the user named in their own words."""
    host = urlsplit(url).hostname
    if not host:
        return False
    site = host.removeprefix(_WWW)
    return any(site in words.lower() for words in said_by_user)


def out_of_time(started_at: float, now: float) -> bool:
    """Whether a run that first drove the browser at started_at has used its time cap by now."""
    return now - started_at >= settings.BROWSER_RUN_CAP_SECONDS
