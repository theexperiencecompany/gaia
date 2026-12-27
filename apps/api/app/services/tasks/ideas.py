"""What somebody could hand GAIA first: ready-made tasks for what they said at sign-up they want off their plate."""

from collections.abc import Iterator, Mapping, Sequence
from itertools import chain, zip_longest
from types import MappingProxyType
from typing import Final

from app.constants.tasks import IDEAS_SHOWN, TaskAssignee
from app.db.repositories.task_templates import task_template_repository
from app.db.repositories.tasks import task_repository
from app.db.repositories.users import user_repository
from app.models.user_models import OnboardingNeed
from app.schemas.task_templates import TaskTemplateResponse
from app.services.integrations.user_integrations import get_connected_integration_ids
from app.services.tasks.templates import shown

#: The slugs of GAIA's own templates (scripts/data/task_templates.json) that take each need off somebody, best first.
FOR_NEED: Final[Mapping[OnboardingNeed, Sequence[str]]] = MappingProxyType(
    {
        OnboardingNeed.INBOX: ("follow-up-reminders", "email-to-task"),
        OnboardingNeed.CALENDAR: ("meeting-prep", "post-meeting-follow-ups"),
        OnboardingNeed.MORNINGS: ("morning-briefing", "morning-priority-map"),
        OnboardingNeed.REMINDERS: ("birthday-gift-ideas", "rent-reminder"),
        OnboardingNeed.GRUNT_WORK: ("monthly-subscription-audit", "weekly-work-summary"),
        OnboardingNeed.TOOLS: ("morning-priority-map",),
        OnboardingNeed.FOUNDER_TEAM_UPDATES: ("weekly-work-summary", "follow-up-reminders"),
        OnboardingNeed.FOUNDER_COMPETITORS: ("competitor-watch",),
        OnboardingNeed.EXECUTIVE_REPORTS: ("meeting-notes-summary",),
        OnboardingNeed.EXECUTIVE_DECISIONS: ("morning-priority-map",),
        OnboardingNeed.SALES_LEADS: ("follow-up-reminders",),
        OnboardingNeed.SALES_CALL_RESEARCH: ("meeting-prep",),
        OnboardingNeed.PRODUCT_FEEDBACK: ("meeting-notes-summary",),
        OnboardingNeed.PRODUCT_SPECS: ("research-to-outline",),
        OnboardingNeed.MARKETING_CONTENT: ("weekly-content-ideas", "social-post-drafts"),
        OnboardingNeed.MARKETING_REPORTS: ("competitor-watch",),
        OnboardingNeed.ENGINEERING_PRS: ("code-review-reminders",),
        OnboardingNeed.ENGINEERING_NOTIFICATIONS: ("weekly-work-summary", "morning-priority-map"),
        OnboardingNeed.FINANCE_NUMBERS: ("follow-up-reminders",),
        OnboardingNeed.FINANCE_REPORTS: ("monthly-subscription-audit",),
        OnboardingNeed.CREATIVE_REVISIONS: ("post-meeting-follow-ups", "meeting-notes-summary"),
        OnboardingNeed.CREATIVE_DEADLINES: ("add-deadlines-to-calendar", "focus-time"),
        OnboardingNeed.STUDENT_ASSIGNMENTS: ("assignment-tracker", "study-plan-today"),
        OnboardingNeed.STUDENT_EXAMS: ("exam-revision-pack", "lecture-notes-summarizer"),
    }
)
#: What suits nearly everyone; the last ones need no app.
FOR_ANYONE: Final[Sequence[str]] = (
    "follow-up-reminders",
    "meeting-prep",
    "competitor-watch",
    "monthly-subscription-audit",
    "morning-priority-map",
    "weekly-meal-plan",
)


async def ideas_for(user_id: str) -> list[TaskTemplateResponse]:
    """Return a few ready-made tasks that work with the user's apps; none once they gave GAIA a task of their own."""
    if await task_repository.count_made(user_id, TaskAssignee.GAIA) > 0:
        return []
    user = await user_repository.get(user_id)
    preferences = user.onboarding.preferences if user and user.onboarding else None
    wanted = list(dict.fromkeys(_wanted((preferences.needs if preferences else None) or [])))
    found = {each.slug: each for each in await task_template_repository.featured(wanted)}
    apps = await task_template_repository.apps([each.id for each in found.values()])
    connected = await get_connected_integration_ids(user_id)
    works = [
        found[slug]
        for slug in wanted
        if slug in found and connected.issuperset(app for app, _ in apps.get(found[slug].id, []))
    ]
    return await shown(works[:IDEAS_SHOWN])


def _wanted(needs: Sequence[OnboardingNeed]) -> Iterator[str]:
    """Name the best one for each need before the second best of any."""
    by_place = zip_longest(*(FOR_NEED[need] for need in needs))
    return chain((slug for slugs in by_place for slug in slugs if slug), FOR_ANYONE)
