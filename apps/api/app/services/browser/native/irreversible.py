"""Which browser actions cannot be undone: the one owner of that rule, deterministic and pure.

A final step (a submit, a payment, a consent, a send, a delete) is the user's to
approve; everything else (typing, choosing, Next, signing in) never asks. Read
from the element's own label and its page context (driver.PageElement).
"""

from enum import StrEnum
import re

from app.services.browser.native.driver import PageElement

LINK_TAG = "a"
BUTTON_TAG = "button"
INPUT_TAG = "input"
SUBMIT_INPUT_TYPES = frozenset({"submit", "image"})
TOGGLE_INPUT_TYPES = frozenset({"checkbox", "radio"})
TOGGLE_ROLES = frozenset({"checkbox", "switch", "radio"})


class IrreversibleKind(StrEnum):
    """What a final step commits."""

    SUBMIT = "submit"
    SEND = "send"
    PAY = "pay"
    AGREE = "agree"
    DELETE = "delete"


# Prefix match keeps "continue to payment" and "search flights" safe.
SAFE_PREFIX_PHRASES = (
    "next",
    "continue",
    "previous",
    "search",
    "go",
    "filter",
    "apply filter",
    "apply filters",
    "sort",
    "show more",
    "load more",
    "sign in",
    "log in",
    "login",
    "save draft",
    "add field",
    "upload",
    "choose file",
    "back",
)
# Whole-label only: "cancel subscription" and "close account" are not safe.
SAFE_EXACT_PHRASES = frozenset({"cancel", "close", "ok", "edit"})

PAY_PHRASES = (
    "pay",
    "pay now",
    "place order",
    "buy",
    "buy now",
    "purchase",
    "complete purchase",
    "complete checkout",
    "confirm checkout",
    "subscribe",
    "donate",
)
SEND_PHRASES = ("send", "send message", "post", "publish", "reply", "share")
DELETE_PHRASES = (
    "delete",
    "remove",
    "cancel subscription",
    "unsubscribe",
    "close account",
    "deactivate",
)
AGREE_PHRASES = (
    "i agree",
    "agree",
    "accept terms",
    "accept and continue",
    "agree and continue",
)
SUBMIT_PHRASES = (
    "submit",
    "submit application",
    "apply",
    "apply now",
    "register",
    "sign up",
    "create account",
    "confirm",
    "finish",
    "complete",
    "book",
    "reserve",
    "request",
)

# Precedence: money and destruction outrank a generic submit.
KIND_VOCABULARY: tuple[tuple[IrreversibleKind, tuple[str, ...]], ...] = (
    (IrreversibleKind.PAY, PAY_PHRASES),
    (IrreversibleKind.DELETE, DELETE_PHRASES),
    (IrreversibleKind.AGREE, AGREE_PHRASES),
    (IrreversibleKind.SEND, SEND_PHRASES),
    (IrreversibleKind.SUBMIT, SUBMIT_PHRASES),
)
LINK_KINDS = frozenset({IrreversibleKind.PAY, IrreversibleKind.DELETE, IrreversibleKind.SEND})

_NON_WORD = re.compile(r"[^a-z0-9]+")
_CONSENT_VERB = re.compile(r"\b(?:agree|accept|consent)\b")
_CONSENT_SUBJECT = re.compile(r"\b(?:terms|conditions|privacy|policy)\b")
_SAFE_PREFIX = re.compile(r"^(?:" + "|".join(re.escape(p) for p in SAFE_PREFIX_PHRASES) + r")\b")
_KIND_PATTERNS = tuple(
    (kind, re.compile(r"\b(?:" + "|".join(re.escape(p) for p in phrases) + r")\b"))
    for kind, phrases in KIND_VOCABULARY
)


def _normalise(text: str) -> str:
    return _NON_WORD.sub(" ", text.lower()).strip()


def _is_safe(normalised: str) -> bool:
    return normalised in SAFE_EXACT_PHRASES or bool(_SAFE_PREFIX.match(normalised))


def _label_kind(label: str) -> IrreversibleKind | None:
    normalised = _normalise(label)
    if not normalised or _is_safe(normalised):
        return None
    for kind, pattern in _KIND_PATTERNS:
        if pattern.search(normalised):
            return kind
    return None


def _is_submit_control(element: PageElement) -> bool:
    if element.tag == INPUT_TAG:
        return element.input_type in SUBMIT_INPUT_TYPES
    return element.tag == BUTTON_TAG and element.input_type in ("", "submit")


def classify_label(label: str) -> IrreversibleKind | None:
    """Classify a submit control by its label alone, for Enter presses."""
    return _label_kind(label)


def _classify_click(element: PageElement) -> IrreversibleKind | None:
    kind = _label_kind(element.label)
    if element.tag == LINK_TAG:
        return kind if kind in LINK_KINDS else None
    if kind is not None:
        return kind
    if not _is_submit_control(element) or _is_safe(_normalise(element.label)):
        return None
    return IrreversibleKind.SUBMIT if element.substantial_form else None


def _is_toggle(element: PageElement) -> bool:
    if element.tag == INPUT_TAG:
        return element.input_type in TOGGLE_INPUT_TYPES
    return element.role in TOGGLE_ROLES


def _classify_toggle(element: PageElement) -> IrreversibleKind | None:
    """Return AGREE when ticking the checkbox or switch accepts terms or a policy on its own.

    A consent box in a form that needs submitting commits nothing until that
    submit, which asks: the user approves the whole form once, not twice.
    """
    if element.substantial_form:
        return None
    for text in element.toggle_texts:
        normalised = _normalise(text)
        if _CONSENT_VERB.search(normalised) and _CONSENT_SUBJECT.search(normalised):
            return IrreversibleKind.AGREE
    return None


def classify_click(element: PageElement) -> IrreversibleKind | None:
    """Return what clicking the element commits for good, or None when it can be undone."""
    return _classify_toggle(element) if _is_toggle(element) else _classify_click(element)
