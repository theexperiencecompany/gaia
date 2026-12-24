"""Per-step template context builders.

Run after the skip predicate passes, so a step's copy can adapt to what the
user has already set up. Returned keys merge over the engine's base context,
so a builder may also override cta_label.
"""

from collections.abc import Awaitable, Callable, Mapping

from app.config.settings import settings
from app.constants.integrations import GMAIL_INTEGRATION_ID, GOOGLE_CALENDAR_INTEGRATION_ID
from app.db.repositories.why_left import why_left_repository
from app.models.payment_models import PlanDuration
from app.models.user_models import UserDocument
from app.services.nurture.versions import (
    INBOX,
    NEED_OPENINGS,
    NEED_VERSIONS,
    NO_PICK_OPENING,
)
from app.services.nurture.why_left import ANSWERS, why_left_url
from app.services.oauth.oauth_service import check_multiple_integrations_status
from app.services.payments.payment_service import payment_service
from app.utils.money import price_label
from app.utils.user_display import display_first_name
from shared.py.onboarding_needs import NEED_LABELS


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


async def recovery_preview(user: UserDocument) -> Mapping[str, object]:
    """Return the example card for the first need they picked, and today's monthly price."""
    preferences = user.onboarding.preferences if user.onboarding else None
    needs = preferences.needs if preferences else None
    if needs:
        need = needs[0]
        version = NEED_VERSIONS[need]
        opening = NEED_OPENINGS.get(need, f'You picked "{NEED_LABELS[need.value]}".')
    else:
        version, opening = INBOX, NO_PICK_OPENING
    plan = await payment_service.get_pro_plan(PlanDuration.MONTHLY)
    return {
        **await first_name(user),
        "subject": version.subject,
        "cta_label": version.button,
        "opening": f"{opening} {version.intro}",
        "version": version,
        "monthly_price": price_label(plan.amount, plan.currency),
    }


async def questions_left(user: UserDocument) -> Mapping[str, object]:
    """Return how many questions they stopped short of, and what they had picked."""
    preferences = user.onboarding.preferences if user.onboarding else None
    needs = preferences.needs if preferences else None
    picked = NEED_LABELS[needs[0].value] if needs else None
    picked = picked or (preferences.other_need if preferences else None)
    starts = NEED_VERSIONS[needs[0]].starts if needs else "working on it"
    return {
        **await first_name(user),
        "subject": "One question left" if picked else "Two questions left",
        "picked": picked,
        "starts": starts,
    }


async def why_left_links(user: UserDocument) -> Mapping[str, object]:
    """One link per answer, carrying a token that says nothing about who it belongs to."""
    token = await why_left_repository.token_for(user.id)
    return {
        **await first_name(user),
        "answers": [
            (answer, why_left_url(settings.HOST, token, reason))
            for reason, answer in ANSWERS.items()
        ],
    }


CONTEXT_BUILDERS: Mapping[str, Callable[[UserDocument], Awaitable[Mapping[str, object]]]] = {
    "google_connection_status": google_connection_status,
    "questions_left": questions_left,
    "recovery_preview": recovery_preview,
    "why_left_links": why_left_links,
}
