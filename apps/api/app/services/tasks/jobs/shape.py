"""The one shape of a fixed job: code gathers, a model decides and writes, code acts.

A job says what it reads, what it asks, how an answer is carried out, and the only app tools it may
write with. Everything around it (starting, retrying, quiet hours, pausing, delivery) is the
engine's. A job's run is always safe to try again: it reads the truth from the app first, and what
it does is named after what it is about, never after the run.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from typing import Generic, TypeVar

from langchain_core.tools import BaseTool

from app.agents.tools.execute.dispatch import ToolSpace, dispatch_config_for, dispatch_tool
from app.agents.tools.execute.resolver import resolve_tool
from app.config.oauth_config import get_integration_by_tool_slug
from app.constants.tasks import DIDNT_ANSWER, RunCause
from app.models.execute_models import AllowedEffect, DispatchErrorKind, Exposure
from app.models.outbox_models import TaskMessage
from app.models.task_models import TaskDocument, TaskEventDocument, TaskRunDocument
from app.models.user_models import UserDocument
from app.models.workflow_models import TriggerType
from app.services.hil.policy import call_policy
from app.services.quiet_hours import message_class
from app.services.tasks.errors import BrokeOffError
from app.services.tasks.jobs.names import JobName
from app.utils.timezone import Timezone

F = TypeVar("F")
D = TypeVar("D")


@dataclass(frozen=True, slots=True)
class JobRun:
    """One run of a job: whose, of which task, and what started it."""

    task: TaskDocument
    run: TaskRunDocument
    events: Sequence[TaskEventDocument]
    user: UserDocument
    now: datetime

    @property
    def zone(self) -> tzinfo:
        return Timezone.parse_strict(self.user.timezone).tzinfo

    @property
    def zone_name(self) -> str:
        return self.user.timezone or Timezone.utc().value

    @property
    def occasion(self) -> str:
        """Name what the run is for the same way when it is tried again."""
        planned = self.run.scheduled_for
        return planned.isoformat() if planned else self.run.retry_of_id or self.run.id

    @property
    def trigger_type(self) -> TriggerType:
        """Return what started it, as deliveries are counted."""
        if self.run.cause is RunCause.MANUAL:
            return TriggerType.MANUAL
        return TriggerType.TODO_TRIGGER if self.events else TriggerType.SCHEDULED_TODO

    def message(self, words: str, *, about: str) -> TaskMessage:
        """Write what the run has to say to the user; about names it, so it is said once."""
        return TaskMessage(
            user_id=self.task.user_id,
            task_id=self.task.id,
            about=about,
            message=words,
            message_class=message_class(any(event.interrupts_because for event in self.events)),
            trigger_type=self.trigger_type,
        )


@dataclass(frozen=True, slots=True)
class Nothing:
    """Nothing asks for a decision, so no model is called and the user hears nothing."""

    summary: str
    #: What the task was about is gone, so the task is over.
    is_over: bool = False


class NeedsApprovalError(Exception):
    """The user wants to be asked before this call, which only the agent's gate can do."""


class JobWriteFailedError(BrokeOffError):
    """An app, or the task's own reach, refused a write the job made."""

    def __init__(self, tool: str, kind: DispatchErrorKind | None) -> None:
        silent = get_integration_by_tool_slug(tool) if kind is DispatchErrorKind.TIMEOUT else None
        super().__init__(
            f"{tool} failed: {kind.value if kind is not None else 'unknown'}",
            DIDNT_ANSWER.format(app=silent.name) if silent is not None else None,
        )
        self.kind = kind


@dataclass(frozen=True, slots=True)
class Writer:
    """Writes to an app for one run, with the job's own tools and no other."""

    wake: JobRun
    allowed: frozenset[str]

    async def write(self, tool: str, data: dict[str, object], *, account: str | None) -> object:
        """Make one write and return what the app sent back.

        Raises NeedsApprovalError when the user set the tool to ask, before anything is written.
        """
        if tool not in self.allowed:
            raise ValueError(f"{tool} is not a tool this job writes with")
        user_id = self.wake.task.user_id

        async def _tool() -> BaseTool | None:
            resolved = await resolve_tool(user_id, tool)
            return resolved.tool if resolved is not None else None

        if await call_policy(user_id, tool, data, _tool) != "allow":
            raise NeedsApprovalError(tool)
        effect = (
            AllowedEffect.READ_ONLY
            if self.wake.task.reads_only_from_apps
            else AllowedEffect.READ_WRITE
        )
        result = await dispatch_tool(
            user_id=user_id,
            tool_name=tool,
            data=data,
            config=await dispatch_config_for(user_id, task_run_id=self.wake.run.id),
            account=account,
            space=ToolSpace(effect=effect, exposure=Exposure.INTERNAL),
        )
        if not result.ok:
            raise JobWriteFailedError(tool, result.error.kind if result.error is not None else None)
        return result.output


@dataclass(frozen=True)
class Job(Generic[F, D]):
    """A fixed job: the four things that make it one."""

    name: JobName
    gather: Callable[[JobRun], Awaitable[F | Nothing]]
    #: Asks the model, holding its answer to what the facts allow.
    decide: Callable[[JobRun, F], Awaitable[D]]
    #: Carries a decision out and returns the run's one-line record.
    act: Callable[[JobRun, F, D, Writer], Awaitable[str]]
    writes: frozenset[str] = field(default_factory=frozenset)
