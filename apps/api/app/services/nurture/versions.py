"""The versions of the recovery emails, one per group of onboarding needs.

Every claim is something GAIA does today; the cards are labelled examples.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from app.models.user_models import OnboardingNeed


@dataclass(frozen=True)
class CardRow:
    """One line of the example card, with the tag beside it when GAIA prepared something."""

    text: str
    tag: str | None = None


@dataclass(frozen=True)
class RecoveryVersion:
    """What one group of needs reads: the example card, its button, and what GAIA can start."""

    topic: str
    intro: str
    card_title: str
    rows: tuple[CardRow, ...]
    footer: str
    starts: str

    @property
    def subject(self) -> str:
        """Return the first email's subject."""
        return f"What GAIA would do with your {self.topic}"

    @property
    def button(self) -> str:
        """Return the first email's button label."""
        return f"Do this with my {self.topic}"


INBOX = RecoveryVersion(
    topic="inbox",
    intro="This is what it looks like the first morning with GAIA:",
    card_title="47 emails came in overnight",
    rows=(
        CardRow("Sam needs a yes on the contract", "reply ready"),
        CardRow("Priya asks where the invoice is", "reply ready"),
    ),
    footer="44 others sorted, nothing for you to do",
    starts="sorting your inbox",
)
MEETINGS = RecoveryVersion(
    topic="meetings",
    intro="This is what it looks like before your next one with GAIA:",
    card_title="Call with Sam at 11:00",
    rows=(
        CardRow("What you two last emailed about", "in your brief"),
        CardRow("Three things worth asking", "in your brief"),
    ),
    footer="Sent an hour before, nothing for you to prepare",
    starts="briefing you before meetings",
)
REMINDERS = RecoveryVersion(
    topic="reminders",
    intro="This is what it looks like with GAIA:",
    card_title="You tell it once",
    rows=(
        CardRow("Send Priya the invoice, Friday 9:00", "reminder set"),
        CardRow("Renew the passport, March 3", "reminder set"),
    ),
    footer="It tells you when, nothing to keep in your head",
    starts="keeping track of it for you",
)
MORNING = RecoveryVersion(
    topic="morning",
    intro="This is what it looks like one morning with GAIA:",
    card_title="3 things need you this morning",
    rows=(
        CardRow("GitHub: Sam is waiting on your review of PR 214", "adds CSV export"),
        CardRow("Slack: the launch moved to Thursday", "your demo moves with it"),
        CardRow("Gmail: Priya needs the budget signed by Friday", "reply ready"),
    ),
    footer="Everything else can wait",
    starts="putting your mornings in one summary",
)
COMPETITORS = RecoveryVersion(
    topic="competitors",
    intro="This is what it looks like on a Monday with GAIA:",
    card_title="2 competitors changed something this week",
    rows=(
        CardRow("Northwind cut its starter plan from $29 to $19", "now cheaper than you"),
        CardRow("Acme launched a Slack app", "your customers asked you for one"),
    ),
    footer="The other 3 you named had no news",
    starts="watching your competitors",
)
REPORTS = RecoveryVersion(
    topic="reports",
    intro="This is what it looks like on report day with GAIA:",
    card_title="Last week, on one page",
    rows=(
        CardRow("Signups 212, up 18% on the week before", "from your sheet"),
        CardRow("Refunds 3, all from one billing error", "worth fixing first"),
    ),
    footer="Written from your numbers every Monday, you check it",
    starts="on your reports",
)
DRAFTS = RecoveryVersion(
    topic="drafts",
    intro="This is what it looks like with GAIA:",
    card_title="2 first drafts are ready",
    rows=(
        CardRow("Spec: CSV export, built from 6 customer emails", "ready to edit"),
        CardRow("Post: what shipped this week", "ready to edit"),
    ),
    footer="Nothing goes out until you say",
    starts="on your drafts",
)
EXAM_PREP = RecoveryVersion(
    topic="exam prep",
    intro="This is what it looks like the night you ask GAIA:",
    card_title="12 practice questions from your lecture notes",
    rows=(
        CardRow("6 on cell respiration", "with answers"),
        CardRow("6 on enzymes", "with answers"),
    ),
    footer="Made from the notes you upload",
    starts="on your exam prep",
)
FOLLOW_UPS = RecoveryVersion(
    topic="follow-ups",
    intro="This is what it looks like with GAIA:",
    card_title="2 people still owe you a reply",
    rows=(
        CardRow("Sam has not sent the Q3 numbers, asked Monday", "follow-up drafted"),
        CardRow("Priya went quiet on your proposal 5 days ago", "follow-up drafted"),
    ),
    footer="Nothing sends until you say",
    starts="chasing those replies",
)

NEED_VERSIONS: Mapping[OnboardingNeed, RecoveryVersion] = {
    OnboardingNeed.INBOX: INBOX,
    OnboardingNeed.SALES_LEADS: FOLLOW_UPS,
    OnboardingNeed.CREATIVE_REVISIONS: INBOX,
    OnboardingNeed.CALENDAR: MEETINGS,
    OnboardingNeed.SALES_CALL_RESEARCH: MEETINGS,
    OnboardingNeed.REMINDERS: REMINDERS,
    OnboardingNeed.CREATIVE_DEADLINES: REMINDERS,
    OnboardingNeed.STUDENT_ASSIGNMENTS: REMINDERS,
    OnboardingNeed.MORNINGS: MORNING,
    OnboardingNeed.GRUNT_WORK: REPORTS,
    OnboardingNeed.TOOLS: MORNING,
    OnboardingNeed.FOUNDER_TEAM_UPDATES: MORNING,
    OnboardingNeed.FOUNDER_COMPETITORS: COMPETITORS,
    OnboardingNeed.EXECUTIVE_REPORTS: REPORTS,
    OnboardingNeed.EXECUTIVE_DECISIONS: MORNING,
    OnboardingNeed.PRODUCT_FEEDBACK: MORNING,
    OnboardingNeed.PRODUCT_SPECS: DRAFTS,
    OnboardingNeed.MARKETING_CONTENT: DRAFTS,
    OnboardingNeed.MARKETING_REPORTS: REPORTS,
    OnboardingNeed.ENGINEERING_PRS: MORNING,
    OnboardingNeed.ENGINEERING_NOTIFICATIONS: MORNING,
    OnboardingNeed.FINANCE_NUMBERS: FOLLOW_UPS,
    OnboardingNeed.FINANCE_REPORTS: REPORTS,
    OnboardingNeed.STUDENT_EXAMS: EXAM_PREP,
}

#: The two needs whose opening is worded for them; the rest quote the chip.
NEED_OPENINGS: Mapping[OnboardingNeed, str] = {
    OnboardingNeed.INBOX: "You said your inbox is out of control.",
    OnboardingNeed.CALENDAR: "You said you walk into meetings cold.",
}
#: For someone who picked no chip and only typed what they wanted.
NO_PICK_OPENING = "You told me what you want off your plate."
