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
WEEK = RecoveryVersion(
    topic="week",
    intro="This is what it looks like to hand it to GAIA:",
    card_title="You ask once: do this every Monday",
    rows=(
        CardRow("GAIA does the first pass", "draft ready"),
        CardRow("You read it and fix what is off"),
    ),
    footer="It runs again next week without asking",
    starts="working on it",
)

NEED_VERSIONS: Mapping[OnboardingNeed, RecoveryVersion] = {
    OnboardingNeed.INBOX: INBOX,
    OnboardingNeed.SALES_LEADS: INBOX,
    OnboardingNeed.CREATIVE_REVISIONS: INBOX,
    OnboardingNeed.CALENDAR: MEETINGS,
    OnboardingNeed.SALES_CALL_RESEARCH: MEETINGS,
    OnboardingNeed.REMINDERS: REMINDERS,
    OnboardingNeed.CREATIVE_DEADLINES: REMINDERS,
    OnboardingNeed.STUDENT_ASSIGNMENTS: REMINDERS,
    OnboardingNeed.MORNINGS: WEEK,
    OnboardingNeed.GRUNT_WORK: WEEK,
    OnboardingNeed.TOOLS: WEEK,
    OnboardingNeed.FOUNDER_TEAM_UPDATES: WEEK,
    OnboardingNeed.FOUNDER_COMPETITORS: WEEK,
    OnboardingNeed.EXECUTIVE_REPORTS: WEEK,
    OnboardingNeed.EXECUTIVE_DECISIONS: WEEK,
    OnboardingNeed.PRODUCT_FEEDBACK: WEEK,
    OnboardingNeed.PRODUCT_SPECS: WEEK,
    OnboardingNeed.MARKETING_CONTENT: WEEK,
    OnboardingNeed.MARKETING_REPORTS: WEEK,
    OnboardingNeed.ENGINEERING_PRS: WEEK,
    OnboardingNeed.ENGINEERING_NOTIFICATIONS: WEEK,
    OnboardingNeed.FINANCE_NUMBERS: WEEK,
    OnboardingNeed.FINANCE_REPORTS: WEEK,
    OnboardingNeed.STUDENT_EXAMS: WEEK,
}

#: The two needs whose opening is worded for them; the rest quote the chip.
NEED_OPENINGS: Mapping[OnboardingNeed, str] = {
    OnboardingNeed.INBOX: "You said your inbox is out of control.",
    OnboardingNeed.CALENDAR: "You said you walk into meetings cold.",
}
#: For someone who picked no chip and only typed what they wanted.
NO_PICK_OPENING = "You told me what you want off your plate."
