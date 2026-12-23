"""The briefs as tasks, and how the engine treats them.

Made at onboarding completion and by the existing-user rollout, not on an app connecting. Both
run the briefing pipeline instead of the agent (briefing_runs), so their words are for display.
"""

from functools import partial

from app.constants.brief_slots import BRIEF_QUEUE, SCOUT_QUEUE
from app.constants.briefing import DAILY_BRIEFING_TASK_KEY, WEEKLY_DIGEST_TASK_KEY
from app.constants.scouts import REFRESH_SCOUTS_TASK, SCOUT_REFRESH_LEAD
from app.constants.tasks import TaskAssignee, TaskDelivery
from app.db.repositories.briefing_state import briefing_state_repository
from app.models.brief_settings_models import BriefingSchedule
from app.models.quiet_hours_models import DEFAULT_QUIET_HOURS
from app.models.user_models import UserDocument
from app.schemas.tasks import ScheduleTriggerInput, TaskCreateRequest
from app.services.briefing.held import release_held_items
from app.services.briefing.run_times import brief_slots, briefing_cron
from app.services.system_workflows.behaviour import RunAhead, SystemTask, SystemWorkflowBehaviour

_DEFAULT_SLOTS = brief_slots(BriefingSchedule(), DEFAULT_QUIET_HOURS, minute=0)


def _brief(key: str, title: str, description: str) -> SystemTask:
    return SystemTask(
        key=key,
        description=description,
        request=TaskCreateRequest(
            title=title,
            body=description,
            assignee=TaskAssignee.GAIA,
            # It delivers itself (in the app, by email, as the chat photo); its run never does.
            delivery=TaskDelivery.SILENT,
            # The default schedule's slot; provisioning gives it the user's own.
            triggers=[ScheduleTriggerInput(cron=_DEFAULT_SLOTS[key].cron)],
        ),
    )


BRIEFING_SYSTEM_TASKS: tuple[SystemTask, ...] = (
    _brief(
        DAILY_BRIEFING_TASK_KEY,
        "Daily Briefing",
        "Your morning brief: curates your list, looks back at yesterday, and plans today.",
    ),
    _brief(
        WEEKLY_DIGEST_TASK_KEY,
        "Weekly Digest",
        "Sunday zoom-out: your week's completed work.",
    ),
)


async def _cron_on_their_schedule(key: str, user: UserDocument) -> str:
    """Return the cron the user's stored briefing schedule gives their brief under key."""
    state = await briefing_state_repository.state_for(user.id)
    return briefing_cron(key, user, state.schedule)


# A brief is no task to the user: never listed, a failure is the logged error and the
# next one runs, and it winds itself down (briefing.wind_down) instead of being paused. It
# runs on its own queue, its scouts refreshed on theirs ahead of its slot.
BRIEFING_BEHAVIOURS: dict[str, SystemWorkflowBehaviour] = {
    key: SystemWorkflowBehaviour(
        notify_on_failure=False,
        pausable=False,
        cron_for=partial(_cron_on_their_schedule, key),
        queue=BRIEF_QUEUE,
        run_ahead=RunAhead(task=REFRESH_SCOUTS_TASK, queue=SCOUT_QUEUE, lead=SCOUT_REFRESH_LEAD),
        # A daily brief switched off (briefs off, a lapsed plan, a removed member) carries nothing.
        on_switched_off=release_held_items if key == DAILY_BRIEFING_TASK_KEY else None,
    )
    for key in (DAILY_BRIEFING_TASK_KEY, WEEKLY_DIGEST_TASK_KEY)
}
