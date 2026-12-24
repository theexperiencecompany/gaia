"""Nurture email sequence definition (GAIA-523).

Members get steps that each teach one thing GAIA does; people who never paid get
two recovery emails and nothing else. Steps are declarative data; send/skip
mechanics live in app/services/nurture.
"""

from dataclasses import dataclass
from enum import StrEnum

from app.constants.platform_links import LINKED_ACCOUNTS_SETTINGS_PATH


class NurtureAudience(StrEnum):
    """Who a step is for; someone who paid once and lapsed is in neither."""

    HAS_ACCESS = "has_access"
    NEVER_PAID = "never_paid"


@dataclass(frozen=True)
class NurtureStep:
    """One email in the nurture sequence, evaluated by app/services/nurture."""

    key: str
    day_offset: int  # local calendar days since signup, or since the follows step was sent
    template: str
    subject: str
    skip_predicate: str | None = None  # key into app/services/nurture/predicates.py
    context_builder: str | None = None  # key into app/services/nurture/context_builders.py
    cta_path: str | None = None  # appended to FRONTEND_URL; None = no button (reply is the CTA)
    cta_label: str | None = None
    requires_onboarding: bool = True  # held (not skipped) until onboarding completes
    enabled: bool = True
    audience: NurtureAudience = NurtureAudience.HAS_ACCESS
    requires: str | None = None  # key into predicates.REQUIREMENTS; held until it is true
    follows: str | None = None  # the step whose send this one is timed from
    unless_sent: str | None = None  # a step that stands in for this one; never both


RECOVERY_READY_KEY = "recovery_ready"
RECOVERY_STOPPED_KEY = "recovery_stopped"

NURTURE_STEPS: tuple[NurtureStep, ...] = (
    NurtureStep(
        key=RECOVERY_READY_KEY,
        day_offset=1,
        template="nurture_recovery_ready.html",
        subject="GAIA can take it off your plate",  # the builder follows their first need
        context_builder="picked_need",
        cta_path="/onboarding",
        cta_label="Hand it over",
        requires_onboarding=False,
        audience=NurtureAudience.NEVER_PAID,
        requires="reached_price",
        unless_sent=RECOVERY_STOPPED_KEY,
    ),
    NurtureStep(
        key=RECOVERY_STOPPED_KEY,
        day_offset=1,
        template="nurture_recovery_stopped.html",
        subject="finish setting up GAIA, one question left",  # the builder counts what is left
        context_builder="questions_left",
        cta_path="/onboarding",
        cta_label="Finish setting up, 30 seconds",
        requires_onboarding=False,
        audience=NurtureAudience.NEVER_PAID,
        requires="stopped_in_questions",
    ),
    NurtureStep(
        key="recovery_why_left",
        day_offset=2,
        template="nurture_recovery_why_left.html",
        subject="what stopped you from trying GAIA?",
        context_builder="why_left_links",
        requires_onboarding=False,
        audience=NurtureAudience.NEVER_PAID,
        requires="reached_price",
        follows=RECOVERY_READY_KEY,
    ),
    NurtureStep(
        key="first_win",
        day_offset=1,
        template="nurture_first_win.html",
        subject="Give GAIA one real job today",
        skip_predicate="used_chat",
        cta_path="/c",
        cta_label="Give GAIA a job",
        requires_onboarding=False,
    ),
    NurtureStep(
        key="onboarding_nudge",
        day_offset=2,
        template="nurture_onboarding_nudge.html",
        subject="Two minutes to finish setting up GAIA",
        skip_predicate="onboarding_completed",
        cta_path="/onboarding",
        cta_label="Finish setup",
        requires_onboarding=False,
    ),
    # Skips only when BOTH Gmail and Calendar are connected; the template
    # adapts its pitch (and the builder its CTA label) to whichever is missing.
    NurtureStep(
        key="connect_gmail",
        day_offset=3,
        template="nurture_connect_gmail.html",
        subject="Two minutes of setup, and GAIA gets 10x more useful",
        skip_predicate="google_suite_connected",
        context_builder="google_connection_status",
        cta_path="/integrations",
        cta_label="Connect Gmail & Calendar",
    ),
    # Enable when the daily briefing (feat/daily-briefing-openspec) launches,
    # together with an "opened a recent briefing" skip predicate.
    NurtureStep(
        key="morning_brief",
        day_offset=5,
        template="nurture_morning_brief.html",
        subject="GAIA worked while you slept",
        cta_path="/dashboard",
        cta_label="See today's brief",
        enabled=False,
    ),
    NurtureStep(
        key="smart_todos",
        day_offset=8,
        template="nurture_todos.html",
        subject="Your todo list should be doing the work, not you",
        skip_predicate="uses_todos",
        cta_path="/todos",
        cta_label="Hand GAIA a todo",
    ),
    NurtureStep(
        key="workflows",
        day_offset=11,
        template="nurture_workflows.html",
        subject="Set it up once, never think about it again",
        skip_predicate="has_workflow",
        cta_path="/workflows",
        cta_label="Build your first workflow",
    ),
    NurtureStep(
        key="channels",
        day_offset=14,
        template="nurture_channels.html",
        subject="You don't actually have to open the app",
        skip_predicate="linked_platform",
        cta_path=LINKED_ACCOUNTS_SETTINGS_PATH,
        cta_label="Link a channel",
    ),
    NurtureStep(
        key="founder_checkin",
        day_offset=21,
        template="nurture_checkin.html",
        subject="How is GAIA actually working for you?",
        requires_onboarding=False,
        requires="used_gaia",
    ),
)

# Send window: a step only fires while its days elapsed are within
# [day_offset, day_offset + grace]. Prevents back-filling old accounts.
NURTURE_BACKFILL_GRACE_DAYS = 2

# Candidates one nurture read returns, so the hourly run never holds the whole cohort.
NURTURE_PAGE_SIZE = 500

# Local hour (user timezone) at which nurture emails go out.
NURTURE_SEND_HOUR_LOCAL = 9

# One key per person and step, so a run repeated after a crash cannot mail twice.
NURTURE_EMAIL_IDEMPOTENCY_KEY_TEMPLATE = "nurture-email:{user_id}:{step}"

# Frequency guardrails: member step day_offsets run 1,2,3,5,8,11,14,21 (earliest three
# consecutive), so a 2/week cap would starve the day-3/day-14 steps. 3/week with
# 2-day minimum spacing (in local calendar days) fits the schedule.
NURTURE_MAX_EMAILS_PER_WEEK = 3
NURTURE_MIN_DAYS_BETWEEN_EMAILS = 2

# The public "What stopped you?" pages, one path for the emailed link and the route.
WHY_LEFT_PATH = "/api/v1/nurture/why-left"

# UTM tags appended to every CTA so activation attribution works in PostHog.
NURTURE_UTM_SOURCE = "nurture"
NURTURE_UTM_MEDIUM = "email"
