"""Nurture predicates: skip ones (True means the user already does the taught thing) and requirements.

All are async so both maps stay uniform, even for the few that only read the
already-fetched user document.
"""

from collections.abc import Awaitable, Callable, Mapping

from app.constants.integrations import GMAIL_INTEGRATION_ID, GOOGLE_CALENDAR_INTEGRATION_ID
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.workflows import workflow_repository
from app.models.user_models import UserDocument
from app.services.oauth.oauth_service import check_multiple_integrations_status
from app.services.platform_link_service import linked_platforms_of
from app.services.system_workflows.registry import UNLISTED_KEYS
from shared.py.analytics.catalog.onboarding import OnboardingStep

_TODOS_IN_USE_THRESHOLD = 5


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


async def uses_todos(user: UserDocument) -> bool:
    """Return True once the user has enough todos to count as using the feature."""
    return await todo_repository.count_for_user(user.id) >= _TODOS_IN_USE_THRESHOLD


async def has_workflow(user: UserDocument) -> bool:
    """Return True once the user has at least one workflow (auto-generated todo workflows count)."""
    return (
        await workflow_repository.count_for_user(
            user.id, unlisted_keys=UNLISTED_KEYS, exclude_todo_workflows=False
        )
        > 0
    )


# Async without await is intentional: uniform SKIP_PREDICATES interface (see module docstring).
async def linked_platform(user: UserDocument) -> bool:  # NOSONAR python:S7503
    """Return True once the user linked any chat platform (WhatsApp/Telegram/Slack/Discord)."""
    return bool(linked_platforms_of(user))


async def reached_price(user: UserDocument) -> bool:  # NOSONAR python:S7503
    """Return True once the wizard showed the user the price."""
    return bool(user.onboarding and OnboardingStep.PAYWALL_REACHED in user.onboarding.steps_reached)


async def stopped_in_questions(user: UserDocument) -> bool:  # NOSONAR python:S7503
    """Return True when some answers are saved but the last question never was."""
    onboarding = user.onboarding
    if onboarding is None or onboarding.completed:
        return False
    if OnboardingStep.QUESTIONS_ANSWERED in onboarding.steps_reached:
        return False
    return bool(onboarding.preferences and onboarding.preferences.profession)


async def used_gaia(user: UserDocument) -> bool:
    """Return True once the user typed a message to GAIA, from any surface."""
    return await conversation_repository.has_sent_message(user.id)


REQUIREMENTS: Mapping[str, Callable[[UserDocument], Awaitable[bool]]] = {
    "stopped_in_questions": stopped_in_questions,
    "reached_price": reached_price,
    "used_gaia": used_gaia,
}


SKIP_PREDICATES: Mapping[str, Callable[[UserDocument], Awaitable[bool]]] = {
    "onboarding_completed": onboarding_completed,
    "used_chat": used_chat,
    "google_suite_connected": google_suite_connected,
    "uses_todos": uses_todos,
    "has_workflow": has_workflow,
    "linked_platform": linked_platform,
}
