"""Skip predicates for nurture steps: True means the user already does the taught thing.

All predicates are async so SKIP_PREDICATES stays a uniform awaitable map,
even for the few that only read the already-fetched user document.
"""

from collections.abc import Awaitable, Callable, Mapping

from app.constants.integrations import GMAIL_INTEGRATION_ID, GOOGLE_CALENDAR_INTEGRATION_ID
from app.constants.tasks import TaskAssignee
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.tasks import task_repository
from app.models.user_models import UserDocument
from app.services.oauth.oauth_service import check_multiple_integrations_status
from app.services.platform_link_service import linked_platforms_of

_TASKS_IN_USE_THRESHOLD = 5


# Async without await is intentional: uniform SKIP_PREDICATES interface (see module docstring).
async def onboarding_completed(user: UserDocument) -> bool:  # NOSONAR python:S7503
    """Return True once the user has finished onboarding."""
    return bool(user.onboarding and user.onboarding.completed)


async def used_chat(user: UserDocument) -> bool:
    """Return True once the user has a real (non-onboarding) conversation."""
    return await conversation_repository.count_non_onboarding(user.id) > 0


async def google_suite_connected(user: UserDocument) -> bool:
    """Return True only when BOTH Gmail and Google Calendar are connected."""
    statuses = await check_multiple_integrations_status(
        [GMAIL_INTEGRATION_ID, GOOGLE_CALENDAR_INTEGRATION_ID], user.id
    )
    return all(statuses.values())


async def uses_own_tasks(user: UserDocument) -> bool:
    """Return True once the user has enough tasks of their own to count as using the feature."""
    return await task_repository.count_made(user.id, TaskAssignee.USER) >= _TASKS_IN_USE_THRESHOLD


async def has_handed_over(user: UserDocument) -> bool:
    """Return True once GAIA has a task of the user's to do."""
    return await task_repository.count_made(user.id, TaskAssignee.GAIA) > 0


# Async without await is intentional: uniform SKIP_PREDICATES interface (see module docstring).
async def linked_platform(user: UserDocument) -> bool:  # NOSONAR python:S7503
    """Return True once the user linked any chat platform (WhatsApp/Telegram/Slack/Discord)."""
    return bool(linked_platforms_of(user))


SKIP_PREDICATES: Mapping[str, Callable[[UserDocument], Awaitable[bool]]] = {
    "onboarding_completed": onboarding_completed,
    "used_chat": used_chat,
    "google_suite_connected": google_suite_connected,
    "uses_own_tasks": uses_own_tasks,
    "has_handed_over": has_handed_over,
    "linked_platform": linked_platform,
}
