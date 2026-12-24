"""What a model answers when asked to write a task's playbook, and the picks code makes of it.

The provider holds the answer to this shape, so every field is there and nothing is an open map:
what varies in a call comes as a list, each entry naming its argument.
"""

import re

from pydantic import BaseModel, ConfigDict, Field

from app.models.playbook_models import AskSlot, PickStep
from app.services.workflow.playbook.record import PlaybookPick, TimeValue, VariedValue

#: A placeholder in the braces of a template language, which models add out of habit.
_IN_BRACES = re.compile(r"\{+\s*(\$[^{}]+?)\s*\}+")


class _Held(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Ask(_Held):
    """Words a model writes at replay, from what already ran."""

    ask: str = Field(description="What to write, or the yes-or-no question")

    def slot(self) -> AskSlot:
        return AskSlot.model_validate({"$ask": self.ask})


class At(_Held):
    """A time that changes per run."""

    time: str = Field(description="$now or $today, with an offset and a clock if need be")
    format: str | None = Field(
        description="strftime layout; null to keep the layout of the recorded value"
    )

    def value(self) -> TimeValue:
        return TimeValue(placeholder=self.time, format=self.format)


class Varied(_Held):
    """One argument that changes per run."""

    arg: str = Field(description="Its path in args, like query or values.0.2")
    value: str | At | Ask

    def varied(self) -> VariedValue:
        if isinstance(self.value, Ask):
            return self.value.slot()
        return self.value.value() if isinstance(self.value, At) else _bare(self.value)


class LearnedCall(_Held):
    """A recorded call to make again."""

    call: str = Field(description="Its id, copied exactly as shown")
    id: str = Field(description="A short name later steps read it by; empty when none does")
    vary: list[Varied]
    when: str | Ask | None
    for_each: str | Ask | None
    max_items: int | None

    def to_step(self) -> PlaybookPick:
        return PlaybookPick(
            call=self.call,
            id=self.id,
            vary={each.arg: each.varied() for each in self.vary},
            when=_filled(self.when),
            for_each=_filled(self.for_each),
            max_items=self.max_items if self.for_each is not None else None,
        )


class LearnedChoice(_Held):
    """A choice a model makes at replay, which later steps read."""

    id: str
    pick: str = Field(description="The question it answers")
    options: list[str] | str | None

    def to_step(self) -> PickStep:
        return PickStep(id=self.id, pick=Ask(ask=self.pick).slot(), options=self.options)


class LearnedPlaybook(_Held):
    """What a model makes of a task's runs."""

    is_worth_it: bool
    why: str
    description: str
    steps: list[LearnedCall | LearnedChoice]


def _filled(value: str | Ask | None) -> str | AskSlot | None:
    if isinstance(value, Ask):
        return value.slot()
    return _bare(value) if value else None


def _bare(text: str) -> str:
    return _IN_BRACES.sub(r"\1", text)
