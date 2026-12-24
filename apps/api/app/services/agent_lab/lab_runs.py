"""Per-run identity for agent-lab runs: workdir layout plus the trigger its task hears it by.

A run belongs to the task that launched it through one event trigger: every event
the run reports starts that task with the event attached.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Final

from app.constants.execute import SANDBOX_LAB_MAX_RUN_SECONDS
from app.constants.tasks import TriggerSetter
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.unit_of_work import unit_of_work
from app.decorators.entitlements import is_paid
from app.models.task_models import TaskDocument, TaskTriggerDocument
from app.models.trigger_configs import SANDBOX_RUN_TRIGGER
from app.schemas.tasks import EventTriggerInput
from app.services.agent_lab.agents_home import AGENTS_RUNS_DIR
from app.services.feature_flags import is_agent_lab_enabled
from app.services.tasks import making
from app.utils.timezone import Timezone

#: Key in the trigger's config naming the run it hears.
RUN_ID_KEY: Final[str] = "run_id"

#: Seed runs CLI installs, so allow time for a cold download.
LAB_SEED_TIMEOUT_SECONDS: Final[int] = 300


def run_dir(run_id: str) -> str:
    """Return the run's folder (its env file) under the agents' home."""
    return f"{AGENTS_RUNS_DIR}/{run_id}"


async def run_triggers(user_id: str) -> list[TaskTriggerDocument]:
    """Return the triggers of the user's open tasks that hear a sandbox run."""
    return await task_trigger_repository.listening(
        SANDBOX_RUN_TRIGGER, user_id=user_id, provider_trigger_id=None
    )


def run_id_of(trigger: TaskTriggerDocument) -> str:
    """Return the run a trigger hears."""
    return str((trigger.config or {})[RUN_ID_KEY])


class LabAccess(StrEnum):
    """Whether a user may run sandbox agents, and if not, which requirement is missing."""

    ALLOWED = "allowed"
    NOT_PAID = "not_paid"
    FLAG_OFF = "flag_off"


async def lab_access(user_id: str) -> LabAccess:
    """Check the paid plan and the AGENT_LAB flag: one rule for launching a run and receiving its events.

    Sharing it means a run is never launched whose events would then be refused.
    """
    if not await is_paid(user_id):
        return LabAccess.NOT_PAID
    if not await is_agent_lab_enabled(user_id):
        return LabAccess.FLAG_OFF
    return LabAccess.ALLOWED


@dataclass(frozen=True)
class RunCapStatus:
    """Whether any run is still within the run cap, and the tasks whose runs all passed it."""

    live: bool
    capped_task_ids: list[str]


def run_cap_status(triggers: Sequence[TaskTriggerDocument]) -> RunCapStatus:
    """Split the runs by SANDBOX_LAB_MAX_RUN_SECONDS since each started."""
    now = datetime.now(UTC)
    live = any(not _is_past_cap(trigger, now) for trigger in triggers)
    capped = [] if live else sorted({trigger.task_id for trigger in triggers})
    return RunCapStatus(live=live, capped_task_ids=capped)


async def lab_run_status(user_id: str) -> RunCapStatus:
    """Split the user's runs by the cap; a live one keeps the sandbox awake.

    A coding agent works without GAIA calls, so nothing else holds the sandbox.
    The flag gates launching a run, never this: it reads off whenever PostHog
    is unreachable, and a running agent must not freeze on that.
    """
    return run_cap_status(await run_triggers(user_id))


@unit_of_work
async def hear_run(task: TaskDocument, run_id: str) -> str:
    """Have every event of a run start the task, until no run can last longer; return what hears it."""
    until_its_cap = EventTriggerInput(
        trigger_name=SANDBOX_RUN_TRIGGER,
        config={RUN_ID_KEY: run_id},
        expires_at=datetime.now(UTC) + timedelta(seconds=SANDBOX_LAB_MAX_RUN_SECONDS),
    )
    # pragma: no mutate start — an event has no clock time to read in a zone
    hears = await making.add_trigger(
        task.user_id, task.id, until_its_cap, Timezone.utc().value, TriggerSetter.GAIA
    )
    # pragma: no mutate end
    return hears.id


def _is_past_cap(trigger: TaskTriggerDocument, now: datetime) -> bool:
    return (now - trigger.created_at).total_seconds() > SANDBOX_LAB_MAX_RUN_SECONDS
