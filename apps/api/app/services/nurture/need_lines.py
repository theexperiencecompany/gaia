"""What the first recovery email says about the first need a person picked.

The subject reads "<waiting> still waiting"; the line completes "Everything you
set up is still there." Each line claims only what GAIA does today.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from app.models.user_models import OnboardingNeed


@dataclass(frozen=True)
class NeedLine:
    """One need's subject opening, with its verb, and the email's second sentence."""

    waiting: str
    try_it: str

    @property
    def subject(self) -> str:
        """Return the email's subject."""
        return f"{self.waiting} still waiting"


#: For someone who picked no chip and only typed what they wanted.
NO_PICK_LINE = NeedLine("your setup is", "Give it one morning and you'll know.")

NEED_LINES: Mapping[OnboardingNeed, NeedLine] = {
    OnboardingNeed.INBOX: NeedLine(
        "your inbox is", "Give it one morning with your inbox and you'll know."
    ),
    OnboardingNeed.CALENDAR: NeedLine(
        "your meetings are", "Give it one day of meetings and you'll know."
    ),
    OnboardingNeed.MORNINGS: NeedLine("your mornings are", "Give it one morning and you'll know."),
    OnboardingNeed.REMINDERS: NeedLine(
        "your reminders are", "Give it one thing you keep forgetting and you'll know."
    ),
    OnboardingNeed.GRUNT_WORK: NeedLine(
        "your grunt work is", "Give it one chore you hate and you'll know."
    ),
    OnboardingNeed.TOOLS: NeedLine(
        "your tools are", "Give it one job in a tool you use and you'll know."
    ),
    OnboardingNeed.FOUNDER_TEAM_UPDATES: NeedLine(
        "your team updates are", "Give it one round of team updates and you'll know."
    ),
    OnboardingNeed.FOUNDER_COMPETITORS: NeedLine(
        "your competitor watch is", "Give it one competitor to look up and you'll know."
    ),
    OnboardingNeed.EXECUTIVE_REPORTS: NeedLine(
        "your reports are", "Give it one unread report and you'll know."
    ),
    OnboardingNeed.EXECUTIVE_DECISIONS: NeedLine(
        "your decisions are", "Give it one stuck decision and you'll know."
    ),
    OnboardingNeed.SALES_LEADS: NeedLine(
        "your leads are", "Give it one morning with your open threads and you'll know."
    ),
    OnboardingNeed.SALES_CALL_RESEARCH: NeedLine(
        "your call research is", "Give it one call to prepare you for and you'll know."
    ),
    OnboardingNeed.PRODUCT_FEEDBACK: NeedLine(
        "your feedback is", "Give it one pile of feedback and you'll know."
    ),
    OnboardingNeed.PRODUCT_SPECS: NeedLine(
        "your next spec is", "Give it one spec to draft and you'll know."
    ),
    OnboardingNeed.MARKETING_CONTENT: NeedLine(
        "your next piece is", "Give it one piece to draft and you'll know."
    ),
    OnboardingNeed.MARKETING_REPORTS: NeedLine(
        "your report is", "Give it one go at your report and you'll know."
    ),
    OnboardingNeed.ENGINEERING_PRS: NeedLine(
        "your PRs are", "Give it one look at your open PRs and you'll know."
    ),
    OnboardingNeed.ENGINEERING_NOTIFICATIONS: NeedLine(
        "your notifications are", "Give it one day of notifications and you'll know."
    ),
    OnboardingNeed.FINANCE_NUMBERS: NeedLine(
        "your numbers are", "Give it one round of chasing and you'll know."
    ),
    OnboardingNeed.FINANCE_REPORTS: NeedLine(
        "your weekly report is", "Give it one go at that report and you'll know."
    ),
    OnboardingNeed.CREATIVE_REVISIONS: NeedLine(
        "your revisions are", "Give it one thread full of client changes and you'll know."
    ),
    OnboardingNeed.CREATIVE_DEADLINES: NeedLine(
        "your deadlines are", "Give it your next deadline and you'll know."
    ),
    OnboardingNeed.STUDENT_ASSIGNMENTS: NeedLine(
        "your assignments are", "Give it your next assignment and you'll know."
    ),
    OnboardingNeed.STUDENT_EXAMS: NeedLine(
        "your exam prep is", "Give it one set of notes and you'll know."
    ),
}
