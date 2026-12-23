"""Scout work ahead of a brief: learn a newly connected integration, refresh a brief's scouts before its slot."""

from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.users import user_repository
from app.services.briefing.scouts.lifecycle import forget_integration
from app.services.briefing.scouts.service import learn_connected_integration, refresh_scouts
from app.utils.occurrence import occurrence_stamp
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


async def learn_scout_task(_ctx: ArqJobContext, user_id: str, integration_id: str) -> str:
    """Scout the new integration once; a failure raises so the job records it."""
    log.set(user_id=user_id, integration_id=integration_id)
    user = await user_repository.get(user_id)
    if user is None:
        raise LookupError(f"no user {user_id} to scout {integration_id} for")
    result = await learn_connected_integration(user, integration_id)
    outcome = result.outcome.value if result is not None else "not_scouted"
    log.set_ns("scouts", learn_outcome=outcome)
    return f"learn_scout {integration_id}: {outcome}"


async def forget_scout_task(_ctx: ArqJobContext, user_id: str, integration_id: str) -> str:
    """Drop a disconnected integration's scout and memory once its reconnect grace is over."""
    log.set(user_id=user_id, integration_id=integration_id)
    forgot = await forget_integration(user_id, integration_id)
    log.set_ns("scouts", forgot=forgot)
    return f"forget_scout {integration_id}: {'forgot' if forgot else 'reconnected'}"


async def refresh_scouts_task(
    _ctx: ArqJobContext, user_id: str, trigger_id: str, scheduled_for: int
) -> str:
    """Refresh the scouts of the brief due at scheduled_for, unless that time no longer stands.

    ARQ cannot cancel a deferred job, so a brief moved or switched off still sends this one;
    it runs only while the brief is still to come at the same time.
    """
    log.set(user_id=user_id, trigger_id=trigger_id)
    trigger = await task_trigger_repository.get(trigger_id, user_id=user_id)
    if trigger is None or trigger.next_fire_at is None:
        log.set_ns("scouts", refresh="stale")
        return f"refresh_scouts {trigger_id}: no live brief"
    if occurrence_stamp(trigger.next_fire_at) != scheduled_for:
        log.set_ns("scouts", refresh="stale")
        return f"refresh_scouts {trigger_id}: brief moved"
    user = await user_repository.get(user_id)
    if user is None:
        raise LookupError(f"no user {user_id} to refresh scouts for")
    await refresh_scouts(user)
    log.set_ns("scouts", refresh="kept")
    return f"refresh_scouts {trigger_id}: kept"
