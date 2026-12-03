"""The steps the executor may take on a page, a closed set, each naming the Browser-Use action it runs as.

A step's fields are that action's parameters (Select's option is its text);
action and guessed are the executor's own and never reach Browser-Use.
"""

from __future__ import annotations

from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, Field, field_validator

from app.utils.url_safety import assert_safe_url_shape

_GUESSED = Field(
    default=False,
    description="True when nothing the user said, saved or remembered gives this and you inferred it.",
)
#: The executor's own fields, which Browser-Use's actions do not take.
_OWN_FIELDS = frozenset({"action", "guessed"})


class _Step(BaseModel):
    #: The Browser-Use registry action this step runs as.
    browser_use: ClassVar[str]

    def browser_use_params(self) -> dict[str, object]:
        """Return the Browser-Use action's parameters."""
        return self.model_dump(exclude=set(_OWN_FIELDS), by_alias=True)


class _OnElement(_Step):
    index: int


class Click(_OnElement):
    browser_use: ClassVar[str] = "click"
    action: Literal["click"]


class Type(_OnElement):
    browser_use: ClassVar[str] = "input"
    action: Literal["type"]
    text: str
    guessed: bool = _GUESSED

    def browser_use_params(self) -> dict[str, object]:
        """Return input's parameters: it replaces what the field held."""
        return {**super().browser_use_params(), "clear": True}


class Select(_OnElement):
    browser_use: ClassVar[str] = "select_dropdown"
    action: Literal["select"]
    option: str = Field(
        serialization_alias="text", description="The visible text of the option to pick."
    )
    guessed: bool = _GUESSED


class ListOptions(_OnElement):
    browser_use: ClassVar[str] = "dropdown_options"
    action: Literal["list_options"]


class Press(_Step):
    browser_use: ClassVar[str] = "send_keys"
    action: Literal["press"]
    keys: str = Field(description='Keys to press, e.g. "Enter", "Tab", "Escape", "Control+a".')


class Scroll(_Step):
    browser_use: ClassVar[str] = "scroll"
    action: Literal["scroll"]
    down: bool = True
    pages: float = 1.0
    index: int | None = Field(default=None, description="Scroll inside this element instead.")


class GoBack(_Step):
    browser_use: ClassVar[str] = "go_back"
    action: Literal["go_back"]


class Navigate(_Step):
    browser_use: ClassVar[str] = "navigate"
    action: Literal["navigate"]
    url: str
    new_tab: bool = False

    @field_validator("url")
    @classmethod
    def _public_http(cls, url: str) -> str:
        """Refuse a non-http(s) or private address: the one gate for every page the executor opens."""
        assert_safe_url_shape(url)
        return url


class SwitchTab(_Step):
    browser_use: ClassVar[str] = "switch"
    action: Literal["switch_tab"]
    tab_id: str


class CloseTab(_Step):
    browser_use: ClassVar[str] = "close"
    action: Literal["close_tab"]
    tab_id: str


class Wait(_Step):
    browser_use: ClassVar[str] = "wait"
    action: Literal["wait"]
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
