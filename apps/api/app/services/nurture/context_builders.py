"""Per-step template context builders.

Run after the skip predicate passes, so a step's copy can adapt to what the
user has already set up. Returned keys merge over the engine's base context,
so a builder may also override cta_label and the subject.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

from app.config.settings import settings
from app.constants.integrations import GMAIL_INTEGRATION_ID, GOOGLE_CALENDAR_INTEGRATION_ID
from app.db.repositories.why_left import why_left_repository
from app.models.payment_models import PlanDuration
from app.models.user_models import UserDocument
from app.services.nurture.versions import ANYTHING, NEED_SAID, NEED_VERSIONS
from app.services.nurture.why_left import ANSWER_LABELS, why_left_url
from app.services.oauth.oauth_service import check_multiple_integrations_status
from app.services.payments.payment_service import payment_service
from app.utils.money import price_label
from app.utils.user_display import display_first_name
from shared.py.onboarding_needs import NEED_LABELS


@dataclass(frozen=True)
class StepContext:
    """What one builder adds to a step's email: template variables, and a subject of its own."""

    variables: Mapping[str, object]
    subject: str | None = None


async def google_connection_status(user: UserDocument) -> StepContext:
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
    return StepContext(context)


# Async without await is intentional: uniform CONTEXT_BUILDERS interface.
def _greeting(user: UserDocument) -> dict[str, object]:
    """Return the name the recovery emails greet by."""
    return {"first_name": display_first_name(user)}


async def picked_need(user: UserDocument) -> StepContext:
    """Return the first email's words for the first need they picked, and today's monthly price."""
    preferences = user.onboarding.preferences if user.onboarding else None
    needs = preferences.needs if preferences else None
    said = None
    if needs:
        need = needs[0]
        version = NEED_VERSIONS[need]
        said = NEED_SAID.get(need, f'picked "{NEED_LABELS[need.value]}"')
    else:
        version = ANYTHING
        if preferences and preferences.other_need:
            said = "told me what you want off your plate"
    plan = await payment_service.get_pro_plan(PlanDuration.MONTHLY)
    variables = {
        **_greeting(user),
        "said": said,
        "version": version,
        "monthly_price": price_label(plan.amount, plan.currency),
    }
    return StepContext(variables, subject=version.subject)


async def questions_left(user: UserDocument) -> StepContext:  # NOSONAR python:S7503
    """Return how many questions they stopped short of, and what GAIA would start on."""
    preferences = user.onboarding.preferences if user.onboarding else None
    needs = preferences.needs if preferences else None
    answered = bool(preferences and (needs or preferences.other_need))
    left = "one question" if answered else "two questions"
    start = (NEED_VERSIONS[needs[0]] if needs else ANYTHING).start if answered else None
    variables = {**_greeting(user), "left": left, "start": start}
    return StepContext(variables, subject=f"finish setting up GAIA, {left} left")


async def why_left_links(user: UserDocument) -> StepContext:
    """One link per answer, carrying a token that says nothing about who it belongs to."""
    token = await why_left_repository.token_for(user.id)
    variables = {
        **_greeting(user),
        "answers": [
            (label, why_left_url(settings.HOST, token, reason))
            for reason, label in ANSWER_LABELS.items()
        ],
    }
    return StepContext(variables)


CONTEXT_BUILDERS: Mapping[str, Callable[[UserDocument], Awaitable[StepContext]]] = {
    "google_connection_status": google_connection_status,
    "questions_left": questions_left,
    "picked_need": picked_need,
    "why_left_links": why_left_links,
}
