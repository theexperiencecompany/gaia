"""Stop everything that runs on a removed self-host member's behalf; their data stays.

What GAIA does for them, their briefs among it, and their reminders are switched off.
Every pause carries DeactivationReason.MEMBER_REMOVED,
which no automatic resume owns, every link they shared stops opening and every
connected app loses its access. Each item is attempted even when another fails, so a
repeated removal finishes what an earlier one left.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from functools import partial

from app.constants.error_codes import MEMBER_OFFBOARDING_INCOMPLETE
from app.db.repositories.tasks import task_repository
from app.models.scheduler_models import DeactivationReason
from app.services.connected_apps.grants import revoke_all_for_removed_member
from app.services.links.service import revoke_all_links_for_user
from app.services.platform_link_service import PlatformLinkService, disconnect_platform_account
from app.services.tasks.engine.pausing import pause_for
from app.utils.errors import AppError
from shared.py.wide_events import log

_REASON = DeactivationReason.MEMBER_REMOVED


Step = Callable[[], Awaitable[object]]


async def _task_steps(user_id: str) -> list[tuple[str, Step]]:
    now = datetime.now(UTC)
    return [
        (f"task:{task.id}", partial(pause_for, task, _REASON, now))
        for task in await task_repository.acting_for(user_id)
    ]


async def _platform_steps(user_id: str) -> list[tuple[str, Step]]:
    return [
        (f"platform:{platform}", partial(disconnect_platform_account, user_id, platform))
        for platform in await PlatformLinkService.get_linked_platforms(user_id)
    ]


#: Each finds one kind of item still running for the member; a failed lookup is itself an item not stopped.
_LOOKUPS: dict[str, Callable[[str], Awaitable[list[tuple[str, Step]]]]] = {
    "tasks": _task_steps,
    "platforms": _platform_steps,
}


def _warn_not_stopped(user_id: str, item: str, error: Exception) -> None:
    log.warning(
        "[members] could not stop an item for a removed member",
        user_id=user_id,
        item=item,
        error=str(error),
        error_type=type(error).__name__,
    )


async def stop_acting_for_removed_member(user_id: str) -> None:
    """Switch off their tasks, briefs and reminders, revoke links and apps, unlink bots."""
    steps: list[tuple[str, Step]] = [
        ("links", partial(revoke_all_links_for_user, user_id)),
        ("connected_apps", partial(revoke_all_for_removed_member, user_id)),
    ]
    failed: list[str] = []
    for name, lookup in _LOOKUPS.items():
        try:
            steps.extend(await lookup(user_id))
        except Exception as e:  # the rest must still stop; the failures are raised below
            failed.append(f"lookup:{name}")
            _warn_not_stopped(user_id, f"lookup:{name}", e)

    stopped = 0
    for item, step in steps:
        try:
            await step()
            stopped += 1
        except Exception as e:  # the rest must still stop; the failures are raised below
            failed.append(item)
            _warn_not_stopped(user_id, item, e)
    log.set(member_offboarding={"stopped": stopped, "failed": len(failed)})
    if failed:
        raise AppError(
            message="The member was removed, but some of their automation is still running",
            why=f"Could not stop: {', '.join(failed)}",
            fix="Remove the member again; each removal retries whatever is still running",
            status_code=503,
            code=MEMBER_OFFBOARDING_INCOMPLETE,
            meta={"user_id": user_id, "failed": failed},
        )
