"""Per-step template context builders.

Run after the skip predicate passes, so a step's copy can adapt to what the
user has already set up. Returned keys merge over the engine's base context,
so a builder may also override cta_label.
"""

from collections.abc import Awaitable, Callable, Mapping

from app.config.settings import settings
from app.constants.integrations import GMAIL_INTEGRATION_ID, GOOGLE_CALENDAR_INTEGRATION_ID
from app.db.repositories.why_left import why_left_repository
from app.models.user_models import UserDocument
from app.services.nurture.need_lines import NEED_LINES, NO_PICK_LINE
from app.services.nurture.why_left import ANSWER_LABELS, why_left_url
from app.services.oauth.oauth_service import check_multiple_integrations_status
from app.utils.user_display import display_first_name


async def google_connection_status(user: UserDocument) -> Mapping[str, object]:
    """Gmail/Calendar connection flags; overrides cta_label when only one is missing."""
    statuses = await check_multiple_integrations_status(
        [GMAIL_INTEGRATION_ID, GOOGLE_CALENDAR_INTEGRATION_ID], user.id
    )
    gmail = statuses[GMAIL_INTEGRATION_ID]
    calendar = statuses[GOOGLE_CALENDAR_INTEGRATION_ID]
    context: dict[str, object] = {"gmail_connected": gmail, "calendar_connected": calendar}
    if gmail and not calendar:
        context["cta_label"] = "Connect Google Calendar"
    elif calendar and not gmail:
        context["cta_label"] = "Connect Gmail"
    return context


# Async without await is intentional: uniform CONTEXT_BUILDERS interface.
async def first_name(user: UserDocument) -> Mapping[str, object]:  # NOSONAR python:S7503
    """Return the name the recovery emails greet by."""
    return {"first_name": display_first_name(user)}


async def picked_need(user: UserDocument) -> Mapping[str, object]:
    """Return the subject and second sentence about the first need they picked."""
    preferences = user.onboarding.preferences if user.onboarding else None
    needs = preferences.needs if preferences else None
    line = NEED_LINES[needs[0]] if needs else NO_PICK_LINE
    return {**await first_name(user), "subject": line.subject, "try_line": line.try_it}


async def questions_left(user: UserDocument) -> Mapping[str, object]:
    """Return how short of the three questions they stopped, from what is saved."""
    preferences = user.onboarding.preferences if user.onboarding else None
    second_answered = bool(preferences and (preferences.needs or preferences.other_need))
    left = "one question" if second_answered else "two questions"
    return {**await first_name(user), "questions_left": left}


async def why_left_links(user: UserDocument) -> Mapping[str, object]:
    """One link per answer, carrying a token that says nothing about who it belongs to."""
    token = await why_left_repository.token_for(user.id)
    return {
        **await first_name(user),
        "answers": [
            (label, why_left_url(settings.HOST, token, reason))
            for reason, label in ANSWER_LABELS.items()
        ],
    }


CONTEXT_BUILDERS: Mapping[str, Callable[[UserDocument], Awaitable[Mapping[str, object]]]] = {
    "google_connection_status": google_connection_status,
    "picked_need": picked_need,
    "questions_left": questions_left,
    "why_left_links": why_left_links,
}
