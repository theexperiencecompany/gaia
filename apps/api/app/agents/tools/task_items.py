"""One task of a call that makes, changes or finishes several, and the words for each field."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, WithJsonSchema

from app.agents.tools.task_inputs import (
    ClearableText,
    MaybeText,
    MaybeTexts,
    StartInput,
    without_noise,
    words_of,
)
from app.constants.notifications import NotificationChannel
from app.constants.task_work import WaitingOn
from app.constants.tasks import Priority, TaskDelivery, TaskFlag
from app.models.task_record_models import TaskRecord

#: Who a task is for, as the tools say it.
Who = Literal["user", "gaia"]
MaybeWho = Annotated[Who | None, WithJsonSchema({"type": "string", "enum": ["user", "gaia"]})]
Flags = Annotated[
    list[TaskFlag] | None,
    WithJsonSchema({"type": "array", "items": {"enum": [each.value for each in TaskFlag]}}),
]
CheckAgain = Annotated[
    MaybeText,
    Field(
        description="When GAIA looks again if nothing wakes it sooner: '4h', '3d' or ISO, 2 weeks "
        "at most. A time the user gave is a start instead"
    ),
]
WaitsOn = Annotated[
    WaitingOn | None,
    words_of(WaitingOn),
    Field(
        description="With check_again. event: a reply or change starts it. unplanned: no plan yet"
    ),
]
WaitingFor = Annotated[
    MaybeText,
    Field(description="With check_again, as they read it: 'Rahul to reply about the contract'"),
]
Tells = Annotated[TaskDelivery | None, words_of(TaskDelivery)]
TellOn = Annotated[
    NotificationChannel | None,
    words_of(NotificationChannel),
    Field(description="Only when they named it; mobile: their phone"),
]


class _Item(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra=without_noise)


class NewTask(_Item):
    """A task to make."""

    title: str = Field(
        description="Short and plain: 'Call the dentist'. Never its date, time or priority"
    )
    who: Who = Field(description="user: they do it themselves. gaia: GAIA does it, now or later")
    details: MaybeText = Field(
        default=None,
        description="For gaia: what to do each time, enough to work from alone, with the fields, "
        "format and time window they asked for. For user: only what they said beyond title and date",
    )
    due: MaybeText = Field(
        default=None,
        description="'2026-10-02', or with a time '2026-10-02T17:00', on the user's clock; or "
        "'2h' from now",
    )
    remind: bool = Field(
        default=False,
        description="For user: ring when due, or each time it repeats. For every 'remind me'",
    )
    starts: list[StartInput] | None = Field(
        default=None,
        description="For gaia: what starts it; any one does. Leave out for work you do now",
    )
    check_again: CheckAgain = None
    waits_on: WaitsOn = None
    waiting_for: WaitingFor = None
    only_when_asked: bool = Field(default=False, description="For gaia: only the user starts it")
    tells: Tells = Field(
        default=None,
        description="How they hear of results; brief: their next daily one. Only from what they said",
    )
    tell_on: TellOn = None
    apps: MaybeTexts = Field(
        default=None,
        description="Ids of apps it needs, ['gmail']. It waits for one not connected: offer to "
        "connect it",
    )
    priority: Annotated[Priority, words_of(Priority)] = Field(
        default=Priority.NONE, description="Only when they said"
    )
    checklist: MaybeTexts = Field(default=None, description="Steps they gave")
    part_of: MaybeText = Field(
        default=None,
        description="Id of the task it is a piece of, which hears its results and ends it",
    )
    builds_on: MaybeTexts = Field(
        default=None, description="Ids of earlier tasks whose lessons it reads"
    )
    done_when: MaybeTexts = Field(
        default=None,
        description="For gaia: what is true once it is done: 'the feature is live for users'",
    )
    evidence: MaybeText = Field(
        default=None, description="Where that shows: an app, a thread, a page, the user's word"
    )
    notes: MaybeText = Field(
        default=None,
        description="A note they asked to keep on it, on their own too; or what to remember already "
        "(ids, state)",
    )
    email_thread: MaybeText = Field(
        default=None,
        description="Gmail thread id when it is about one: it starts on every message there. A "
        "second returns the first",
    )
    email_account: MaybeText = Field(
        default=None, description="The thread's Gmail account, if they have several"
    )
    flags: Flags = Field(default=None, description="What the thread asks for or waits on")
    worth_until: MaybeText = Field(
        default=None, description="When it stops mattering, done or not: ISO or '2w'"
    )
    reads_only: bool = Field(
        default=False, description="For gaia: may change nothing in their apps"
    )


class TaskChange(_Item):
    """One change, and every task it is made to."""

    task_ids: list[str] = Field(min_length=1)
    title: MaybeText = None
    details: ClearableText = Field(default=None, description="Replaces it; '' clears it")
    who: MaybeWho = Field(default=None, description="Hand it over")
    due: ClearableText = Field(default=None, description="As in create_tasks; '' clears it")
    remind: bool | None = None
    check_again: CheckAgain = None
    waits_on: WaitsOn = None
    waiting_for: WaitingFor = None
    paused: bool | None = Field(default=None, description="Off until set back to false")
    reopen: bool = False
    tells: Tells = Field(default=None, description="Only when they ask to hear of it another way")
    tell_on: TellOn = None
    apps: MaybeTexts = Field(default=None, description="Replaces them all")
    priority: Annotated[Priority | None, words_of(Priority)] = None
    add_steps: MaybeTexts = Field(default=None, description="Checklist lines")
    tick_steps: MaybeTexts = Field(default=None, description="Ids of checklist lines")
    remove_steps: MaybeTexts = Field(default=None, description="Ids of checklist lines")
    part_of: MaybeText = Field(default=None, description="Id of its new parent")
    builds_on: MaybeTexts = Field(default=None, description="Ids of earlier tasks to add")
    flags: Flags = Field(default=None, description="Replaces them all")
    worth_until: ClearableText = Field(
        default=None, description="When it stops mattering; '' clears it"
    )
    reads_only: bool | None = None
    record: TaskRecord | None = Field(
        default=None, description="For a task of GAIA's; its own run gives one in finish_task"
    )
    add_rule: MaybeText = Field(
        default=None,
        description="A new Standing rule: how the user wants it to behave from now on, in their words",
    )
    drop_rule: MaybeText = Field(
        default=None,
        description="Words of the one Standing rule the user took back, or that add_rule replaces",
    )


class Completion(_Item):
    """A task to finish."""

    task_id: str
    outcome: str = Field(description="What was achieved, for its log")
    learned: MaybeText = Field(
        default=None, description="Only what would make such work go better next time"
    )
    stop_repeating: bool = Field(
        default=False, description="Only when what a GAIA task repeats for is over for good"
    )
