"""What stops a run before it spends anything: no plan, an owner who left or is leaving, a missing app, no usage left."""

from datetime import datetime

from app.api.v1.middleware.tiered_rate_limiter import CostBudgetExceededException
from app.config.rate_limits import PRIMARY_METERED_FEATURE
from app.constants.task_work import EVENT_RUN_FEATURE_KEY
from app.constants.tasks import OWNER_LEAVING_RECHECK, RunCause
from app.constants.user_activity import ActivityStatus
from app.constants.waits import QUESTION_TTL, WaiterKind
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.tasks import task_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.decorators.entitlements import is_paid
from app.decorators.rate_limiting import enforce_cost_budget
from app.models.outbox_models import Owed, TellOwed
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import RunResult, TaskDocument, TaskRunDocument
from app.models.workflow_execution_models import RunEndReason
from app.services.account_deletion.lock import is_being_deleted
from app.services.question_service import close_question, open_question_of, take_question_of
from app.services.system_workflows.registry import behaviour_of
from app.services.tasks.clocks import spread_offset
from app.services.tasks.engine.pausing import pause_for
from app.services.tasks.jobs.names import job_name_of
from app.services.usage_heads_up import tasks_paused_notice
from app.services.user_activity.status import activity_status_of
from app.utils.timezone import Timezone

_FROM_OUTSIDE = frozenset({RunCause.EVENT, RunCause.WEBHOOK})


@unit_of_work
async def refusal(task: TaskDocument, run: TaskRunDocument, now: datetime) -> RunResult | None:
    """Say why this run must not happen, switching the task off when only the user can fix it."""
    if await is_being_deleted(task.user_id):
        # Not switched off: once restored, a repeat just comes round and the rest is tried again.
        return _skip(
            RunEndReason.OWNER_LEAVING,
            "Skipped: this account is being deleted",
            again_at=now + OWNER_LEAVING_RECHECK,
        )
    if not await is_paid(task.user_id):
        await pause_for(task, DeactivationReason.SUBSCRIPTION_LAPSED, now)
        return _skip(RunEndReason.UNPAID, "Skipped: tasks need an active subscription")
    # The briefs decide for themselves when to stop writing to someone who left.
    if (
        behaviour_of(task.system_key).pausable
        and await activity_status_of(task.user_id) is ActivityStatus.DORMANT
    ):
        await pause_for(task, DeactivationReason.USER_DORMANT, now)
        return _skip(RunEndReason.OWNER_DORMANT, "Skipped: paused while you are away from GAIA")
    # A fixed job reads its open question with the news, and settles which still stands.
    is_held_by_question = job_name_of(task) is None
    if run.cause is RunCause.MANUAL:
        if is_held_by_question:
            # Starting it yourself moves past the question it was waiting on.
            await take_question_of(task.user_id, WaiterKind.TASK, task.id, "new_run")
    elif run.cause is not RunCause.RESUME:
        question = await open_question_of(task.user_id, WaiterKind.TASK, task.id)
        if question is not None and is_held_by_question and question.holds(now):
            return _skip(
                RunEndReason.AWAITING_ANSWER,
                "Skipped: the last run is waiting for your answer",
                again_at=question.created_at + QUESTION_TTL + spread_offset(task.id),
            )
        if question is not None and is_held_by_question:
            await close_question(question, "new_run")
        if not await _is_onboarded(task.user_id):
            return _skip(
                RunEndReason.ONBOARDING_INCOMPLETE,
                "Skipped: waiting for you to finish setting up GAIA",
            )
        apps = (await task_repository.apps(task.user_id, [task.id])).get(task.id, [])
        missing = [app for app in apps if not app.is_connected]
        if missing:
            was_connected = any(app.is_expired for app in missing)
            await pause_for(
                task,
                DeactivationReason.INTEGRATION_EXPIRED
                if was_connected
                else DeactivationReason.INTEGRATION_NEVER_CONNECTED,
                now,
            )
            names = ", ".join(app.name for app in missing)
            return _skip(RunEndReason.NOT_CONNECTED, f"Skipped: {names} is not connected")
    return await _out_of_usage(task, run)


async def _out_of_usage(task: TaskDocument, run: TaskRunDocument) -> RunResult | None:
    feature = EVENT_RUN_FEATURE_KEY if run.cause in _FROM_OUTSIDE else PRIMARY_METERED_FEATURE
    try:
        await enforce_cost_budget(task.user_id, feature_key=feature)
    except CostBudgetExceededException as walled:
        if walled.reset_time is None:
            raise ValueError(
                f"usage ran out for {task.id} without saying when it is back"
            ) from walled
        if behaviour_of(task.system_key).notify_on_failure:
            await _owe_the_notice(task.user_id, walled.reset_time)
        # Spread out, so everything held does not start in the same second.
        return _skip(
            RunEndReason.COST_BUDGET,
            "Skipped: you are out of AI usage for now",
            again_at=walled.reset_time + spread_offset(task.id),
        )
    return None


async def _owe_the_notice(user_id: str, back_at: datetime) -> None:
    """Owe the user word that their tasks wait for the reset; it is said once however many wait."""
    user = await user_repository.get(user_id)
    if user is None:
        raise LookupError(f"user {user_id} is gone")
    tell = tasks_paused_notice(user_id, back_at, Timezone.parse_strict(user.timezone))
    await outbox_repository.add([Owed(payload=TellOwed(tell=tell), key=tell.id)], user_id=user_id)


async def _is_onboarded(user_id: str) -> bool:
    user = await user_repository.get(user_id)
    return bool(user and user.onboarding and user.onboarding.completed)


def _skip(reason: RunEndReason, summary: str, again_at: datetime | None = None) -> RunResult:
    return RunResult(
        status="skipped",
        end_reason=reason,
        changed_something=False,
        summary=summary,
        again_at=again_at,
    )
