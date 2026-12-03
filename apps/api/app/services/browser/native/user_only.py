"""Which browser steps are only the user's to take: the one owner of that rule, deterministic and pure.

A human check (a CAPTCHA widget, its frame, an "I'm not a robot" box) is the
user's to pass; the browser's own security warning (a certificate error, a
Safe Browsing page) is never clicked through; a sign-in field is never typed
from a guess. Decided from the page's raw facts (driver.page.PageElement), as
irreversible.py decides final steps: browser_act refuses such a step and says
what to do instead, and Jev withholds it.
"""

from urllib.parse import urlsplit

from app.constants.browser_native import UserOnlyStep
from app.services.browser.native.driver.page import PageElement
from app.services.browser.native.irreversible import FIELD_TAGS, signs_in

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
PASSWORD_TYPE = "password"  # nosec B105 -- an <input> type, not a credential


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


def user_only_step(element: PageElement, *, typed_guess: bool = False) -> UserOnlyStep | None:
    """Return why reaching the element is the user's step alone; None when the executor may.

    typed_guess is whether the step types a value the executor guessed.
    """
    if is_security_warning(element):
        return UserOnlyStep.SECURITY_WARNING
    if _is_human_check(element):
        return UserOnlyStep.HUMAN_CHECK
    if typed_guess and _is_sign_in_field(element):
        return UserOnlyStep.GUESSED_SIGN_IN
    return None
