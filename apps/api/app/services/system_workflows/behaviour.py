"""A task GAIA makes for itself: what it is, and how the engine treats it."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta

from app.models.user_models import UserDocument
from app.schemas.tasks import TaskCreateRequest


@dataclass(frozen=True, slots=True)
class SystemTask:
    """One task GAIA sets up for a user, as it is made and as a reset puts it back."""

    key: str
    #: What it does for them, in the line GAIA describes it with.
    description: str
    request: TaskCreateRequest


@dataclass(frozen=True, slots=True)
class RunAhead:
    """A job every scheduled fire enqueues to run lead before it, given the task id and the fire."""

    task: str
    queue: str
    lead: timedelta


@dataclass(frozen=True, slots=True)
class SystemWorkflowBehaviour:
    """What sets a built-in task apart from a user's; the defaults are a user task's."""

    #: A failed run tells the user.
    notify_on_failure: bool = True
    #: The dormancy, lapsed-plan and disconnected-integration pauses may switch it off.
    pausable: bool = True
    #: The cron the user's own copy runs on, from the user; None keeps the definition's.
    cron_for: Callable[[UserDocument], Awaitable[str]] | None = None
    #: The worker queue its scheduled fires run on; None is the shared queue.
    queue: str | None = None
    #: Work each scheduled fire starts ahead of itself; None starts nothing.
    run_ahead: RunAhead | None = None
    #: What follows switching it off, whatever switched it off, given its owner's id.
    on_switched_off: Callable[[str], Awaitable[None]] | None = None


#: A task with no declared behaviour: every user task, and the integration ones.
USER_WORKFLOW_BEHAVIOUR = SystemWorkflowBehaviour()
