"""Which presses are plainly final and which plainly harmless: the one owner of that rule, deterministic and pure.

A final step (a submit, a payment, a consent, a send, a delete) is the user's to
approve; everything else (typing, choosing, Next, signing in) never asks. Decided
from the page's raw facts (elements.PageElement) and how a step reaches the
element (Gesture): the browser host's CDP gate (browser_host/proxy_gate.py) reads final_kind and
plainly_harmless for every click and key press, and has GAIA judge a press neither one settles.
The words here are English, so they only ever stop a press, never clear one. A form is approved once: its terms box waits for its
submit, which accepts the terms (accepted_terms names them for the question).
"""

from enum import StrEnum
import re

from app.browser_host.elements import PASSWORD_INPUT_TYPE, PageElement, PageForm
from app.constants.browser import ALWAYS_ASKED_KINDS, IrreversibleKind

LINK_TAG = "a"
BUTTON_TAG = "button"
INPUT_TAG = "input"
TEXTAREA_TAG = "textarea"
FIELD_TAGS = frozenset({INPUT_TAG, TEXTAREA_TAG, "select"})
#: A frame whose document the page cannot read (a card field): what is typed in it is opaque.
FRAME_TAGS = frozenset({"iframe", "frame"})
SUBMIT_INPUT_TYPES = frozenset({"submit", "image"})
CONTROL_INPUT_TYPES = SUBMIT_INPUT_TYPES | {"button", "reset"}
SEARCH_INPUT_TYPE = "search"
TOGGLE_INPUT_TYPES = frozenset({"checkbox", "radio"})
TOGGLE_ROLES = frozenset({"checkbox", "switch", "radio"})
#: Roles whose press only shows or picks something: a tab, a choice in a list.
PICK_ROLES = frozenset({"tab", "option"})
#: The page itself: a press on it reaches no control.
PAGE_TAGS = frozenset({"html", "body"})
#: The form controls that hold nothing a person fills in.
NON_FIELD_TYPES = CONTROL_INPUT_TYPES | {"hidden"}
#: Fields that make a form more than a quick lookup: a message, contact details, a file.
WEIGHTY_FIELD_TYPES = frozenset({TEXTAREA_TAG, "email", "tel", "file"})
#: The autocomplete tokens of a payment card's fields (cc-number, cc-exp, ...).
CARD_AUTOCOMPLETE_PREFIX = "cc-"
#: More fields than this make a form substantial (a search box or a code field has fewer).
LIGHT_FORM_MAX_FIELDS = 3


class Gesture(StrEnum):
    """How a step reaches an element: a click on it, or Enter pressed while it has focus."""

    CLICK = "click"
    ENTER = "enter"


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
    "sign on",
    "sign out",
    "log out",
    "logout",
    "save draft",
    "add field",
    "upload",
    "choose file",
    "back",
)
# Safe on a sign-in form only (a password or one-time-code field): "Verify" there checks a code.
SIGN_IN_PREFIX_PHRASES = ("verify",)
#: The autocomplete hints that, besides a password field, make a form a sign-in.
SIGN_IN_AUTOCOMPLETE = frozenset({"one-time-code", "current-password"})
# Whole-label only: "cancel subscription" and "close account" are not safe.
SAFE_EXACT_PHRASES = frozenset({"cancel", "close", "ok", "edit"})
# Whole-label only: the words that name a thing after "new", where the click opens its form.
NEW_THINGS = ("request", "post", "reply", "booking", "transfer")

# Each kind's words as regex word forms over the normalised label (lower case, single spaces).
_OWNER = r"(?:(?:my|your|the|this) )?"
DELETE_WORDS = (
    r"delet(?:e|es|ing)",
    r"remov(?:e|es|ing)",
    rf"cancel {_OWNER}(?:subscription|order|booking|reservation|membership|plan|account)",
    r"unsubscrib(?:e|ing)",
    rf"close {_OWNER}account",
    r"deactivat(?:e|ing)",
    r"terminat(?:e|ing)",
)
PAY_WORDS = (
    r"pay(?:s|ing)?",
    r"buy(?:s|ing)?",
    r"purchas(?:e|es|ing)",
    rf"(?:place|complete|submit|confirm) {_OWNER}order",
    r"order now",
    r"^check ?out$",
    r"(?:complete|confirm) checkout",
    r"subscrib(?:e|es|ing)",
    rf"start {_OWNER}(?:subscription|membership|plan)",
    r"donat(?:e|es|ing)",
    r"transfer(?:s|ring)?",
    r"withdraw(?:s|ing)?",
    r"add (?:funds|money|cash)",
    r"top ?up",
)
SEND_WORDS = (r"send(?:s|ing)?", r"post", r"publish(?:es|ing)?", r"repl(?:y|ies|ying)", r"share")
AGREE_WORDS = (
    r"i agree",
    r"agree",
    r"accept (?:the )?(?:terms|conditions|policy|privacy)",
    r"accept and continue",
)
SUBMIT_WORDS = (
    r"submit(?:s|ting)?",
    r"apply(?: now)?",
    r"register",
    r"sign up",
    r"create (?:(?:an|my|your) )?account",
    r"confirm(?:s|ing)?",
    r"finish",
    r"complete",
    r"book(?:s|ing)?",
    r"reserv(?:e|ing)",
    r"request",
    r"enrol(?:l)?",
    r"rsvp",
)

_NON_WORD = re.compile(r"[^a-z0-9]+")
_CONSENT_VERB = re.compile(r"\b(?:agree|accept|consent)\b")
_CONSENT_SUBJECT = re.compile(r"\b(?:terms|conditions|privacy|policy)\b")
_SAFE_PREFIX = re.compile(r"^(?:" + "|".join(re.escape(p) for p in SAFE_PREFIX_PHRASES) + r")\b")
_SIGN_IN_PREFIX = re.compile(
    r"^(?:" + "|".join(re.escape(p) for p in SIGN_IN_PREFIX_PHRASES) + r")\b"
)
#: A field labelled so is read by other people: Enter there always asks.
_WRITES_TO_PEOPLE = re.compile(
    r"\b(?:comment|message|chat|review|feedback|question|answer|ask)s?\b"
)
_NEW_THING = re.compile(r"^new (?:(\w+) )?(?:" + "|".join(NEW_THINGS) + r")$")


_VOCABULARY = {
    IrreversibleKind.DELETE: DELETE_WORDS,
    IrreversibleKind.PAY: PAY_WORDS,
    IrreversibleKind.SEND: SEND_WORDS,
    IrreversibleKind.AGREE: AGREE_WORDS,
    IrreversibleKind.SUBMIT: SUBMIT_WORDS,
}
_PATTERNS = {
    kind: re.compile(r"\b(?:" + "|".join(words) + r")\b") for kind, words in _VOCABULARY.items()
}
# Money, destruction and sending outrank a safe prefix ("Continue and pay"); in that order.
_STRONG = (IrreversibleKind.DELETE, IrreversibleKind.PAY, IrreversibleKind.SEND)
# A safe prefix outranks these ("Apply filters", "Continue").
_WEAK = (IrreversibleKind.AGREE, IrreversibleKind.SUBMIT)


def _normalise(text: str) -> str:
    return _NON_WORD.sub(" ", text.lower()).strip()


def signs_in(form: PageForm | None) -> bool:
    """Whether a form is a sign-in: it holds a password or a one-time-code field."""
    return form is not None and any(
        field.type == PASSWORD_INPUT_TYPE or field.autocomplete in SIGN_IN_AUTOCOMPLETE
        for field in form.fields
    )


def _is_safe(label: str, form: PageForm | None = None) -> bool:
    normalised = _normalise(label)
    return (
        normalised in SAFE_EXACT_PHRASES
        or bool(_SAFE_PREFIX.match(normalised))
        or (signs_in(form) and bool(_SIGN_IN_PREFIX.match(normalised)))
    )


def label_kind(label: str, form: PageForm | None = None) -> IrreversibleKind | None:
    """Return the final step a control's (or a page question's) words name, if any."""
    normalised = _normalise(label)
    # A consent outranks a safe prefix: "Continue and agree to the terms" accepts them.
    weighed = _is_consent(label) or not _is_safe(label, form)
    kinds = _STRONG + _WEAK if weighed else _STRONG
    return next((kind for kind in kinds if _PATTERNS[kind].search(normalised)), None)


def _substantial(form: PageForm | None) -> bool:
    """Whether a form is more than a quick lookup: a weighty or card field, a card frame, or many fields."""
    if form is None:
        return False
    fields = [field for field in form.fields if field.type not in NON_FIELD_TYPES]
    return (
        form.frames > 0
        or len(fields) > LIGHT_FORM_MAX_FIELDS
        or any(
            field.type in WEIGHTY_FIELD_TYPES
            or field.autocomplete.startswith(CARD_AUTOCOMPLETE_PREFIX)
            for field in fields
        )
    )


def _is_field(element: PageElement) -> bool:
    """Whether the element holds what is typed: a form field, an editable region or an opaque frame."""
    if element.tag == INPUT_TAG:
        return element.input_type not in CONTROL_INPUT_TYPES
    return element.tag in FIELD_TAGS | FRAME_TAGS or element.editable


def _is_submit_control(element: PageElement) -> bool:
    if element.tag == INPUT_TAG:
        return element.input_type in SUBMIT_INPUT_TYPES
    return element.tag == BUTTON_TAG and element.input_type in ("", "submit")


def _is_toggle(element: PageElement) -> bool:
    if element.tag == INPUT_TAG:
        return element.input_type in TOGGLE_INPUT_TYPES
    return element.role in TOGGLE_ROLES


def _is_consent(text: str) -> bool:
    normalised = _normalise(text)
    return bool(_CONSENT_VERB.search(normalised) and _CONSENT_SUBJECT.search(normalised))


def _consent_texts(texts: tuple[str, ...]) -> tuple[str, ...]:
    """Return the texts that accept terms or a policy, each once, in page order."""
    spoken = (" ".join(text.split()) for text in texts)
    return tuple(dict.fromkeys(text for text in spoken if _is_consent(text)))


def _has_submit(form: PageForm | None) -> bool:
    return form is not None and form.default_button is not None


def accepted_terms(element: PageElement) -> tuple[str, ...]:
    """Return the terms clicking the element accepts: its form's terms boxes for a submit control, its own for a standalone terms box."""
    if _is_toggle(element):
        return () if _has_submit(element.form) else _consent_texts(element.toggle_texts)
    if _is_submit_control(element) and element.form is not None:
        return _consent_texts(element.form.toggle_texts)
    return ()


def _classify_click(element: PageElement) -> IrreversibleKind | None:
    """Return what a click commits; one that accepts terms is AGREE unless its label or form says more."""
    agrees = IrreversibleKind.AGREE if accepted_terms(element) else None
    if _is_toggle(element):
        # Drawn as a button, a box's label can pay or delete the moment it is ticked.
        named = label_kind(element.clicked_label)
        return named if named in ALWAYS_ASKED_KINDS else agrees
    if _is_field(element):
        return agrees
    return _control_kind(element) or agrees


def _opens_a_form(element: PageElement) -> bool:
    """Whether a button names a new thing ("New feature request") and sends nothing itself."""
    named = _NEW_THING.match(_normalise(element.label))
    if named is None or element.method or (element.form and _is_submit_control(element)):
        return False
    kind_of_thing = named[1]
    return kind_of_thing is None or not any(
        pattern.search(kind_of_thing) for pattern in _PATTERNS.values()
    )


def _control_kind(element: PageElement) -> IrreversibleKind | None:
    if _opens_a_form(element):
        return None
    kind = label_kind(element.label, element.form)
    if kind is not None or _is_safe(element.label, element.form):
        return kind
    if element.tag == LINK_TAG:
        return IrreversibleKind.SUBMIT if element.method else None
    return (
        IrreversibleKind.SUBMIT
        if _is_submit_control(element) and _substantial(element.form)
        else None
    )


def _classify_enter(element: PageElement) -> IrreversibleKind | None:
    """Return what Enter commits: a focused control presses itself, a form field its form's default button.

    A textarea, a field outside any form or a form with no submit button leaves
    Enter to the page's own script (a chat box sends on it): it commits unless the
    field's label says it only searches or moves on, or it is a one-line field, a
    search box as often as a chat, which GAIA's judge reads on its page.
    """
    if not _is_field(element):
        return _classify_click(element)
    form = element.form
    if element.tag != TEXTAREA_TAG and form is not None and form.default_button is not None:
        return _classify_click(form.default_button)
    if _is_safe(element.label, form):
        return None
    # Not safe even on its form, so the form can make it no safer: the label alone weighs it.
    unnamed = None if _could_be_a_lookup(element) else IrreversibleKind.SUBMIT
    return label_kind(element.label) or unnamed


def _could_be_a_lookup(element: PageElement) -> bool:
    """Whether a field may be a page's search box: one line, no weighty type or form, no word for writing to people."""
    return (
        element.tag == INPUT_TAG
        and element.input_type not in WEIGHTY_FIELD_TYPES
        and not _substantial(element.form)
        and not _WRITES_TO_PEOPLE.search(_normalise(element.label))
    )


def _gesture_kind(element: PageElement, gesture: Gesture) -> IrreversibleKind | None:
    match gesture:
        case Gesture.CLICK:
            return _classify_click(element)
        case Gesture.ENTER:
            return _classify_enter(element)


def final_kind(element: PageElement, *gestures: Gesture) -> IrreversibleKind | None:
    """Return what reaching the element by any of the gestures commits for good, or None when none can be undone."""
    return next(
        (kind for gesture in gestures if (kind := _gesture_kind(element, gesture)) is not None),
        None,
    )


def plainly_harmless(element: PageElement, *gestures: Gesture) -> bool:
    """Whether what the element is, in any language, says these gestures commit nothing; ask final_kind first."""
    return all(
        _enter_is_harmless(element) if gesture is Gesture.ENTER else _click_is_harmless(element)
        for gesture in gestures
    )


def _click_is_harmless(element: PageElement) -> bool:
    return (
        _is_field(element)
        or _is_toggle(element)
        or element.tag in PAGE_TAGS
        or element.role in PICK_ROLES
        or element.opens
        or (element.tag == LINK_TAG and bool(element.href) and not element.method)
        or (_is_submit_control(element) and _only_searches(element.form))
    )


def _only_searches(form: PageForm | None) -> bool:
    """Whether all a form takes is a search."""
    if form is None or form.frames:
        return False
    fields = {field.type for field in form.fields} - NON_FIELD_TYPES
    return fields == {SEARCH_INPUT_TYPE}


def _enter_is_harmless(element: PageElement) -> bool:
    if _is_field(element):
        return element.input_type == SEARCH_INPUT_TYPE
    return _click_is_harmless(element)
