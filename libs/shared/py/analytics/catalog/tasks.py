"""Task events: to-dos, reminders and the work GAIA does, all on the Tasks page."""

from typing import ClassVar, Literal

from shared.py.analytics.catalog.base import ServerEvent, WebEvent
from shared.py.analytics.catalog.delivery import ProactiveDestinationBasis, ProactiveDestinationKind
from shared.py.analytics.catalog.properties import Identifier, ObjectIdStr

__all__ = [
    "TaskAppLearnerProvisioned",
    "TaskAskAnswered",
    "TaskAskPutOff",
    "TaskAskRewritten",
    "TaskCreated",
    "TaskDeleted",
    "TaskFilesLeftOut",
    "TaskFinished",
    "TaskGuideClosed",
    "TaskInboxDeskProvisioned",
    "TaskMailReturned",
    "TaskPublished",
    "TaskRan",
    "TaskReminderRang",
    "TaskReminderSnoozed",
    "TaskResultDelivered",
    "TaskTriggerFired",
    "TaskUndeliveredAnswered",
    "TaskUnpublished",
    "TaskUpdated",
    "TemplateCopied",
]

#: Who does the task: app.constants.tasks.TaskAssignee's values, kept equal by a test in apps/api.
Assignee = Literal["user", "gaia"]


class TaskCreated(ServerEvent):
    """A task was made: on the page, in chat, from a template, or by GAIA for itself."""

    event: ClassVar[str] = "task:created"
    previous_names: ClassVar[tuple[str, ...]] = (
        "todos:created",
        "workflow:created",
        "workflows:created",
        "reminder:created",
    )
    budget_per_user_day: ClassVar[int] = 200

    assignee: Assignee
    origin: Literal["app", "chat", "system", "template"]
    is_reminder: bool
    has_due_date: bool
    is_subtask: bool
    #: What starts it, each kind once.
    trigger_kinds: list[Identifier]


class TaskGuideClosed(WebEvent):
    """The short film on how Tasks works was closed, on its own at the first visit or after it was asked for."""

    event: ClassVar[str] = "task:guide_closed"
    budget_per_user_day: ClassVar[int] = 10

    parts_seen: int
    parts: int
    #: They knew Todos and Workflows, so it began with where those went.
    had_them_before: bool


class TaskUpdated(ServerEvent):
    """A task was edited, handed over, paused or switched back on."""

    event: ClassVar[str] = "task:updated"
    previous_names: ClassVar[tuple[str, ...]] = (
        "todos:updated",
        "workflow:updated",
        "reminder:updated",
    )
    budget_per_user_day: ClassVar[int] = 200

    #: The names of the fields the edit sent.
    fields: list[Identifier]


class TaskFinished(ServerEvent):
    """A task was finished, or a repeating to-do ticked for the day."""

    event: ClassVar[str] = "task:finished"
    previous_names: ClassVar[tuple[str, ...]] = ("todos:toggled",)
    budget_per_user_day: ClassVar[int] = 500

    assignee: Assignee
    by: Literal["user", "gaia", "trigger", "system"]


class TaskTidyAnswered(ServerEvent):
    """The user kept or closed tasks GAIA asked about because nobody touched them."""

    event: ClassVar[str] = "task:tidy_answered"
    budget_per_user_day: ClassVar[int] = 50

    tasks: int
    is_kept: bool


class TaskDeleted(ServerEvent):
    """A task was deleted, with its subtasks."""

    event: ClassVar[str] = "task:deleted"
    previous_names: ClassVar[tuple[str, ...]] = (
        "todos:deleted",
        "workflow:deleted",
        "workflows:deleted",
        "reminder:deleted",
    )
    budget_per_user_day: ClassVar[int] = 200


class TaskRan(ServerEvent):
    """One of GAIA's tasks started a run; trigger_type says what started it."""

    event: ClassVar[str] = "task:ran"
    previous_names: ClassVar[tuple[str, ...]] = ("workflow:executed", "workflows:executed")
    budget_per_user_day: ClassVar[int] = 300

    trigger_type: Identifier
    is_system: bool


class TaskTriggerFired(ServerEvent):
    """An app's event passed a trigger's conditions and gate, and did what the trigger is for."""

    event: ClassVar[str] = "task:trigger_fired"
    previous_names: ClassVar[tuple[str, ...]] = ("todos:trigger_fired",)
    budget_per_user_day: ClassVar[int] = 300

    trigger_name: Identifier
    action: Identifier
    condition_count: int
    #: The fire was the last the trigger allows.
    final_fire: bool


class TaskResultDelivered(ServerEvent):
    """A run's result reached, or failed to reach, the user; destination is where it was routed."""

    event: ClassVar[str] = "task:result_delivered"
    previous_names: ClassVar[tuple[str, ...]] = (
        "todos:run_result_delivered",
        "workflow:result_delivered",
    )
    budget_per_user_day: ClassVar[int] = 200

    delivered: bool
    trigger_type: Identifier
    recurring: bool
    platform: Identifier | None = None
    destination: ProactiveDestinationKind | None = None
    destination_basis: ProactiveDestinationBasis | None = None


class TaskReminderRang(ServerEvent):
    """A reminder rang and reached the user; destination is where it was routed."""

    event: ClassVar[str] = "task:reminder_rang"
    previous_names: ClassVar[tuple[str, ...]] = ("reminder:completed",)
    budget_per_user_day: ClassVar[int] = 50

    task_id: ObjectIdStr
    destination: ProactiveDestinationKind | None = None
    destination_basis: ProactiveDestinationBasis | None = None


class TaskReminderSnoozed(ServerEvent):
    """A user asked for a reminder that just rang again an hour later."""

    event: ClassVar[str] = "task:reminder_snoozed"
    previous_names: ClassVar[tuple[str, ...]] = ("reminder:snoozed",)
    budget_per_user_day: ClassVar[int] = 50


class TaskAskAnswered(ServerEvent):
    """A user said yes to a mail GAIA had ready on a task."""

    event: ClassVar[str] = "task:ask_answered"
    budget_per_user_day: ClassVar[int] = 300

    #: They changed the words before they sent it.
    is_reworded: bool


class TaskFilesLeftOut(ServerEvent):
    """A user said yes to a mail on a task without some of its files."""

    event: ClassVar[str] = "task:files_left_out"
    budget_per_user_day: ClassVar[int] = 300

    count: int


class TaskAskPutOff(ServerEvent):
    """A user left something a task asks of them for later."""

    event: ClassVar[str] = "task:ask_put_off"
    budget_per_user_day: ClassVar[int] = 300
    #: For how long, to the hour.
    hours: int


class TaskAskRewritten(ServerEvent):
    """GAIA made the change a user asked for in a text it has ready to send."""

    event: ClassVar[str] = "task:ask_rewritten"
    budget_per_user_day: ClassVar[int] = 300


class TaskAskedAbout(ServerEvent):
    """A user asked GAIA something about a result it left them, or about what it wants their yes to."""

    event: ClassVar[str] = "task:asked_about"
    budget_per_user_day: ClassVar[int] = 300
    #: What the task had held the answer; otherwise GAIA went to find out.
    is_known: bool


class TaskMailReturned(ServerEvent):
    """A mail a user had said yes to on a task came back, and the task is open again."""

    event: ClassVar[str] = "task:mail_returned"
    budget_per_user_day: ClassVar[int] = 300

    #: app.constants.tasks.MailTrouble's value, or unknown.
    why: Identifier


class TaskUndeliveredAnswered(ServerEvent):
    """A user said what to do about a task's mails that reached nobody."""

    event: ClassVar[str] = "task:undelivered_answered"
    budget_per_user_day: ClassVar[int] = 300

    #: They left those people out rather than say where the mail should go.
    is_left_out: bool


class TaskResultRead(ServerEvent):
    """A user said they read what GAIA made for a task."""

    event: ClassVar[str] = "task:result_read"
    budget_per_user_day: ClassVar[int] = 300


class TaskInboxDeskProvisioned(ServerEvent):
    """The user's Inbox desk exists and its first morning run is armed."""

    event: ClassVar[str] = "task:inbox_desk_provisioned"
    previous_names: ClassVar[tuple[str, ...]] = ("todos:inbox_desk_provisioned",)
    # One desk per user: provisioning repeats only on a reconnect race the insert dedupes.
    budget_per_user_day: ClassVar[int] = 2


class TaskAppLearnerProvisioned(ServerEvent):
    """The user's app learner exists and listens for app accounts connecting."""

    event: ClassVar[str] = "task:app_learner_provisioned"
    previous_names: ClassVar[tuple[str, ...]] = ("todos:app_learner_provisioned",)
    # One learner per user: provisioning repeats only on a connect race the insert dedupes.
    budget_per_user_day: ClassVar[int] = 2


class TaskPublished(ServerEvent):
    """A user put a copy of their task on Explore."""

    event: ClassVar[str] = "task:published"
    previous_names: ClassVar[tuple[str, ...]] = ("workflow:published", "workflows:published")
    budget_per_user_day: ClassVar[int] = 10


class TaskUnpublished(ServerEvent):
    """A user took their task's copy off Explore."""

    event: ClassVar[str] = "task:unpublished"
    previous_names: ClassVar[tuple[str, ...]] = ("workflow:unpublished", "workflows:unpublished")
    budget_per_user_day: ClassVar[int] = 50


class TemplateCopied(ServerEvent):
    """A user made a task of their own from a template."""

    event: ClassVar[str] = "task:template_copied"
    budget_per_user_day: ClassVar[int] = 50
