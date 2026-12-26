"""Reading what the model says about when a task starts, is due or is looked at again."""

from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
import re
from typing import Annotated, Final

from pydantic import BaseModel, ConfigDict, Field, JsonValue, WithJsonSchema
from pydantic.config import JsonDict

from app.agents.tools.trigger_fields import render_catalog
from app.constants.task_work import (
    FUTURE_TIME_FORMAT_HINT,
    MAX_NEXT_CHECK_AHEAD,
)
from app.constants.tasks import EVERY_WEEKS_MAX, TriggerKind
from app.models.field_types import LEFT_OUT_IF_BLANK
from app.models.task_record_models import from_now, moment_of
from app.models.trigger_gate_models import GateCondition
from app.models.trigger_subscription_models import (
    ConditionMatch,
    RepeatCooldown,
    SubscriptionAction,
    SubscriptionCondition,
)
from app.schemas.tasks import (
    AtTriggerInput,
    DueInput,
    EventTriggerInput,
    FollowTriggerInput,
    ScheduleTriggerInput,
    TriggerInput,
    WatchReadRequest,
    WebhookTriggerInput,
)
from app.services.tasks.account_refs import watched_account_id
from app.services.tasks.errors import rule_broken
from app.services.tasks.watching.planning import read_app_sentence, read_sentence
from app.services.triggers.subscription_validation import validate_scope
from app.utils.schedule import RecurringSchedule, names_only_weekdays
from app.utils.timezone import Timezone

_DAY_ONLY: Final = re.compile(r"\d{4}-\d{2}-\d{2}")
_HOUR_SECONDS: Final = 3600


def words_of(kind: type[StrEnum]) -> WithJsonSchema:
    """Show the model an enum as its words alone, without null or the docstring its class has for us."""
    return WithJsonSchema({"type": "string", "enum": [each.value for each in kind]})


#: Arguments that may be left out. That is how a call says nothing, so the model sees no null.
MaybeText = Annotated[str | None, LEFT_OUT_IF_BLANK, WithJsonSchema({"type": "string"})]
#: The same, where '' takes away what is there.
ClearableText = Annotated[str | None, WithJsonSchema({"type": "string"})]
MaybeTexts = Annotated[
    list[str] | None, WithJsonSchema({"type": "array", "items": {"type": "string"}})
]


class IgnoreRepeats(BaseModel):
    """Hold off events about the same thing as one that already started the task."""

    model_config = ConfigDict(extra="forbid")

    #: The event's fields that name what it is about.
    same: list[str] = Field(min_length=1)
    for_hours: int = Field(ge=1, le=24 * 366)


class EventInput(BaseModel):
    """An app event that starts a task. How to write one is event_fields' answer (HOW_TO_WRITE_AN_EVENT)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    scope: dict[str, str | bool | int | float | list[str]] | None = None
    conditions: list[SubscriptionCondition] = Field(default_factory=list)
    match: ConditionMatch = ConditionMatch.ALL
    only_if: GateCondition | None = None
    account: str | None = None
    ignore_repeats: IgnoreRepeats | None = None
    then: SubscriptionAction = SubscriptionAction.EXECUTE


def _without_noise(schema: JsonDict) -> None:
    """Drop what says nothing to the model, and is paid for each time: a title made of the name, an empty default."""
    schema.pop("title", None)
    schema.pop("additionalProperties", None)
    fields = schema.pop("properties", None)
    if isinstance(fields, dict):
        schema["properties"] = {
            name: {
                key: value
                for key, value in field.items()
                if key != "title" and (key, value) != ("default", None)
            }
            for name, field in fields.items()
            if isinstance(field, dict)
        }


class StartInput(BaseModel):
    """Set kind, and only the fields that kind reads."""

    model_config = ConfigDict(extra="forbid", json_schema_extra=_without_noise)

    kind: Annotated[TriggerKind, words_of(TriggerKind)] = Field(
        description="at: once. schedule: repeats, for work to do each time. event: something happens "
        "in a connected app. watch: something changes anywhere on the web, or in an app no event "
        "covers; GAIA checks it often enough and tells the user itself, so never a schedule for "
        "that. task: another task finishes. webhook: another service calls its link"
    )
    at: MaybeText = Field(default=None, description="ISO with the user's offset, or '3h', '2d'")
    cron: Annotated[RecurringSchedule | None, WithJsonSchema({"type": "string"})] = Field(
        default=None,
        description="5 fields on the user's clock, at most hourly: "
        "'0 9,20 * * *' is 9 AM and 8 PM, '0 17 * * L5' the last Friday of a month, '0 9 * * 2#1' "
        "the first Tuesday, '0 9 L * *' the last day",
    )
    every_weeks: Annotated[
        Annotated[int, Field(ge=1, le=EVERY_WEEKS_MAX)] | None,
        WithJsonSchema({"type": "integer", "minimum": 1}),
    ] = Field(
        default=None,
        description="With a weekday in cron: 2 is every other week, so 'every 14 days' is 2 with "
        "'0 9 * * 1'",
    )
    first_on: MaybeText = Field(
        default=None,
        description="With every_weeks, its first day when they said which week: '2027-01-11'; "
        "else the next such weekday",
    )
    timezone: MaybeText = Field(
        default=None, description="Only when they name a place whose clock it keeps"
    )
    event: Annotated[EventInput | None, WithJsonSchema({"type": "object"})] = Field(
        default=None, description="Its name and what narrows it, written as event_fields shows"
    )
    watch: MaybeText = Field(
        default=None, description="What to look for, in their words: 'this lamp drops below 40'"
    )
    url: MaybeText = Field(default=None, description="The page it is on, when known")
    tool: MaybeText = Field(
        default=None, description="For a watch in an app: its read-only tool that shows it"
    )
    arguments: Annotated[dict[str, JsonValue] | None, WithJsonSchema({"type": "object"})] = Field(
        default=None, description="What to call that tool with, the same each time"
    )
    after_task_id: MaybeText = None
    max_times: Annotated[
        Annotated[int, Field(ge=1)] | None, WithJsonSchema({"type": "integer", "minimum": 1})
    ] = Field(default=None, description="1 for 'the next time'")
    until: MaybeText = Field(default=None, description="Only when they gave an end: ISO or '2w'")


Starts = Annotated[
    list[StartInput] | None,
    "For gaia: what starts it; any one does. Leave out for work you do now",
]


def read_time(value: str, field: str, timezone: str) -> datetime:
    """Read a future moment: ISO, in the user's own time when it names no offset, or a duration."""
    zone = Timezone.parse_strict(timezone).tzinfo
    now = datetime.now(UTC)
    try:
        moment = moment_of(value, now, zone)
    except ValueError as unreadable:
        raise rule_broken(
            f"{field} '{value}' is not a time. {FUTURE_TIME_FORMAT_HINT}"
        ) from unreadable
    if moment <= now:
        raise rule_broken(f"{field} has already passed; give a time in the future")
    return moment


def read_check(value: str, timezone: str) -> datetime:
    """Read when GAIA looks at a task again, no further out than it may leave one alone."""
    return min(read_time(value, "check_again", timezone), datetime.now(UTC) + MAX_NEXT_CHECK_AHEAD)


def read_due(value: str, timezone: str) -> DueInput:
    """Read a due day, with its time when it has one, or how long from now; a past one is overdue, not wrong."""
    said = value.strip()
    # pragma: no mutate start — astimezone below reads a naive local now as the same moment
    now = datetime.now(UTC)
    # pragma: no mutate end
    try:
        if until := from_now(said, now):
            # A due time is a whole minute: rounded up, so it is never sooner than they asked.
            until += timedelta(seconds=59)
            moment = until.astimezone(Timezone.parse_strict(timezone).tzinfo)
        elif _DAY_ONLY.fullmatch(said):
            return DueInput(on=datetime.fromisoformat(said).date())
        else:
            moment = datetime.fromisoformat(said)
    except ValueError as unreadable:
        raise rule_broken(
            f"due '{value}' is not a day or a time. Write '2026-10-02', '2026-10-02T17:00' or '30m'"
        ) from unreadable
    at: time = moment.time().replace(second=0, microsecond=0)
    return DueInput(on=moment.date(), time=at)


async def read_start(user_id: str, said: StartInput, timezone: str) -> TriggerInput:
    """Turn one start into the trigger it stands for, or refuse it saying what is missing."""
    until = read_time(said.until, "until", timezone) if said.until else None
    match said.kind:
        case TriggerKind.AT:
            return AtTriggerInput(
                run_at=read_time(_need(said, "at", said.at), "at", timezone),
            )
        case TriggerKind.SCHEDULE:
            cron, every_weeks = _need(said, "cron", said.cron), said.every_weeks or 1
            if every_weeks > 1 and not names_only_weekdays(cron):
                raise rule_broken(
                    f"every_weeks goes with a cron of weekdays alone, like '0 9 * * 1', not '{cron}'"
                )
            return ScheduleTriggerInput(
                cron=cron,
                timezone=said.timezone,
                every_weeks=every_weeks,
                weeks_from=_day(said.first_on) if said.first_on and every_weeks > 1 else None,
                max_fires=said.max_times,
                expires_at=until,
            )
        case TriggerKind.TASK:
            return FollowTriggerInput(
                after_task_id=_need(said, "after_task_id", said.after_task_id),
                max_fires=said.max_times,
                expires_at=until,
            )
        case TriggerKind.WEBHOOK:
            return WebhookTriggerInput(max_fires=said.max_times, expires_at=until)
        case TriggerKind.EVENT:
            return await _event(user_id, said, until)
        case TriggerKind.WATCH:
            return await _watch(user_id, said, until, timezone)


def _day(said: str) -> date:
    try:
        return datetime.fromisoformat(said).date()
    except ValueError as unreadable:
        raise rule_broken(f"first_on '{said}' is not a day. Write '2027-01-11'") from unreadable


def _need(said: StartInput, field: str, value: str | None) -> str:
    if not value:
        raise rule_broken(f"A start of kind '{said.kind.value}' needs {field}")
    return value


async def _event(user_id: str, said: StartInput, until: datetime | None) -> EventTriggerInput:
    event = said.event
    if event is None:
        raise rule_broken("A start of kind 'event' needs event")
    if problems := validate_scope(event.name, event.scope):
        raise rule_broken(f"{' '.join(problems)}\n\n{render_catalog(event.name)}")
    account_id = (
        await watched_account_id(user_id, event.name, event.account) if event.account else None
    )
    if event.account and account_id is None:
        raise rule_broken(f"No connected account for {event.name} is named {event.account!r}")
    repeats = event.ignore_repeats
    return EventTriggerInput(
        trigger_name=event.name,
        config=dict(event.scope or {}),
        account_id=account_id,
        conditions=event.conditions,
        match=event.match,
        only_if=event.only_if,
        action=event.then,
        repeat_cooldown=RepeatCooldown(
            key_fields=repeats.same, seconds=repeats.for_hours * _HOUR_SECONDS
        )
        if repeats is not None
        else None,
        max_fires=said.max_times,
        expires_at=until,
    )


async def _watch(
    user_id: str, said: StartInput, until: datetime | None, timezone: str
) -> TriggerInput:
    sentence = _need(said, "watch", said.watch)
    if said.tool is not None:
        read = await read_app_sentence(
            user_id, sentence, said.tool, dict(said.arguments or {}), timezone
        )
    else:
        asked = WatchReadRequest(sentence=sentence, url=said.url)
        read = await read_sentence(user_id, asked, timezone)
    if read.question is not None:
        raise rule_broken(f"Ask the user this first, then try again: {read.question}")
    if read.watch is None:
        raise rule_broken(f"GAIA can't keep an eye on that: {read.trouble}")
    return read.watch.model_copy(update={"max_fires": said.max_times, "expires_at": until})
