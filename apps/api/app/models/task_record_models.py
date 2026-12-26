"""What is kept on a task for whoever works on it next: a run's own account of itself, or a chat's."""

from datetime import UTC, datetime, tzinfo
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, WithJsonSchema

from app.constants.task_work import (
    FUTURE_TIME_FORMAT_HINT,
    MAX_NEXT_CHECK_AHEAD,
    NEXT_CHECK_DURATION,
    NEXT_CHECK_DURATION_UNITS,
    WaitingOn,
)
from app.constants.tasks import RUN_LINE_MAX_CHARS, ResultKind
from app.models.field_types import LEFT_OUT_IF_BLANK, NonBlankStr


def from_now(said: str, now: datetime) -> datetime | None:
    """Return the moment a duration like '30m' names, or None for anything else; ValueError past any date."""
    duration = NEXT_CHECK_DURATION.fullmatch(said.strip())
    if duration is None:
        return None
    try:
        return now + NEXT_CHECK_DURATION_UNITS[duration[2]] * int(duration[1])
    except OverflowError as endless:
        raise ValueError(f"'{said}' is further off than any date") from endless


def moment_of(said: str, now: datetime, zone: tzinfo) -> datetime:
    """Read a moment: ISO, in zone when it names no offset, or how long from now; ValueError when it is neither."""
    if (ahead := from_now(said, now)) is not None:
        return ahead
    moment = datetime.fromisoformat(said.strip())
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=zone)


def _is_a_moment(said: str) -> str:
    try:
        # pragma: no mutate start — only whether it reads as a time counts, from whatever now
        moment_of(said, datetime.now(UTC), UTC)
        # pragma: no mutate end
    except ValueError as unreadable:
        raise ValueError(f"'{said}' is not a time. {FUTURE_TIME_FORMAT_HINT}") from unreadable
    return said


#: A part that may be left out. That is how a record says nothing, so the model sees no null.
_MaybeSaid = Annotated[NonBlankStr | None, LEFT_OUT_IF_BLANK, WithJsonSchema({"type": "string"})]
#: The same for one line the user reads.
_MaybeALine = Annotated[
    Annotated[NonBlankStr, StringConstraints(max_length=RUN_LINE_MAX_CHARS)] | None,
    LEFT_OUT_IF_BLANK,
    WithJsonSchema({"type": "string", "maxLength": RUN_LINE_MAX_CHARS}),
]


class TaskRecord(BaseModel):
    """What to remember on a task."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    log: NonBlankStr = Field(description="One line for its log: what you did or heard just now")
    now_true: _MaybeSaid = Field(
        default=None, description="Where it stands now, whole: replaces Current State, no history"
    )
    details: dict[str, str] = Field(
        default_factory=dict,
        description="New ids, links and facts to act on later, by name: {'thread id': '...'}. The "
        "same name replaces, '' drops",
    )
    learned: _MaybeSaid = Field(
        default=None, description="Only when something would make this go better next time"
    )


class RunRecord(TaskRecord):
    """How a run of a task leaves it."""

    now_true: NonBlankStr = Field(
        description="Where the task stands now, whole: replaces Current State, no history"
    )
    done: _MaybeSaid = Field(
        default=None,
        description="Finishes the task: the proof that Done when is met, or why it is not worth doing",
    )
    leaves: Annotated[
        ResultKind,
        WithJsonSchema({"type": "string", "enum": [each.value for each in ResultKind]}),
    ] = Field(
        default=ResultKind.NOTHING,
        description="With done. reading: they asked for something to read or open, and it is there: "
        "an answer, a comparison, a document, slides. deed: you did something for them: sent, "
        "booked, paid, saved, changed. nothing: it was no longer needed, or there was nothing to find",
    )
    ready: _MaybeALine = Field(
        default=None,
        description="With leaves reading: what you found or made, said to them in one plain sentence "
        "of at most 90 characters: 'Riverside is the cheapest of your five venues.'",
    )
    failed: _MaybeALine = Field(
        default=None,
        description="Only when this run could not do its work and a later try might: an app did not "
        "answer, a page would not open. Why, said to them in one plain sentence of at most 90 "
        "characters: 'Google Sheets didn't answer.' GAIA then tries again or tells them, so your "
        "result is not sent. Never for finding nothing, or for news that has not come yet",
    )
    check_again: Annotated[
        Annotated[str, AfterValidator(_is_a_moment)] | None,
        LEFT_OUT_IF_BLANK,
        WithJsonSchema({"type": "string"}),
    ] = Field(
        default=None,
        description="When to look again if nothing wakes it sooner: '4h', '3d' or ISO, "
        f"{MAX_NEXT_CHECK_AHEAD.days} days at most",
    )
    waits_on: Annotated[
        WaitingOn,
        WithJsonSchema({"type": "string", "enum": [each.value for each in WaitingOn]}),
    ] = Field(default=WaitingOn.TIME, description="With check_again. event: a reply or change")
    waiting_for: _MaybeSaid = Field(
        default=None, description="With check_again: for what, as the user reads it on the task"
    )
