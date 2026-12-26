"""The words of the recovery emails, one version per group of onboarding needs.

Every claim is something GAIA does today.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from app.models.user_models import OnboardingNeed

ONE_OF_MANY = "And that's just one job. You can hand it anything."


@dataclass(frozen=True)
class RecoveryVersion:
    """What one group of needs reads: the first email, and what the third says GAIA starts on."""

    subject: str
    paragraph: str
    start: str
    closing: str = ONE_OF_MANY


INBOX = RecoveryVersion(
    "GAIA can handle your inbox",
    "Imagine tomorrow morning: 47 emails came in, 3 need you, and those replies are already "
    "written. GAIA sorted the rest.",
    "your inbox",
)
FOLLOW_UPS = RecoveryVersion(
    "GAIA can chase people for you",
    "GAIA notices who hasn't replied, writes the nudge, and asks you before it sends. You never "
    "have to remember who owes you an answer.",
    "your follow-ups",
)
MEETINGS = RecoveryVersion(
    "GAIA can prepare your meetings",
    "Before each one, GAIA tells you who you're meeting, what you last talked about, and what's "
    "new at their company.",
    "your meetings",
)
REMINDERS = RecoveryVersion(
    "GAIA can remember it for you",
    'Tell GAIA once: "chase Priya if she hasn\'t replied by Friday." On Friday it checks, and '
    "the nudge is already written.",
    "your reminders",
)
MORNING = RecoveryVersion(
    "GAIA can take on your mornings",
    "Imagine waking up to the 3 things that need you, instead of all of it. The rest is handled, "
    "or waiting for your yes.",
    "your mornings",
)
COMPETITORS = RecoveryVersion(
    "GAIA can watch your competitors",
    "GAIA checks them every week and only tells you what changed. A new price, a new feature, a "
    "new page.",
    "your competitors",
)
REPORTS = RecoveryVersion(
    "GAIA can do that report",
    "Show GAIA once. From then on it's done every Monday, before you sit down.",
    "that report",
)
DRAFTS = RecoveryVersion(
    "GAIA can write the first draft",
    "GAIA writes the first draft. You fix what's off. That's your whole job.",
    "the first draft",
)
EXAMS = RecoveryVersion(
    "GAIA can get you ready for exams",
    "Send GAIA your lecture notes. It sends back a summary and practice questions you can print.",
    "your exams",
)
#: For someone who typed their own need, or told us nothing.
ANYTHING = RecoveryVersion(
    "GAIA can take it off your plate",
    "Text it to GAIA like you'd text a friend. The research, the spreadsheet, the refund you "
    "never chased. It does it and tells you when it's done.",
    "your list",
    closing="You can hand it anything.",
)

NEED_VERSIONS: Mapping[OnboardingNeed, RecoveryVersion] = {
    OnboardingNeed.INBOX: INBOX,
    OnboardingNeed.CREATIVE_REVISIONS: INBOX,
    OnboardingNeed.SALES_LEADS: FOLLOW_UPS,
    OnboardingNeed.FINANCE_NUMBERS: FOLLOW_UPS,
    OnboardingNeed.CALENDAR: MEETINGS,
    OnboardingNeed.SALES_CALL_RESEARCH: MEETINGS,
    OnboardingNeed.REMINDERS: REMINDERS,
    OnboardingNeed.CREATIVE_DEADLINES: REMINDERS,
    OnboardingNeed.STUDENT_ASSIGNMENTS: REMINDERS,
    OnboardingNeed.MORNINGS: MORNING,
    OnboardingNeed.TOOLS: MORNING,
    OnboardingNeed.FOUNDER_TEAM_UPDATES: MORNING,
    OnboardingNeed.EXECUTIVE_DECISIONS: MORNING,
    OnboardingNeed.PRODUCT_FEEDBACK: MORNING,
    OnboardingNeed.ENGINEERING_PRS: MORNING,
    OnboardingNeed.ENGINEERING_NOTIFICATIONS: MORNING,
    OnboardingNeed.FOUNDER_COMPETITORS: COMPETITORS,
    OnboardingNeed.GRUNT_WORK: REPORTS,
    OnboardingNeed.EXECUTIVE_REPORTS: REPORTS,
    OnboardingNeed.MARKETING_REPORTS: REPORTS,
    OnboardingNeed.FINANCE_REPORTS: REPORTS,
    OnboardingNeed.PRODUCT_SPECS: DRAFTS,
    OnboardingNeed.MARKETING_CONTENT: DRAFTS,
    OnboardingNeed.STUDENT_EXAMS: EXAMS,
}

#: What a need's email says the person said; the rest quote the chip they picked.
NEED_SAID: Mapping[OnboardingNeed, str] = {
    OnboardingNeed.INBOX: "said your inbox is out of control",
    OnboardingNeed.CALENDAR: "said you walk into meetings cold",
    OnboardingNeed.FOUNDER_COMPETITORS: "said you never track your competitors",
    OnboardingNeed.STUDENT_EXAMS: "said you're not ready for your exams",
}
