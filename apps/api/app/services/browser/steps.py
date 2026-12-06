"""The steps the executor may take on a page, a closed set: each is one StepKind and says its own caption.

A step's fields are its inputs; action and guessed are the executor's own. The
driver maps a step onto the browser engine's action (driver/vocabulary.py). A
step's caption is what the user reads on its card: it names the fields and
controls a step touched, never what was typed into them.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import Annotated, ClassVar, Literal, assert_never

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.browser import BrowserAction
from app.utils.url_safety import assert_safe_url_shape

_GUESSED = Field(
    default=False,
    description="True when nothing the user said, saved or remembered gives this and you inferred it.",
)
#: The executor's own fields, which are no input of the step.
_OWN_FIELDS = frozenset({"action", "guessed"})
#: The most fields or options a caption names before it counts the rest.
_MAX_NAMED = 3
_NEXT_PAGE_LABELS = frozenset({"next", "next page"})


class StepKind(StrEnum):
    """What a step does: its action field, and the name its card action carries."""

    CLICK = "click"
    TYPE = "type"
    SELECT = "select"
    LIST_OPTIONS = "list_options"
    PRESS = "press"
    SCROLL = "scroll"
    GO_BACK = "go_back"
    NAVIGATE = "navigate"
    SWITCH_TAB = "switch_tab"
    CLOSE_TAB = "close_tab"
    WAIT = "wait"


class Tense(Enum):
    """A step is captioned as it runs (PRESENT) or once it ran (PAST)."""

    PRESENT = "present"
    PAST = "past"


@dataclass(frozen=True)
class _Verb:
    """One phrase in both tenses: "Opening" / "Opened"."""

    present: str
    past: str

    def __call__(self, tense: Tense, rest: str = "") -> str:
        match tense:
            case Tense.PRESENT:
                verb = self.present
            case Tense.PAST:
                verb = self.past
            case _:
                assert_never(tense)
        return f"{verb} {rest}" if rest else verb


_MOVING_ON = _Verb(present="Moving to the next page", past="Moved to the next page")


def _one_line(text: str) -> str:
    """Collapse whitespace so multi-line element text reads as one line. Never clips."""
    return " ".join(text.split())


def _names(names: list[str], *, quoted: bool = False) -> str:
    """Join names once each, at most _MAX_NAMED of them: "Name, Email and Role", "A, B, C and 4 more"."""
    unique = list(dict.fromkeys(_one_line(name) for name in names))
    shown = [f'"{name}"' if quoted else name for name in unique[:_MAX_NAMED]]
    hidden = len(unique) - len(shown)
    if hidden:
        return f"{', '.join(shown)} and {hidden} more"
    return shown[0] if len(shown) == 1 else f"{', '.join(shown[:-1])} and {shown[-1]}"


def _counted(count: int, one: str, many: str) -> str:
    return one if count == 1 else f"{count} {many}"


def _inputs(group: list[BrowserAction], key: str) -> list[str]:
    """Return the non-blank values the group's actions carry under key."""
    values = (action.inputs.get(key) for action in group)
    return [value.strip() for value in values if isinstance(value, str) and value.strip()]


class _Step(BaseModel):
    # Validated once from the model's tool call and never changed after.
    model_config = ConfigDict(frozen=True, revalidate_instances="always")

    #: What the step says it does, whatever its parameters.
    verb: ClassVar[_Verb]
    #: Whether the step is meant to change what the page holds. A wait gives a slow page
    #: time and a scroll moves the view: repeating either on an unchanged page is no circle.
    changes_the_page: ClassVar[bool] = True

    def inputs(self) -> dict[str, object]:
        """Return the step's inputs: every field but the executor's own."""
        return self.model_dump(exclude=set(_OWN_FIELDS))

    @classmethod
    def phrases(cls, group: list[BrowserAction], tense: Tense) -> list[str]:
        """Say what a run of these steps did, as one or more caption phrases."""
        del group
        return [cls.verb(tense)]


class _OnElement(_Step):
    index: int


class Click(_OnElement):
    verb: ClassVar[_Verb] = _Verb(present="Clicking", past="Clicked")
    action: Literal[StepKind.CLICK]

    @classmethod
    def phrases(cls, group: list[BrowserAction], tense: Tense) -> list[str]:
        """Name what was clicked; a click on Next reads as moving on."""
        targets = [action.target for action in group if action.target]
        onward = [t for t in targets if _one_line(t).lower() in _NEXT_PAGE_LABELS]
        named = [t for t in targets if t not in onward]
        phrases = [_MOVING_ON(tense)] if onward else []
        if named:
            phrases.append(cls.verb(tense, _names(named, quoted=True)))
        elif not onward:
            phrases.append(cls.verb(tense))
        return phrases


class Type(_OnElement):
    verb: ClassVar[_Verb] = _Verb(present="Filling", past="Filled")
    action: Literal[StepKind.TYPE]
    text: str
    guessed: bool = _GUESSED

    @classmethod
    def phrases(cls, group: list[BrowserAction], tense: Tense) -> list[str]:
        """Name the fields filled, never what went into them: a caption must not show a typed phone number."""
        named = [action.target for action in group if action.target]
        return [
            cls.verb(tense, _names(named) if named else _counted(len(group), "a field", "fields"))
        ]


class Select(_OnElement):
    verb: ClassVar[_Verb] = _Verb(present="Choosing", past="Chose")
    action: Literal[StepKind.SELECT]
    option: str = Field(description="The visible text of the option to pick.")
    guessed: bool = _GUESSED

    @classmethod
    def phrases(cls, group: list[BrowserAction], tense: Tense) -> list[str]:
        """Name the options chosen: an option is a choice on the page, not something typed."""
        options = _inputs(group, "option")
        if options:
            return [cls.verb(tense, _names(options, quoted=True))]
        return [cls.verb(tense, _counted(len(group), "an option", "options"))]


class ListOptions(_OnElement):
    verb: ClassVar[_Verb] = _Verb(present="Checking the page", past="Checked the page")
    action: Literal[StepKind.LIST_OPTIONS]


class Press(_Step):
    verb: ClassVar[_Verb] = _Verb(present="Pressing", past="Pressed")
    action: Literal[StepKind.PRESS]
    keys: str = Field(description='Keys to press, e.g. "Enter", "Tab", "Escape", "Control+a".')

    @classmethod
    def phrases(cls, group: list[BrowserAction], tense: Tense) -> list[str]:
        """Name the keys pressed."""
        keys = _inputs(group, "keys")
        return [cls.verb(tense, _names(keys) if keys else _counted(len(group), "a key", "keys"))]


class Scroll(_Step):
    verb: ClassVar[_Verb] = _Verb(present="Scrolling", past="Scrolled")
    changes_the_page: ClassVar[bool] = False
    action: Literal[StepKind.SCROLL]
    down: bool = True
    pages: float = 1.0
    index: int | None = Field(default=None, description="Scroll inside this element instead.")


class GoBack(_Step):
    verb: ClassVar[_Verb] = _Verb(present="Going back", past="Went back")
    action: Literal[StepKind.GO_BACK]


class Navigate(_Step):
    #: Never the host: the user gave the URL, and the card already shows the page.
    verb: ClassVar[_Verb] = _Verb(present="Opening the page", past="Opened the page")
    action: Literal[StepKind.NAVIGATE]
    url: str
    new_tab: bool = False

    @field_validator("url")
    @classmethod
    def _public_http(cls, url: str) -> str:
        """Refuse a non-http(s) or private address: the one gate for every page the executor opens."""
        assert_safe_url_shape(url)
        return url


class SwitchTab(_Step):
    verb: ClassVar[_Verb] = _Verb(present="Switching tabs", past="Switched tabs")
    action: Literal[StepKind.SWITCH_TAB]
    tab_id: str


class CloseTab(_Step):
    verb: ClassVar[_Verb] = _Verb(present="Closing a tab", past="Closed a tab")
    action: Literal[StepKind.CLOSE_TAB]
    tab_id: str


class Wait(_Step):
    verb: ClassVar[_Verb] = _Verb(present="Waiting for the page", past="Waited for the page")
    changes_the_page: ClassVar[bool] = False
    action: Literal[StepKind.WAIT]
    seconds: int = Field(default=2, ge=1, le=10)


BrowserStep = Annotated[
    Click
    | Type
    | Select
    | ListOptions
    | Press
    | Scroll
    | GoBack
    | Navigate
    | SwitchTab
    | CloseTab
    | Wait,
    Field(discriminator="action"),
]
#: Each step class by its kind: how a card's action finds its caption.
STEP_BY_KIND: dict[StepKind, type[_Step]] = {
    StepKind.CLICK: Click,
    StepKind.TYPE: Type,
    StepKind.SELECT: Select,
    StepKind.LIST_OPTIONS: ListOptions,
    StepKind.PRESS: Press,
    StepKind.SCROLL: Scroll,
    StepKind.GO_BACK: GoBack,
    StepKind.NAVIGATE: Navigate,
    StepKind.SWITCH_TAB: SwitchTab,
    StepKind.CLOSE_TAB: CloseTab,
    StepKind.WAIT: Wait,
}


def caption(actions: list[BrowserAction], tense: Tense) -> str:
    """Return one card's caption: each kind of step once, in the order it first ran, joined as one sentence."""
    by_kind: dict[str, list[BrowserAction]] = {}
    for action in actions:
        by_kind.setdefault(action.name, []).append(action)
    phrases = [
        phrase
        for name, group in by_kind.items()
        for phrase in STEP_BY_KIND[StepKind(name)].phrases(group, tense)
    ]
    unique = list(dict.fromkeys(phrases))
    if not unique:
        return ""
    return ", ".join([unique[0], *(phrase[0].lower() + phrase[1:] for phrase in unique[1:])])


def step_index(step: BrowserStep) -> int | None:
    """Return the element number the step acts on, if it acts on one."""
    return step.index if isinstance(step, _OnElement) else None


def guessed_value(step: BrowserStep) -> str | None:
    """Return the value the executor marked as its own guess, if it marked one."""
    if isinstance(step, Type) and step.guessed:
        return step.text
    if isinstance(step, Select) and step.guessed:
        return step.option
    return None
