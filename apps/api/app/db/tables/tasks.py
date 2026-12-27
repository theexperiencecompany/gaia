"""Tasks: one table for a person's to-dos, their reminders and everything GAIA does for them.

What starts a task is never a column on it. Every clock time, repeat, app event, webhook, watch
and follow-on is a row of task_triggers, so a task may have none, one or several at once.
"""

from datetime import date, datetime, time

from pydantic import JsonValue
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ColumnElement,
    Computed,
    Date,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    func,
    literal_column,
    text,
)
from sqlalchemy.orm import Mapped

from app.constants.mail_groups import ReplyKind
from app.constants.notifications import NotificationChannel
from app.constants.task_work import InboxDeskAsk, TaskCompleter, WaitingOn
from app.constants.tasks import (
    EVERY_WEEKS_MAX,
    BlindReason,
    Priority,
    RunCause,
    TaskAssignee,
    TaskDelivery,
    TaskDocumentKind,
    TaskFlag,
    TaskOrigin,
    TriggerKind,
    TriggerSetter,
    TriggerStatus,
    WatchTemplate,
    WebhookSigning,
)
from app.db.postgresql import Base
from app.db.tables.column_kinds import (
    IdIssuer,
    Reader,
    external_id,
    own_handle,
    recorded_fact,
)
from app.db.tables.columns import (
    INTEGRATIONS_ID,
    AwareDateTime,
    OnDelete,
    WallClock,
    array_of,
    created_at_column,
    each_one_of,
    jsonb,
    literal_members,
    mapped_column,
    members,
    not_blank,
    one_of,
    only_of_kind,
    owned_reference,
    owner_key,
    system_owned_user_id_column,
    updated_at_column,
    user_id_column,
)
from app.db.typed_sql import typed_sql
from app.models.external_ref_models import ExternalRefSource
from app.models.field_types import HEX_COLOR_SHAPE
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import TaskRunDocument
from app.models.trigger_configs import TODO_TRIGGER_NAMES, TRIGGER_CONFIG_CLASSES
from app.models.trigger_subscription_models import (
    ConditionMatch,
    SubscriptionAction,
    SubscriptionResolution,
)
from app.models.workflow_execution_models import (
    SKIP_END_REASONS,
    RunEndReason,
    RunMode,
    RunPathReason,
)

TASKS_ID = "tasks.id"
TASK_TRIGGERS_ID = "task_triggers.id"
#: The day's last minute, when a date without a time is due.
_END_OF_DAY = "TIME '23:59'"
#: When a task is due as one instant, derived so it can never disagree with the date the user set.
DUE_AT = f"timezone(due_timezone, due_on + coalesce(due_time, {_END_OF_DAY}))"
_COLOR = f"'{HEX_COLOR_SHAPE}'"
_SKIP_END_REASONS = ", ".join(f"'{reason.value}'" for reason in sorted(SKIP_END_REASONS))
_GAIA = f"assignee = '{TaskAssignee.GAIA.value}'"

#: The columns each kind of trigger must fill; every other kind leaves them empty.
_KIND_COLUMNS: dict[TriggerKind, str] = {
    TriggerKind.AT: "run_at",
    TriggerKind.SCHEDULE: "cron",
    TriggerKind.EVENT: "trigger_name",
}


#: A run that still has its step-by-step record.
HAS_TRACE: ColumnElement[bool] = literal_column("trace <> '[]'::jsonb", Boolean())


class TaskRow(Base):
    """One thing to do: the user's own to-do or reminder, or work GAIA does for them."""

    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    assignee: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str | None] = mapped_column(
        Text, comment="The user's note on their own task, or what GAIA is to do on its"
    )
    priority: Mapped[str] = mapped_column(Text, nullable=False, server_default="none")
    parent_id: Mapped[str | None] = mapped_column(Text)
    level: Mapped[int] = mapped_column(
        Integer,
        Computed("CASE WHEN parent_id IS NULL THEN 0 ELSE 1 END", persisted=True),
        nullable=False,
        comment="0 for a task, 1 for a subtask; a subtask's parent must be 0, so nesting stops there",
    )
    parent_level: Mapped[int | None] = mapped_column(
        Integer, Computed("CASE WHEN parent_id IS NULL THEN NULL ELSE 0 END", persisted=True)
    )
    is_reminder: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")

    due_on: Mapped[date | None] = mapped_column(Date)
    due_time: Mapped[time | None] = mapped_column(
        WallClock(), comment="The user's wall clock; NULL is a date without a time"
    )
    due_timezone: Mapped[str | None] = mapped_column(Text)
    due_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(), Computed(DUE_AT, persisted=True)
    )
    reminded_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    reminder_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_done_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(), comment="When the user last ticked a repeating to-do"
    )
    done_until: Mapped[datetime | None] = mapped_column(
        AwareDateTime(), comment="A ticked repeating to-do is done until this, its next time"
    )

    completed_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    completed_by: Mapped[str | None] = mapped_column(Text)
    paused_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    pause_reason: Mapped[str | None] = mapped_column(
        Text, comment="Why GAIA paused it; NULL on a paused task means the user switched it off"
    )
    waiting_on: Mapped[str | None] = mapped_column(Text)
    waiting_for: Mapped[str | None] = mapped_column(
        Text, comment="What GAIA waits for, in a few words the panel shows"
    )
    expires_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    tidy_asked_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(),
        comment="When GAIA last asked whether a task nobody touches is still wanted",
    )
    kept_until: Mapped[datetime | None] = mapped_column(
        AwareDateTime(), comment="The user said to keep it, so it is not asked about before this"
    )

    delivery: Mapped[str] = mapped_column(Text, nullable=False, server_default="now")
    delivery_channel: Mapped[str | None] = mapped_column(
        Text, comment="NULL follows the user's default chat, whatever it becomes"
    )
    reads_only_from_apps: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )

    icon: Mapped[str | None] = mapped_column(Text)
    icon_color: Mapped[str | None] = mapped_column(Text)
    flags: Mapped[list[str]] = mapped_column(array_of(Text), nullable=False, server_default="{}")
    suggestion: Mapped[str | None] = mapped_column(
        Text, comment="The one thing GAIA offers to take off the user's to-do"
    )
    seen_run_id: Mapped[str | None] = mapped_column(Text)

    origin: Mapped[str | None] = mapped_column(Text)
    system_key: Mapped[str | None] = mapped_column(Text)
    template_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("task_templates.id", ondelete="SET NULL")
    )
    source_conversation_id: Mapped[str | None] = mapped_column(Text)
    worded_through_seq: Mapped[int | None] = mapped_column(
        Integer,
        server_default="0",
        comment="The last log entry of source_conversation_id when GAIA wrote the title; NULL while"
        " it is the user's or our code's. The default trusts nothing",
    )
    title_they_wrote: Mapped[str | None] = mapped_column(
        Text,
        comment="The title the user or our code last gave it, kept once GAIA renames it; NULL while"
        " the title is still theirs, and when GAIA named it from the start",
    )
    last_answer: Mapped[dict[str, JsonValue] | None] = mapped_column(
        jsonb(),
        comment="What the user last answered to what it asked, and in which chat; NULL once they"
        " take that back",
    )
    external_ref_source: Mapped[str | None] = mapped_column(Text)
    external_ref_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.INTEGRATION))
    external_ref_account: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()
    activity_at: Mapped[datetime] = mapped_column(
        AwareDateTime(),
        nullable=False,
        server_default=typed_sql(func.now()),
        comment="When the user or GAIA last acted on it",
    )
    is_live: Mapped[bool] = mapped_column(
        Boolean,
        Computed("completed_at IS NULL AND paused_at IS NULL", persisted=True),
        nullable=False,
        comment="Neither done nor off; only a live task may have anything scheduled",
    )

    __table_args__ = (
        owner_key(),
        UniqueConstraint("id", "user_id", "level"),
        UniqueConstraint("id", "user_id", "is_live"),
        # A subtask names a parent of its own user at level 0: neither a stranger nor a subtask.
        ForeignKeyConstraint(
            ["parent_id", "user_id", "parent_level"],
            [TASKS_ID, "tasks.user_id", "tasks.level"],
            ondelete=OnDelete.CASCADE.value,
        ),
        owned_reference(
            "source_conversation_id",
            "conversations",
            OnDelete.SET_NULL,
            parent_key="conversation_id",
        ),
        # The run seen is one of this task's own.
        ForeignKeyConstraint(
            ["seen_run_id", "id", "user_id"],
            ["task_runs.id", "task_runs.task_id", "task_runs.user_id"],
            ondelete="SET NULL (seen_run_id)",
            use_alter=True,
        ),
        one_of("assignee", members(TaskAssignee)),
        one_of("priority", members(Priority)),
        one_of("completed_by", members(TaskCompleter)),
        one_of("pause_reason", members(DeactivationReason)),
        one_of("waiting_on", members(WaitingOn)),
        one_of("delivery", members(TaskDelivery)),
        one_of("delivery_channel", members(NotificationChannel)),
        one_of("origin", members(TaskOrigin)),
        one_of("external_ref_source", members(ExternalRefSource)),
        each_one_of("flags", members(TaskFlag)),
        not_blank("title"),
        not_blank("body"),
        not_blank("suggestion"),
        not_blank("title_they_wrote"),
        not_blank("waiting_for"),
        CheckConstraint("char_length(title) <= 200", name="title_length"),
        CheckConstraint(f"icon_color ~ {_COLOR}", name="icon_color_hex"),
        CheckConstraint(
            "(due_on IS NULL) = (due_timezone IS NULL) AND (due_time IS NULL OR due_on IS NOT NULL)",
            name="due_whole",
        ),
        CheckConstraint(
            "completed_by IS NULL OR completed_at IS NOT NULL", name="completer_only_when_done"
        ),
        CheckConstraint(
            "pause_reason IS NULL OR paused_at IS NOT NULL", name="pause_reason_only_while_paused"
        ),
        CheckConstraint("completed_at IS NULL OR waiting_on IS NULL", name="done_waits_on_nothing"),
        CheckConstraint(
            "title_they_wrote IS NULL OR worded_through_seq IS NOT NULL",
            name="title_they_wrote_only_once_renamed",
        ),
        CheckConstraint(
            "waiting_for IS NULL OR waiting_on IS NOT NULL", name="waiting_for_needs_a_wait"
        ),
        CheckConstraint(
            "delivery_channel IS NULL OR delivery = 'now'", name="delivery_channel_only_now"
        ),
        # What only GAIA's work can have, and what only the user's can.
        CheckConstraint(
            f"{_GAIA} OR (waiting_on IS NULL AND NOT reads_only_from_apps"
            " AND icon IS NULL AND system_key IS NULL)",
            name="gaia_only_columns",
        ),
        CheckConstraint(
            f"NOT ({_GAIA}) OR (NOT is_reminder AND suggestion IS NULL AND done_until IS NULL)",
            name="user_only_columns",
        ),
        CheckConstraint("reminder_count >= 0", name="reminder_count_not_negative"),
        CheckConstraint(
            "(last_done_at IS NULL) = (done_until IS NULL) AND done_until > last_done_at",
            name="ticked_until_later",
        ),
        CheckConstraint(
            "(external_ref_source IS NULL) = (external_ref_id IS NULL)"
            " AND (external_ref_account IS NULL OR external_ref_id IS NOT NULL)",
            name="external_ref_whole",
        ),
        CheckConstraint("external_ref_id <> ''", name="external_ref_id_not_empty"),
        # The page: a user's open tasks, and their done ones newest first.
        Index(
            "ix_tasks_user_id_open",
            "user_id",
            "assignee",
            text("created_at DESC"),
            postgresql_where=text("completed_at IS NULL"),
        ),
        Index(
            "ix_tasks_user_id_done",
            "user_id",
            text("completed_at DESC"),
            postgresql_where=text("completed_at IS NOT NULL"),
        ),
        Index("ix_tasks_user_id_created_at", "user_id", text("created_at DESC")),
        # Whether an answer's task may run: neither done nor held back by GAIA.
        Index(
            "ix_tasks_answerable",
            "id",
            postgresql_where=text("completed_at IS NULL AND pause_reason IS NULL"),
        ),
        # The reminder scan: the user's own open tasks that ring at a time that has come.
        Index(
            "ix_tasks_due_at_unreminded",
            "due_at",
            postgresql_where=text(
                "completed_at IS NULL AND reminded_at IS NULL AND due_time IS NOT NULL"
                " AND delivery = 'now' AND assignee = 'user'"
            ),
        ),
        # The follow-up scan: reminders that rang once and were neither ticked nor followed up.
        Index(
            "ix_tasks_reminded_at_ignored",
            "reminded_at",
            postgresql_where=text("is_reminder AND reminder_count = 1 AND completed_at IS NULL"),
        ),
        # Tasks whose last day has passed.
        Index(
            "ix_tasks_expires_at",
            "expires_at",
            postgresql_where=text("expires_at IS NOT NULL AND completed_at IS NULL"),
        ),
        # What nobody has touched for weeks.
        Index(
            "ix_tasks_activity_at_open",
            "activity_at",
            postgresql_where=text(
                "completed_at IS NULL AND parent_id IS NULL AND system_key IS NULL"
                " AND external_ref_source IS NULL"
            ),
        ),
        Index(
            "ix_tasks_parent_id",
            "parent_id",
            "user_id",
            "parent_level",
            postgresql_where=text("parent_id IS NOT NULL"),
        ),
        Index(
            "uq_tasks_open_external_ref",
            "user_id",
            "external_ref_source",
            "external_ref_id",
            unique=True,
            postgresql_where=text("external_ref_id IS NOT NULL AND completed_at IS NULL"),
        ),
        Index(
            "uq_tasks_system_key",
            "user_id",
            "system_key",
            unique=True,
            postgresql_where=text("system_key IS NOT NULL"),
        ),
    )


class TaskChecklistItemRow(Base):
    """One line of a task's checklist, in the order the user keeps it."""

    __tablename__ = "task_checklist"

    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey(TASKS_ID, ondelete="CASCADE"), nullable=False
    )
    id: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    completed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("task_id", "id"),
        UniqueConstraint("task_id", "position", deferrable=True, initially="DEFERRED"),
    )


class TaskLinkRow(Base):
    """A task that builds on another one, in the order they were linked."""

    __tablename__ = "task_links"

    task_id: Mapped[str] = mapped_column(Text, nullable=False)
    related_task_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = user_id_column()
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        PrimaryKeyConstraint("task_id", "related_task_id"),
        owned_reference("task_id", "tasks", OnDelete.CASCADE),
        owned_reference("related_task_id", "tasks", OnDelete.CASCADE),
        CheckConstraint("task_id <> related_task_id", name="not_itself"),
    )


class TaskAppRow(Base):
    """An app a task uses; whether it is connected is read from user_integrations."""

    __tablename__ = "task_apps"

    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey(TASKS_ID, ondelete="CASCADE"), nullable=False
    )
    integration_id: Mapped[str] = mapped_column(
        Text, ForeignKey(INTEGRATIONS_ID, ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (PrimaryKeyConstraint("task_id", "integration_id"),)


class TaskDocumentRow(Base):
    """A file GAIA keeps about a task, apart from the task so listing never loads it."""

    __tablename__ = "task_documents"

    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey(TASKS_ID, ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("task_id", "kind"),
        one_of("kind", members(TaskDocumentKind)),
        not_blank("body"),
    )


class TaskMailCursorRow(Base):
    """How far the Inbox desk has read one Gmail account: the last Unix second it dealt with."""

    __tablename__ = "task_mail_cursors"

    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey(TASKS_ID, ondelete="CASCADE"), nullable=False
    )
    account: Mapped[str] = mapped_column(Text, nullable=False)
    processed_at: Mapped[int] = mapped_column(BigInteger, nullable=False)

    __table_args__ = (PrimaryKeyConstraint("task_id", "account"),)


class TaskMailThreadRow(Base):
    """Where a mail thread's task stands with its thread: the last message dealt with, and what was done for it.

    Each *_for column names the message something was done for, so it is done once a message.
    """

    __tablename__ = "task_mail_threads"

    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey(TASKS_ID, ondelete="CASCADE"), primary_key=True
    )
    #: The newest message a run has dealt with; a newer one on the thread is news.
    last_message_id: Mapped[str] = mapped_column(
        Text, nullable=False, **external_id(IdIssuer.INTEGRATION)
    )
    draft_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.INTEGRATION))
    #: The draft as GAIA left it: Gmail gives it another message id once anyone edits it.
    draft_message_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.INTEGRATION))
    #: The message the draft answers.
    draft_for: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.INTEGRATION))
    #: The thread a draft opens when it is a new mail and no reply.
    draft_thread_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.INTEGRATION))
    nudged_for: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.INTEGRATION))
    asked_for: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.INTEGRATION))
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        CheckConstraint(
            "num_nulls(draft_id, draft_message_id, draft_for) IN (0, 3)", name="draft_whole"
        ),
        CheckConstraint(
            "draft_thread_id IS NULL OR draft_id IS NOT NULL", name="draft_thread_of_a_draft"
        ),
    )


class TaskAskRow(Base):
    """What GAIA prepared for the user to say yes to on a task, in the words every surface shows."""

    __tablename__ = "task_asks"

    task_id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    happened: Mapped[str | None] = mapped_column(
        Text, comment="One sentence on what happened, as a list shows it"
    )
    question: Mapped[str] = mapped_column(
        Text, nullable=False, comment="What the user is asked about it, in a few words"
    )
    because: Mapped[str | None] = mapped_column(
        Text, comment="Why GAIA wrote or asks it this way; NULL when that is plain"
    )
    mail: Mapped[dict[str, JsonValue] | None] = mapped_column(
        jsonb(), comment="The mail it is about as it came in; NULL when it is about none"
    )
    facts: Mapped[list[dict[str, JsonValue]]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="[]",
        comment="What in the ask the user can check, each with the words it was read in, read whole",
    )
    draft: Mapped[dict[str, JsonValue] | None] = mapped_column(
        jsonb(),
        comment="The mail that goes out on a yes, as it is shown; NULL when the question is all "
        "that is asked",
    )
    result: Mapped[str | None] = mapped_column(
        Text,
        comment="What GAIA made, as it told the user; NULL unless all that is asked is to read it",
    )
    found: Mapped[str | None] = mapped_column(
        Text, comment="What GAIA has or did before it stopped to ask, as markdown"
    )
    options: Mapped[list[dict[str, JsonValue]]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="[]",
        comment="The answers to pick from with what tells each apart, read whole",
    )
    takes_minutes: Mapped[int | None] = mapped_column(
        Integer,
        comment="How long the thing takes, when the answer is a time for it in the user's calendar",
    )
    files: Mapped[list[dict[str, JsonValue]]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="[]",
        comment="What GAIA made that is looked at with it, each with where it is kept, read whole",
    )
    answered: Mapped[list[dict[str, JsonValue]]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="[]",
        comment="What the user answered to earlier questions of the task, as steps, oldest first",
    )
    commits: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default="false",
        comment="Whether a yes agrees to or promises something in the user's name",
    )
    reply_kind: Mapped[str | None] = mapped_column(
        Text, comment="What the reply does, so yeses to the same kind can be counted"
    )
    send_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(), comment="The user said yes: the draft goes out then unless taken back"
    )
    problem: Mapped[str | None] = mapped_column(
        Text, comment="Why the last yes did not go out, as the user reads it"
    )
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference("task_id", "tasks", OnDelete.CASCADE),
        not_blank("happened"),
        not_blank("question"),
        one_of("reply_kind", members(ReplyKind)),
        CheckConstraint("send_at IS NULL OR draft IS NOT NULL", name="sends_a_draft"),
        CheckConstraint("result IS NULL OR draft IS NULL", name="reads_or_sends"),
        CheckConstraint("takes_minutes > 0", name="takes_time"),
        Index("ix_task_asks_user_id_task_id", "user_id", "task_id"),
    )


class PutOffAskRow(Base):
    """An ask the user wants to hear again later. It is left out until then, and gone once it was told again."""

    __tablename__ = "put_off_asks"

    task_id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    asked: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="A digest of what was put off: anything else the task asks shows at once",
    )
    until: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        owned_reference("task_id", "tasks", OnDelete.CASCADE),
        not_blank("asked"),
        Index("ix_put_off_asks_user_id_task_id", "user_id", "task_id"),
        Index("ix_put_off_asks_until", "until"),
    )


class TaskAskedOnceRow(Base):
    """A question a task asks once ever, and the day it first asked it."""

    __tablename__ = "task_asked_once"

    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey(TASKS_ID, ondelete="CASCADE"), nullable=False
    )
    question: Mapped[str] = mapped_column(Text, nullable=False)
    asked_on: Mapped[date] = mapped_column(Date, nullable=False)

    __table_args__ = (
        PrimaryKeyConstraint("task_id", "question"),
        one_of("question", members(InboxDeskAsk)),
    )


class TaskTriggerRow(Base):
    """One thing that starts or wakes a task: the user's When, or what GAIA is waiting for."""

    __tablename__ = "task_triggers"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    task_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = user_id_column()
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    set_by: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False, server_default="execute")
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="active")

    run_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    cron: Mapped[str | None] = mapped_column(Text)
    timezone: Mapped[str | None] = mapped_column(
        Text, comment="The zone a cron reads its clock in; NULL follows the user as they travel"
    )
    every_weeks: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    weeks_from: Mapped[date | None] = mapped_column(
        Date, comment="The Monday of a week a cron counts; NULL when it counts every week"
    )
    next_fire_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(),
        comment="The one time the scheduler scans: a clock's next time, or when the events "
        "waiting on it have paused long enough to run together",
    )
    needs_live: Mapped[bool | None] = mapped_column(
        Boolean, Computed("CASE WHEN next_fire_at IS NOT NULL THEN true END", persisted=True)
    )

    trigger_name: Mapped[str | None] = mapped_column(Text)
    integration_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(INTEGRATIONS_ID, ondelete="CASCADE"),
        comment="The app the event comes from; NULL for an event of GAIA's own",
    )
    account_id: Mapped[str | None] = mapped_column(
        Text,
        comment="The one connected account whose events count; NULL counts every account",
    )
    config: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(), comment="The event's provider settings, shaped by trigger_name, read whole"
    )
    provider_trigger_ids: Mapped[list[str]] = mapped_column(
        array_of(Text), nullable=False, server_default="{}"
    )
    resolution: Mapped[str | None] = mapped_column(Text)
    after_task_id: Mapped[str | None] = mapped_column(
        Text,
        comment="Fires each time this task finishes: when it is done, or a repeating one's run "
        "succeeds. NULL on a task trigger means the task it followed was deleted",
    )

    conditions: Mapped[list[dict[str, object]]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="[]",
        comment="Field conditions checked in code before the gate, written whole",
    )
    match: Mapped[str] = mapped_column(Text, nullable=False, server_default="all")
    gate: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(), comment="Only if: the condition in words the model checks, written whole"
    )
    gate_skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cooldown_seconds: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    repeat_cooldown: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(),
        comment="Which payload fields name an event's subject and how long one subject holds off its repeats",
    )

    max_fires: Mapped[int | None] = mapped_column(Integer)
    expires_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    fire_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_event_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owner_key(),
        UniqueConstraint("id", "kind"),
        # What a run or an event points at: this trigger, of that task.
        UniqueConstraint("id", "task_id", "user_id"),
        owned_reference("task_id", "tasks", OnDelete.CASCADE),
        owned_reference("after_task_id", "tasks", OnDelete.SET_NULL),
        # A done or switched-off task can have nothing scheduled: the commit itself refuses it.
        ForeignKeyConstraint(
            ["task_id", "user_id", "needs_live"],
            [TASKS_ID, "tasks.user_id", "tasks.is_live"],
            name="task_triggers_only_live_tasks_are_scheduled_fkey",
            ondelete=OnDelete.CASCADE.value,
            deferrable=True,
            initially="DEFERRED",
        ),
        # An account of this user's, of the app the event comes from.
        ForeignKeyConstraint(
            ["user_id", "integration_id", "account_id"],
            [
                "user_integration_accounts.user_id",
                "user_integration_accounts.integration_id",
                "user_integration_accounts.id",
            ],
            ondelete=OnDelete.CASCADE.value,
        ),
        one_of("kind", members(TriggerKind)),
        one_of("set_by", members(TriggerSetter)),
        one_of("action", members(SubscriptionAction)),
        one_of("status", members(TriggerStatus)),
        one_of("trigger_name", {*TRIGGER_CONFIG_CLASSES, *TODO_TRIGGER_NAMES}),
        one_of("resolution", members(SubscriptionResolution)),
        one_of("match", members(ConditionMatch)),
        *(
            CheckConstraint(
                f"(kind = '{kind.value}') = ({column} IS NOT NULL)", name=f"{column}_kind"
            )
            for kind, column in _KIND_COLUMNS.items()
        ),
        CheckConstraint("after_task_id IS NULL OR kind = 'task'", name="after_task_id_kind"),
        CheckConstraint(
            "account_id IS NULL OR integration_id IS NOT NULL", name="account_names_its_app"
        ),
        CheckConstraint("timezone IS NULL OR cron IS NOT NULL", name="timezone_only_with_cron"),
        CheckConstraint(
            f"every_weeks BETWEEN 1 AND {EVERY_WEEKS_MAX} AND (every_weeks > 1) = (weeks_from IS NOT NULL)"
            " AND (weeks_from IS NULL OR cron IS NOT NULL)",
            name="weeks",
        ),
        CheckConstraint(
            "kind = 'event' OR (integration_id IS NULL AND config IS NULL AND resolution IS NULL"
            " AND provider_trigger_ids = '{}')",
            name="event_only_columns",
        ),
        CheckConstraint(
            "kind IN ('event', 'webhook') OR (gate IS NULL AND conditions = '[]'::jsonb"
            " AND repeat_cooldown IS NULL)",
            name="filters_need_a_payload",
        ),
        CheckConstraint(
            # An ended listener hears nothing new, but what it already heard still gets its run.
            "next_fire_at IS NULL OR status = 'active' OR kind IN ('event', 'task', 'webhook')",
            name="only_active_ones_are_due",
        ),
        CheckConstraint("after_task_id <> task_id", name="not_after_itself"),
        CheckConstraint(
            "fire_count >= 0 AND gate_skipped_count >= 0 AND cooldown_seconds >= 0"
            " AND (max_fires IS NULL OR max_fires > 0)",
            name="counters_sane",
        ),
        # The scheduler's only scan.
        Index(
            "ix_task_triggers_next_fire_at",
            "next_fire_at",
            postgresql_where=text("next_fire_at IS NOT NULL"),
        ),
        Index("ix_task_triggers_task_id", "task_id", "user_id", "needs_live"),
        # Removing an account finds the triggers that listened to it; it serves the owner's key too.
        Index("ix_task_triggers_user_id_account", "user_id", "integration_id", "account_id"),
        # GAIA looks again at one time, so a second check can't pile up on the first.
        Index(
            "uq_task_triggers_one_gaia_check",
            "task_id",
            unique=True,
            postgresql_where=text("kind = 'at' AND set_by = 'gaia' AND status = 'active'"),
        ),
        # Dispatch by account: this user's live triggers for one event.
        Index(
            "ix_task_triggers_user_id_trigger_name",
            "user_id",
            "trigger_name",
            postgresql_where=text("trigger_name IS NOT NULL AND status = 'active'"),
        ),
        Index(
            "ix_task_triggers_provider_trigger_ids",
            "provider_trigger_ids",
            postgresql_using="gin",
        ),
        Index(
            "ix_task_triggers_after_task_id",
            "after_task_id",
            "user_id",
            postgresql_where=text("after_task_id IS NOT NULL"),
        ),
        Index(
            "ix_task_triggers_expires_at",
            "expires_at",
            postgresql_where=text("expires_at IS NOT NULL AND status = 'active'"),
        ),
    )


_watch_kind, _watch_key = only_of_kind(TriggerKind.WATCH, key="trigger_id", parent="task_triggers")
_webhook_kind, _webhook_key = only_of_kind(
    TriggerKind.WEBHOOK, key="trigger_id", parent="task_triggers"
)


class TaskWatchRow(Base):
    """What a watch trigger reads, how it decides, and the last thing it saw."""

    __tablename__ = "task_watches"

    trigger_id: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = _watch_kind
    sentence: Mapped[str] = mapped_column(Text, nullable=False)
    template: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[dict[str, object]] = mapped_column(
        jsonb(), nullable=False, comment="Where the value is read: an app, an API, a feed or a page"
    )
    condition: Mapped[dict[str, object]] = mapped_column(
        jsonb(),
        nullable=False,
        comment="The change asked for, shaped by template, compared in code",
    )
    every_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    last_value: Mapped[str | None] = mapped_column(Text)
    last_checked_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(), comment="When it was last proven to be looking at the right thing"
    )
    prove_by: Mapped[datetime | None] = mapped_column(
        AwareDateTime(),
        comment="By when it has to be proven again, or the user hears that GAIA can't see it",
    )
    blind_reason: Mapped[str | None] = mapped_column(Text)
    blind_since: Mapped[datetime | None] = mapped_column(AwareDateTime())
    blind_why: Mapped[str | None] = mapped_column(Text)
    blind_told_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    offer: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(),
        comment="Another place that shows the same, for the user to choose while its page is out of sight",
    )
    memory: Mapped[dict[str, object]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default=text("'{}'"),
        comment="Where on its source it reads, and what it was last asked about",
    )
    seen: Mapped[bytes] = mapped_column(
        LargeBinary,
        nullable=False,
        server_default=text("''"),
        comment="A short mark and a day for everything seen on the source, so nothing old is new",
    )
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        _watch_key,
        one_of("kind", [TriggerKind.WATCH.value]),
        one_of("template", members(WatchTemplate)),
        one_of("blind_reason", members(BlindReason)),
        not_blank("sentence"),
        CheckConstraint("every_minutes > 0", name="every_minutes_positive"),
        CheckConstraint(
            "(blind_reason IS NULL) = (blind_since IS NULL)", name="blind_reason_has_its_time"
        ),
        CheckConstraint(
            "blind_told_at IS NULL OR blind_reason IS NOT NULL", name="only_the_blind_are_told"
        ),
        Index(
            "ix_task_watches_prove_by",
            "prove_by",
            postgresql_where=text("blind_told_at IS NULL"),
        ),
    )


class TaskEventRow(Base):
    """An event that reached a trigger, or the user's answer to the task, kept until a run has dealt with it.

    An answer (a reply, an approval, an app just connected) belongs to no trigger.

    A run that fails gives its events back, so the next run takes them. Once dealt with, only the
    key stays, to turn a repeat delivery away; what the event said is gone.
    """

    __tablename__ = "task_events"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    trigger_id: Mapped[str | None] = mapped_column(Text)
    task_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = user_id_column()
    event_key: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="The provider's own id for it: the same event sent twice is one",
    )
    payload: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(), comment="What the provider sent, shaped by the trigger, dropped once handled"
    )
    received_at: Mapped[datetime] = mapped_column(
        AwareDateTime(), nullable=False, server_default=typed_sql(func.now())
    )
    ready_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(),
        comment="When its own run may start: an answer's, or a change a watch saw. "
        "An app's event follows its trigger's time instead",
    )
    interrupts_because: Mapped[str | None] = mapped_column(
        Text, comment="Why it may break into the user's quiet hours; NULL when it does not"
    )
    tries: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0", comment="Runs that took it and really started"
    )
    run_id: Mapped[str | None] = mapped_column(Text)
    handled_at: Mapped[datetime | None] = mapped_column(AwareDateTime())

    __table_args__ = (
        ForeignKeyConstraint(
            ["trigger_id", "task_id", "user_id"],
            [TASK_TRIGGERS_ID, "task_triggers.task_id", "task_triggers.user_id"],
            ondelete=OnDelete.CASCADE.value,
        ),
        ForeignKeyConstraint(
            ["run_id", "task_id", "user_id"],
            ["task_runs.id", "task_runs.task_id", "task_runs.user_id"],
            ondelete="SET NULL (run_id)",
        ),
        owned_reference("task_id", "tasks", OnDelete.CASCADE),
        UniqueConstraint("trigger_id", "event_key"),
        Index(
            "uq_task_events_answer",
            "task_id",
            "event_key",
            unique=True,
            postgresql_where=text("trigger_id IS NULL"),
        ),
        CheckConstraint(
            "trigger_id IS NOT NULL OR ready_at IS NOT NULL", name="an_answer_has_its_own_time"
        ),
        # The scan for answers whose run is due.
        Index(
            "ix_task_events_ready_at",
            "ready_at",
            postgresql_where=text("ready_at IS NOT NULL AND handled_at IS NULL AND run_id IS NULL"),
        ),
        not_blank("event_key"),
        CheckConstraint(
            "(handled_at IS NULL) = (payload IS NOT NULL)", name="payload_until_handled"
        ),
        # A task's waiting events, oldest first.
        Index(
            "ix_task_events_waiting",
            "task_id",
            "received_at",
            postgresql_where=text("handled_at IS NULL"),
        ),
        Index(
            "ix_task_events_handled_at",
            "handled_at",
            postgresql_where=text("handled_at IS NOT NULL"),
        ),
    )


class TaskWebhookRow(Base):
    """The URL a webhook trigger listens on and how its requests are checked."""

    __tablename__ = "task_webhooks"

    trigger_id: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = _webhook_kind
    path_token: Mapped[str] = mapped_column(Text, nullable=False, **own_handle())
    signing: Mapped[str] = mapped_column(Text, nullable=False, server_default="none")
    secret_encrypted: Mapped[str | None] = mapped_column(Text)
    last_received_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        _webhook_key,
        UniqueConstraint("path_token"),
        one_of("kind", [TriggerKind.WEBHOOK.value]),
        one_of("signing", members(WebhookSigning)),
        CheckConstraint("char_length(path_token) >= 24", name="path_token_unguessable"),
        CheckConstraint(
            "signing <> 'none' OR secret_encrypted IS NULL", name="secret_only_when_signed"
        ),
    )


class TaskTriggerSkipRow(Base):
    """An event a trigger's Only if turned away; only the newest few are kept."""

    __tablename__ = "task_trigger_skips"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    trigger_id: Mapped[str] = mapped_column(
        Text, ForeignKey(TASK_TRIGGERS_ID, ondelete="CASCADE"), nullable=False
    )
    event: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    certainty: Mapped[float | None] = mapped_column(Float())

    __table_args__ = (
        CheckConstraint("certainty BETWEEN 0 AND 1", name="certainty_is_a_probability"),
        Index("ix_task_trigger_skips_trigger_id_id", "trigger_id", "id"),
    )


class TaskTriggerHoldRow(Base):
    """When one subject last fired a trigger, so its repeats are held off for a while."""

    __tablename__ = "task_trigger_holds"

    trigger_id: Mapped[str] = mapped_column(
        Text, ForeignKey(TASK_TRIGGERS_ID, ondelete="CASCADE"), nullable=False
    )
    subject: Mapped[str] = mapped_column(
        Text, nullable=False, comment="Digest of the subject's key fields"
    )
    claimed_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)

    __table_args__ = (PrimaryKeyConstraint("trigger_id", "subject"),)


class TaskRunRow(Base):
    """One run of a GAIA task: what started it, what it did and how it ended."""

    __tablename__ = "task_runs"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    task_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = user_id_column()
    trigger_id: Mapped[str | None] = mapped_column(Text)
    cause: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="running")
    end_reason: Mapped[str | None] = mapped_column(Text)
    scheduled_for: Mapped[datetime | None] = mapped_column(AwareDateTime())
    started_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(),
        comment="A live run keeps moving this on; past it the worker is dead and the run is closed",
    )
    duration_seconds: Mapped[float | None] = mapped_column(
        Numeric(asdecimal=False),
        Computed("extract(epoch FROM completed_at - started_at)", persisted=True),
    )
    begun_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(),
        comment="When a worker took it, which only one can; NULL on a run no worker ever reached",
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    retry_of_id: Mapped[str | None] = mapped_column(Text)
    retry_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(), comment="When a failed run is tried again; cleared once anything else runs"
    )
    changed_something: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default="true",
        comment="Whether it sent or changed anything; assumed until the run proves it did not, "
        "since only a run that changed nothing is safe to try again",
    )
    summary: Mapped[str | None] = mapped_column(Text)
    told: Mapped[str | None] = mapped_column(
        Text, comment="What the user was told of it, as they read it; NULL when nothing was"
    )
    error_message: Mapped[str | None] = mapped_column(Text)
    trace: Mapped[list[dict[str, object]]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="[]",
        comment="The run's tool calls in order, written once at completion and read whole",
    )
    conversation_id: Mapped[str | None] = mapped_column(Text)
    run_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default="agent")
    playbook_id: Mapped[str | None] = mapped_column(Text)
    playbook_reason: Mapped[str | None] = mapped_column(
        Text, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    task_hash: Mapped[str | None] = mapped_column(
        Text,
        comment="The words of a repeating task the run did whole; its playbook is written from runs "
        "that share them",
    )
    delivery: Mapped[str | None] = mapped_column(Text)
    notification_id: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owner_key(),
        UniqueConstraint("id", "task_id", "user_id"),
        owned_reference("task_id", "tasks", OnDelete.CASCADE),
        # Started by a trigger of this same task, and a retry of one of its own runs.
        ForeignKeyConstraint(
            ["trigger_id", "task_id", "user_id"],
            [TASK_TRIGGERS_ID, "task_triggers.task_id", "task_triggers.user_id"],
            ondelete="SET NULL (trigger_id)",
        ),
        ForeignKeyConstraint(
            ["retry_of_id", "task_id", "user_id"],
            ["task_runs.id", "task_runs.task_id", "task_runs.user_id"],
            ondelete="SET NULL (retry_of_id)",
        ),
        owned_reference(
            "conversation_id", "conversations", OnDelete.SET_NULL, parent_key="conversation_id"
        ),
        owned_reference("playbook_id", "playbooks", OnDelete.SET_NULL, parent_key="playbook_id"),
        owned_reference(
            "notification_id", "notifications", OnDelete.SET_NULL, parent_key="notification_id"
        ),
        one_of("cause", members(RunCause)),
        one_of("status", literal_members(TaskRunDocument, "status")),
        one_of("end_reason", members(RunEndReason)),
        one_of("run_mode", members(RunMode)),
        one_of("playbook_reason", members(RunPathReason)),
        one_of("delivery", members(TaskDelivery)),
        CheckConstraint(
            "(status = 'running') = (completed_at IS NULL)", name="running_until_completed"
        ),
        CheckConstraint(
            "(status = 'running') = (lease_expires_at IS NOT NULL)",
            name="only_live_runs_are_leased",
        ),
        CheckConstraint(
            "(status IN ('running', 'success')) = (end_reason IS NULL)",
            name="end_reason_unless_running_or_success",
        ),
        CheckConstraint(
            f"(status = 'skipped') = (end_reason IS NOT NULL AND end_reason IN ({_SKIP_END_REASONS}))",
            name="skip_reason_only_when_skipped",
        ),
        CheckConstraint(
            "end_reason IS NULL OR (status = 'stopped') = (end_reason = 'stopped_by_user')",
            name="stopped_only_by_user",
        ),
        CheckConstraint("retry_of_id <> id", name="not_a_retry_of_itself"),
        CheckConstraint(
            "attempt > 0 AND (retry_of_id IS NULL OR attempt > 1)", name="attempts_count_up"
        ),
        CheckConstraint(
            "retry_at IS NULL OR (status = 'failed' AND NOT changed_something)",
            name="only_a_harmless_failure_is_retried",
        ),
        # The retry scan, and at most one retry waiting a task.
        Index(
            "uq_task_runs_one_retry",
            "task_id",
            unique=True,
            postgresql_where=text("retry_at IS NOT NULL"),
        ),
        Index("ix_task_runs_retry_at", "retry_at", postgresql_where=text("retry_at IS NOT NULL")),
        Index("ix_task_runs_task_id_started_at", "task_id", "user_id", text("started_at DESC")),
        # At most one live run a task, so two triggers firing together cannot run it twice.
        Index(
            "uq_task_runs_one_live",
            "task_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
        # One first try per time it was due, however often the scheduler is woken for it.
        Index(
            "uq_task_runs_one_per_occurrence",
            "trigger_id",
            "scheduled_for",
            unique=True,
            postgresql_where=text(
                "trigger_id IS NOT NULL AND scheduled_for IS NOT NULL AND retry_of_id IS NULL"
            ),
        ),
        Index(
            "ix_task_runs_lease_expires_at",
            "lease_expires_at",
            postgresql_where=text("lease_expires_at IS NOT NULL"),
        ),
        Index("ix_task_runs_user_id_started_at", "user_id", text("started_at DESC")),
        Index("ix_task_runs_completed_at_traced", "completed_at", postgresql_where=HAS_TRACE),
    )


class TaskTemplateRow(Base):
    """A task people can copy from Explore: GAIA's own when it has no author."""

    __tablename__ = "task_templates"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str | None] = system_owned_user_id_column()
    slug: Mapped[str | None] = mapped_column(Text, **own_handle())
    title: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    body: Mapped[str] = mapped_column(Text, nullable=False)
    icon: Mapped[str | None] = mapped_column(Text)
    icon_color: Mapped[str | None] = mapped_column(Text)
    trigger: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(),
        comment="The trigger a copy starts with, checked as a new trigger when it is copied",
    )
    delivery: Mapped[str] = mapped_column(Text, nullable=False, server_default="now")
    categories: Mapped[list[str]] = mapped_column(
        array_of(Text), nullable=False, server_default="{}"
    )
    is_featured: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    published_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        one_of("delivery", members(TaskDelivery)),
        not_blank("title"),
        CheckConstraint(f"icon_color ~ {_COLOR}", name="icon_color_hex"),
        CheckConstraint("user_id IS NULL OR NOT is_featured", name="only_gaia_is_featured"),
        UniqueConstraint("slug"),
        # Explore's own order, whole or narrowed to GAIA's or to everyone else's.
        Index(
            "ix_task_templates_is_featured_published_at",
            text("is_featured DESC"),
            text("published_at DESC"),
            "id",
        ),
    )


class TaskTemplateAppRow(Base):
    """An app a template's copies will use."""

    __tablename__ = "task_template_apps"

    template_id: Mapped[str] = mapped_column(
        Text, ForeignKey("task_templates.id", ondelete="CASCADE"), nullable=False
    )
    integration_id: Mapped[str] = mapped_column(
        Text, ForeignKey(INTEGRATIONS_ID, ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (PrimaryKeyConstraint("template_id", "integration_id"),)
