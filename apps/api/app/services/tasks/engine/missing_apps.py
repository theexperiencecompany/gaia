"""Switching a task off because a run found it needs an app the user has not connected."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.scheduler_models import DeactivationReason
from app.services.tasks.engine.pausing import pause_for
from app.services.tasks.reading import require_task
from app.services.workflow.integration_requirements import confirm_disconnected


@dataclass(frozen=True)
class MissingApps:
    """What a run's claim came to: the apps really missing, or those it had no business with."""

    missing: list[str] = field(default_factory=list)
    unrelated: list[str] = field(default_factory=list)


@unit_of_work
async def pause_for_missing_apps(
    task_id: str, user_id: str, claimed: Sequence[str], *, used_by_run: Sequence[str]
) -> MissingApps:
    """Switch a task off until its missing apps are connected; a claim that does not check out changes nothing.

    The apps become the task's own, so connecting them is what switches it back on.
    """
    task = await require_task(user_id, task_id)
    apps = [
        app.integration_id
        for app in (await task_repository.apps(user_id, [task_id])).get(task_id, [])
    ]
    named = list(dict.fromkeys(claimed))
    unrelated = [app for app in named if app not in apps and app not in used_by_run]
    if unrelated:
        return MissingApps(unrelated=unrelated)
    missing = await confirm_disconnected(user_id, named)
    if missing:
        await task_repository.replace_apps(task_id, [*apps, *missing])
        await pause_for(task, DeactivationReason.INTEGRATION_NEVER_CONNECTED, datetime.now(UTC))
    return MissingApps(missing=missing)
