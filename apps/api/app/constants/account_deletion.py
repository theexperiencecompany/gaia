"""Account deletion: the erase job's pace, and the closed sets the anonymous summary row is written in."""

from datetime import timedelta
from enum import StrEnum

#: Accounts one hourly run erases; the rest wait an hour.
ERASE_BATCH_SIZE = 20
#: How long one run keeps starting accounts; well inside the job's own 30-minute cap.
ERASE_RUN_BUDGET = timedelta(minutes=15)
#: The minute of each hour the run starts on.
ERASE_MINUTE = 25
#: How long erasing one account may take, inside its lease, so a live run never loses its claim.
ERASE_TIMEOUT = timedelta(minutes=10)
#: How long a claimed account stays invisible to other runs: a killed run's account comes back after it.
ERASE_LEASE = timedelta(minutes=30)
#: How long a failed account waits: long enough that the same run never takes it twice.
ERASE_RETRY_DELAY = timedelta(minutes=50)
#: Failed runs of one account before the team is told.
ERASE_ALERT_ATTEMPTS = 3
#: The longest last_error stored.
ERASE_ERROR_MAX_CHARS = 2000

#: Accounts that must share a profession, region or heard-from answer before a summary names it.
SUMMARY_MIN_SHARED = 5
#: The window usage_trend compares with the one before it.
USAGE_TREND_WINDOW = timedelta(days=14)
#: What a summary says instead of an integration that is not in GAIA's own catalogue.
CUSTOM_APP = "custom"


class DeletionSurface(StrEnum):
    """Where a person asked for their account to be deleted."""

    WEB = "web"
    PHONE = "phone"


class SummaryRegion(StrEnum):
    """The area of an IANA timezone, never its city."""

    AFRICA = "africa"
    AMERICA = "america"
    ANTARCTICA = "antarctica"
    ARCTIC = "arctic"
    ASIA = "asia"
    ATLANTIC = "atlantic"
    AUSTRALIA = "australia"
    EUROPE = "europe"
    INDIAN = "indian"
    PACIFIC = "pacific"
    OTHER = "other"


class SummaryProfession(StrEnum):
    """The onboarding role picks; anything typed by hand is other."""

    FOUNDER = "founder"
    EXECUTIVE = "executive"
    SALES = "sales"
    PRODUCT = "product"
    MARKETING = "marketing"
    ENGINEERING = "engineering"
    FINANCE = "finance"
    CREATIVE = "creative"
    STUDENT = "student"
    OTHER = "other"
    UNANSWERED = "unanswered"


class CountRange(StrEnum):
    """A count, as the range it falls in."""

    NONE = "0"
    UP_TO_10 = "1-10"
    UP_TO_100 = "11-100"
    UP_TO_1000 = "101-1000"
    OVER_1000 = "1000+"


class MonthsRange(StrEnum):
    """Months subscribed, as the range they fall in."""

    NONE = "0"
    ONE = "1"
    UP_TO_3 = "2-3"
    UP_TO_6 = "4-6"
    UP_TO_12 = "7-12"
    OVER_12 = "12+"


class PaidRange(StrEnum):
    """Everything paid, in US dollars, as the range it falls in."""

    NONE = "0"
    UP_TO_25 = "1-25"
    UP_TO_100 = "26-100"
    UP_TO_300 = "101-300"
    OVER_300 = "300+"
    OTHER_CURRENCY = "other_currency"
    #: Apple bills its own buyers: GAIA never sees what each period came to in dollars.
    THROUGH_APPLE = "through_apple"


class AiCostRange(StrEnum):
    """What the account's model calls cost, in US dollars, as the range it falls in."""

    NONE = "0"
    UP_TO_1 = "0-1"
    UP_TO_10 = "1-10"
    UP_TO_50 = "10-50"
    OVER_50 = "50+"


class UsageTrend(StrEnum):
    """Days with a message in the last two weeks against the two before; quiet is neither."""

    GROWING = "growing"
    STEADY = "steady"
    DECLINING = "declining"
    QUIET = "quiet"


class SummaryFeature(StrEnum):
    """A part of GAIA the account used."""

    CHAT = "chat"
    TODOS = "todos"
    REMINDERS = "reminders"
    #: The tasks GAIA does; the name is from when those were workflows.
    WORKFLOWS = "workflows"
    BRIEFS = "briefs"
    NOTES = "notes"
    FILES = "files"
    LINKS = "links"
    NONE = "none"
