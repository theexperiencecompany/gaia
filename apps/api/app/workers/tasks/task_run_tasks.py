"""The worker's side of the task engine: carrying out one run, and going on with a long one."""

from datetime import UTC, datetime
from functools import partial

from arq import Retry

from app.agents.core.background.todo_run import PausedTodoRun
from app.constants.tasks import HEAR_APP_EVENT_RETRY, HEAR_APP_EVENT_TRIES, RunCause
from app.db.repositories.task_runs import task_run_repository
from app.models.app_event_models import AppEvent
from app.models.task_models import TaskRunDocument
from app.services.tasks.engine.agent import go_on_with_agent
from app.services.tasks.engine.hearing import hear
from app.services.tasks.engine.pipelines import do_the_work
from app.services.tasks.engine.running import carry_on, carry_out
from app.workers.task_envelope import ArqJobContext
from shared.py.analytics.catalog.attribution import Actor, Trigger
from shared.py.analytics.context import analytics_context, worker_context
from shared.py.wide_events import log

_TRIGGERS = {
    RunCause.MANUAL: Trigger.INTERACTIVE,
    RunCause.SCHEDULE: Trigger.SCHEDULE,
    RunCause.EVENT: Trigger.INTEGRATION_TRIGGER,
    RunCause.WEBHOOK: Trigger.WEBHOOK,
    RunCause.WATCH: Trigger.SCHEDULE,
    RunCause.TASK: Trigger.SCHEDULE,
    RunCause.RESUME: Trigger.INTERACTIVE,
}


async def execute_task_run(_ctx: ArqJobContext, run_id: str) -> str:
    """Carry out a run, attributed to what started it."""
    run = await task_run_repository.get_any(run_id)
    if run is None:
        return "run deleted"
    with analytics_context(worker_context(_TRIGGERS[run.cause]).acting_as(Actor.AGENT)):
        return await carry_out(run_id, do_the_work)


async def continue_task_run(_ctx: ArqJobContext, paused: PausedTodoRun) -> str:
    """Go on with a run that went past an earlier job's time slot."""
    run_id = paused.todo_run.run_id
    run: TaskRunDocument | None = await task_run_repository.get(run_id, user_id=paused.user_id)
    if run is None:
        return "run deleted"
    with analytics_context(worker_context(_TRIGGERS[run.cause]).acting_as(Actor.AGENT)):
        return await carry_on(run_id, paused.user_id, partial(go_on_with_agent, paused))


async def hear_app_event(ctx: ArqJobContext, event: AppEvent) -> str:
    """Offer an app's event to every task that listens for it, again if any of them broke."""
    job_try = ctx.get("job_try", 1)
    try:
        return f"heard by {await hear(event, datetime.now(UTC))}"
    except ExceptionGroup as broken:
        if job_try >= HEAR_APP_EVENT_TRIES:
            raise
        log.warning(
            "tasks.event_retried", trigger_name=event.trigger_name, broken=len(broken.exceptions)
        )
        raise Retry(defer=HEAR_APP_EVENT_RETRY * 2 ** (job_try - 1)) from broken
