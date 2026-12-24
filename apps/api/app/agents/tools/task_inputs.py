"""Reading what the model says about when a task starts, is due or is looked at again."""

from datetime import UTC, datetime, time, timedelta
import re
from typing import Annotated, Final

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from app.agents.tools.trigger_fields import render_catalog
from app.constants.task_work import (
    FUTURE_TIME_FORMAT_HINT,
    MAX_NEXT_CHECK_AHEAD,
    NEXT_CHECK_DURATION,
    NEXT_CHECK_DURATION_UNITS,
)
from app.constants.tasks import TriggerKind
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
from app.utils.schedule import RecurringSchedule
from app.utils.timezone import Timezone

_DAY_ONLY: Final = re.compile(r"\d{4}-\d{2}-\d{2}")
_HOUR_SECONDS: Final = 3600


class IgnoreRepeats(BaseModel):
    """Hold off events about the same thing as one that already started the task."""

    model_config = ConfigDict(extra="forbid")

    same: list[str] = Field(
        min_length=1,
        description="The event's fields that name what it is about, e.g. ['integration_id']",
    )
    for_hours: int = Field(ge=1, le=24 * 366)


class StartInput(BaseModel):
    """One thing that starts a task. Set kind, and only the fields that kind reads."""

    model_config = ConfigDict(extra="forbid")

    kind: TriggerKind = Field(
        description="at: once at a time (at). schedule: again and again (cron), for work to do "
        "each time; never to look whether something changed, which is watch. event: something "
        "happens in a connected app (event). watch: something on a public page, "
        "feed or price changes (watch, url), or anywhere on the web (watch alone). It is read for you "
        "as often as it should be: no app to connect, even when that site has one, and no schedule "
        "beside it. Inside a connected app, a watch reads one of its tools (watch, tool, arguments). "
        "task: another task finishes (after_task_id). webhook: another service calls the task's "
        "own link, which the result gives you."
    )
    at: str | None = Field(
        default=None, description="When, as ISO with the user's offset or a duration ('3h', '2d')"
    )
    cron: RecurringSchedule | None = Field(
        default=None,
        description="5-field cron in the user's own wall-clock time, at most once an hour: "
        "'0 9,20 * * *' is 9 AM and 8 PM every day, '0 17 * * L5' the last Friday of a month, "
        "'0 9 * * 2#1' the first Tuesday, '0 9 L * *' the last day. Never shift it for a timezone.",
    )
    timezone: str | None = Field(
        default=None,
        description="Only when the user names a place whose clock it should keep; otherwise it "
        "follows them as they travel",
    )
    event: str | None = Field(
        default=None, description="The event's slug from find_events, e.g. 'gmail_new_message'"
    )
    scope: dict[str, str | bool | int | float | list[str]] | None = Field(
        default=None,
        description="Which repo, channel, sheet or calendar the event is about, as event_fields "
        "lists it; events of github, slack, sheets, notion, linear and asana need one",
    )
    conditions: list[SubscriptionCondition] = Field(
        default_factory=list, description="Tests on the event's own fields, from event_fields"
    )
    match: ConditionMatch = Field(
        default=ConditionMatch.ALL, description="all: every condition holds; any: one does"
    )
    only_if: GateCondition | None = Field(
        default=None,
        description="One plain sentence saying which events count, when fields alone can't: 'The "
        "reply confirms the invoice is paid or asks about it.' Keep it broad: an event the task "
        "would act on must pass",
    )
    account: str | None = Field(
        default=None, description="Only this connected account, by its name; else every one"
    )
    then: SubscriptionAction = Field(
        default=SubscriptionAction.EXECUTE,
        description="execute: do the task. notify: only tell the user. complete: mark it done",
    )
    ignore_repeats: IgnoreRepeats | None = None
    watch: str | None = Field(
        default=None,
        description="What to keep an eye on, in the user's words: 'the price of this lamp drops "
        "below 40 euros', 'a new flat is listed'",
    )
    url: str | None = Field(default=None, description="The page the watch is about, when known")
    tool: str | None = Field(
        default=None,
        description="For a watch on a connected app with no event for it: the app's tool that only "
        "reads and whose answer shows it, by its exact name, e.g. a query on a Notion database",
    )
    arguments: dict[str, JsonValue] | None = Field(
        default=None, description="With tool: what to call it with, the same each time"
    )
    after_task_id: str | None = None
    max_times: int | None = Field(
        default=None, ge=1, description="Stop after starting this many times; 1 for 'the next time'"
    )
    until: str | None = Field(
        default=None, description="Stop at this time, only when they gave one: ISO, or a duration"
    )


Starts = Annotated[
    list[StartInput] | None,
    "What starts it: every Monday, when a reply comes in, when a price drops. Several may be set; "
    "any one starts it. For a task GAIA does right now or only when asked, leave it out.",
]


def read_time(value: str, field: str, timezone: str) -> datetime:
    """Read a future moment: ISO, in the user's own time when it names no offset, or a duration."""
    now = datetime.now(UTC)
    if duration := NEXT_CHECK_DURATION.fullmatch(value.strip()):
        moment = now + NEXT_CHECK_DURATION_UNITS[duration[2]] * int(duration[1])
    else:
        try:
            moment = datetime.fromisoformat(value.strip())
        except ValueError as unreadable:
            raise rule_broken(
                f"{field} '{value}' is not a time. {FUTURE_TIME_FORMAT_HINT}"
            ) from unreadable
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=Timezone.parse_strict(timezone).tzinfo)
    if moment <= now:
        raise rule_broken(f"{field} has already passed; give a time in the future")
    return moment


def read_check(value: str, timezone: str) -> datetime:
    """Read when GAIA looks at a task again, no further out than it may leave one alone."""
    return min(read_time(value, "check_again", timezone), datetime.now(UTC) + MAX_NEXT_CHECK_AHEAD)


def read_due(value: str, timezone: str) -> DueInput:
    """Read a due day, with its time when it has one, or how long from now; a past one is overdue, not wrong."""
    said = value.strip()
    try:
        if NEXT_CHECK_DURATION.fullmatch(said):
            # A due time is a whole minute: rounded up, so it is never sooner than they asked.
            until = read_time(said, "due", timezone) + timedelta(seconds=59)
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
            return ScheduleTriggerInput(
                cron=_need(said, "cron", said.cron),
                timezone=said.timezone,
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


def _need(said: StartInput, field: str, value: str | None) -> str:
    if not value:
        raise rule_broken(f"A start of kind '{said.kind.value}' needs {field}")
    return value


async def _event(user_id: str, said: StartInput, until: datetime | None) -> EventTriggerInput:
    name = _need(said, "event", said.event)
    if problems := validate_scope(name, said.scope):
        raise rule_broken(f"{' '.join(problems)}\n\n{render_catalog(name)}")
    account_id = await watched_account_id(user_id, name, said.account) if said.account else None
    if said.account and account_id is None:
        raise rule_broken(f"No connected account for {name} is named {said.account!r}")
    repeats = said.ignore_repeats
    return EventTriggerInput(
        trigger_name=name,
        config=dict(said.scope or {}),
        account_id=account_id,
        conditions=said.conditions,
        match=said.match,
        only_if=said.only_if,
        action=said.then,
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
