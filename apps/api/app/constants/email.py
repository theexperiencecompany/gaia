"""
Email Constants.

Constants for email processing and display.
"""

from collections.abc import Mapping
from datetime import timedelta
from enum import StrEnum
import re
from typing import Final, Literal

from app.constants.log_tags import LogTag

#: An address inside running text. The lookbehind starts a match only where a run begins: without
#: it, a long unbroken run (inline base64) costs the square of its length.
EMAIL_ADDRESS: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
)

# Per-message fields the Gmail fetch tools can project to: exactly the message view's wire keys.
MessageFieldLiteral = Literal[
    "id",
    "threadId",
    "from",
    "from_address",
    "to",
    "cc",
    "bcc",
    "subject",
    "snippet",
    "body",
    "time",
    "isRead",
    "attachments",
    "labels",
    "bucket",
    "hints",
]

# The Inbox desk's verdict on a message its own run fetched; carried whatever fields were asked for.
DESK_BUCKET_FIELD: MessageFieldLiteral = "bucket"

# Deterministic area hints a fetched message carries into the desk; a nudge, never a verdict.
MAIL_HINT_FIELD: MessageFieldLiteral = "hints"

# Gmail API / Composio / snake_case spellings models send for a projected field (prod: "date"
# alone was 61 refused GMAIL_FETCH_MESSAGES calls), read as the field they name.
MESSAGE_FIELD_SYNONYMS: dict[str, MessageFieldLiteral] = {
    "date": "time",
    "internalDate": "time",
    "internal_date": "time",
    "message_id": "id",
    "messageId": "id",
    "draft_id": "id",
    "draftId": "id",
    "messageTimestamp": "time",
    "thread_id": "threadId",
    "labelIds": "labels",
    "label_ids": "labels",
    "hasAttachment": "attachments",
    "attachmentList": "attachments",
    "is_unread": "isRead",
    "from_name": "from",
}

# Curated per-message fields returned when the caller does not specify any:
# metadata + snippet, deliberately excluding the full `body` and `cc`/`bcc` to
# keep the LLM payload small. An explicit empty list means "all fields" instead.
DEFAULT_SUMMARY_FIELDS: list[MessageFieldLiteral] = [
    "id",
    "threadId",
    "from",
    "to",
    "subject",
    "snippet",
    "time",
    "isRead",
    "labels",
]

# Default display values
UNKNOWN_SENDER = "[Unknown]"
NO_SUBJECT = "[No Subject]"

# Kept as single-line constants so mutation testing can suppress them (it
# cannot suppress interior lines of a multi-line log/error call).
EMAIL_ATTACHMENT_FAIL_LOG = "File attachment could not be resolved"
EMAIL_ATTACHMENT_FAIL_WHY = "The file could not be read or uploaded."
EMAIL_ATTACHMENT_FAIL_FIX = "Check the workspace path or URL is correct, then retry."

# Gmail compose hooks (app/services/composio/hooks/gmail_hooks.py) — same single-line
# rule as above. Import LogTag so the f-string prefix stays identical.
GMAIL_TO_MAPPED_LOG = f"{LogTag.COMPOSIO} Mapped 'to' to 'recipient_email' for"
GMAIL_SKIP_STREAM_LOG = f"{LogTag.COMPOSIO} Skipping streaming: missing fields"
GMAIL_DRAFT_ID_MISSING_LOG = (
    f"{LogTag.COMPOSIO} Draft response carried no id; compose card with attachments suppressed"
)
ATTACHMENTS_NOT_LIST_ERROR = "`attachments` must be a list of file references."
ATTACHMENTS_NO_USER_ERROR = "Cannot resolve file attachments without a user context."
# The pinned Composio Gmail toolkit types `attachment` as a single FileUploadable
# object, not an array, so a second file would upload and then fail the send.
GMAIL_MULTIPLE_ATTACHMENTS_ERROR = "Gmail accepts only one attachment per message."

# Agent-facing description for the friendly ``attachments`` array param (the schema
# itself is derived from AttachmentReference in mail_models, so field changes land
# in one place; only this prose lives here).
EMAIL_ATTACHMENTS_PARAM_DESCRIPTION = (
    "Files to attach. Each item references ONE file by EITHER "
    "'workspace_path' (a file in the current session workspace, e.g. one the user "
    "uploaded or an agent saved there) OR 'url' (a fetchable link). To attach a "
    "Google Drive file, first call GOOGLEDRIVE_DOWNLOAD_FILE and pass the download "
    "URL it returns as 'url'. Total message size must stay under 25 MB."
)

# Email processing limits
EMAIL_QUERY = "in:inbox"
SENT_EMAIL_QUERY = "in:sent"
# Ownership signals (e.g. a social handle the user themselves linked) only exist
# in sent mail, so scans that derive them must span both mailboxes.
INBOX_OR_SENT_EMAIL_QUERY = f"({EMAIL_QUERY} OR {SENT_EMAIL_QUERY})"
MAX_RESULTS = 500
BATCH_SIZE = 50
ONBOARDING_EMAIL_SCAN_LIMIT = 200


# Outbound platform email (transactional sends via app/services/email)
class EmailProviderName(StrEnum):
    """Who sends GAIA's own email; EMAIL_PROVIDER names one."""

    RESEND = "resend"
    CLOUDFLARE = "cloudflare"


#: Top-level domains no mailbox can be on (RFC 2606, RFC 6762). Evals and tests make users
#: there; mailing them bounces, and bounces cost the sending domain its reputation.
UNMAILABLE_TLDS: Final = frozenset({"example", "invalid", "local", "localhost", "test"})

CONTACT_EMAIL = "aryan@heygaia.io"
SUPPORT_EMAIL = "support@heygaia.io"
# Where a self-hosted instance's users report bugs and request features instead.
GAIA_GITHUB_ISSUES_URL = "https://github.com/theexperiencecompany/gaia/issues"
FOUNDER_NAME = "Aryan from GAIA"
FOUNDER_SENDER = f"{FOUNDER_NAME} <{CONTACT_EMAIL}>"
SUPPORT_SENDER = f"GAIA Support <{SUPPORT_EMAIL}>"
# Notification and brief email; a self-host sends it from this mailbox at its own web domain.
BRIEF_SENDER_NAME = "GAIA"
BRIEF_SENDER_MAILBOX = "brief"
#: GAIA Cloud's own mail domain.
GAIA_MAIL_DOMAIN = "heygaia.io"
#: A domain of its own, so complaints about a broadcast never reach sign-in codes and receipts.
BROADCAST_SENDER = f"{FOUNDER_NAME} <aryan@news.{GAIA_MAIL_DOMAIN}>"


def brief_sender(domain: str) -> str:
    """Return the brief sender at domain, named so an inbox lists it as GAIA, not "brief"."""
    return f"{BRIEF_SENDER_NAME} <{BRIEF_SENDER_MAILBOX}@{domain}>"


BRIEF_SENDER = brief_sender(GAIA_MAIL_DOMAIN)
DISCORD_URL = "https://discord.heygaia.io"
WHATSAPP_URL = "https://whatsapp.heygaia.io"
TWITTER_URL = "https://twitter.com/trygaia"
FOUNDER_MEETING_URL = "https://cal.com/aryanranderiya"


class EmailTopic(StrEnum):
    """A sort of email a person can turn off on its own; the value is stored and signed into links."""

    #: The daily and weekly briefs. Kept as the brief schedule's own email channel, never as a topic.
    BRIEFS = "briefs"
    #: Results and reminders someone asked to get by email.
    UPDATES = "updates"
    #: Getting started, badges, and the nudge after being away.
    TIPS = "tips"
    #: What is new in GAIA, and offers: broadcasts to many people.
    NEWS = "news"


class EmailKind(StrEnum):
    """What an email GAIA sends to a person is."""

    WELCOME = "welcome"
    GETTING_STARTED = "getting_started"
    WIN_BACK = "win_back"
    BADGE = "badge"
    BRIEF = "brief"
    NOTIFICATION = "notification"
    BILLING = "billing"
    SUPPORT = "support"
    ACCOUNT = "account"
    NEWS = "news"


#: The topic that turns each kind off; None is always sent.
EMAIL_TOPICS: Final[Mapping[EmailKind, EmailTopic | None]] = {
    EmailKind.WELCOME: None,
    EmailKind.GETTING_STARTED: EmailTopic.TIPS,
    EmailKind.WIN_BACK: EmailTopic.TIPS,
    EmailKind.BADGE: EmailTopic.TIPS,
    EmailKind.BRIEF: EmailTopic.BRIEFS,
    EmailKind.NOTIFICATION: EmailTopic.UPDATES,
    EmailKind.BILLING: None,
    EmailKind.SUPPORT: None,
    EmailKind.ACCOUNT: None,
    EmailKind.NEWS: EmailTopic.NEWS,
}


class SignupDelivery(StrEnum):
    """The outbound effects a signup owes a new user, one per ESP round-trip.

    Each member's value is BOTH the users field stamped when that delivery
    lands and the matching UserDocument attribute, so the job, the
    repository and the recovery sweep name the field exactly once. Absence of
    the stamp is the durable record that the delivery is still owed — it is what
    find_undelivered_signup_ids selects on and what stops a re-run of a job
    whose worker died mid-send from mailing the same person twice.
    """

    WELCOME_EMAIL = "welcome_email_sent_at"
    MARKETING_CONTACT = "marketing_contact_added_at"


# The ARQ task that owns both deliveries; named here so the enqueue side
# (services/email/signup_delivery.py) and the task module cannot drift.
SIGNUP_EMAIL_TASK = "deliver_signup_emails"
# One ARQ job per user. Signup's own enqueue and the recovery sweep derive the
# same id, so a duplicate enqueue dedups to a no-op instead of a second send.
SIGNUP_EMAIL_JOB_ID_TEMPLATE = "signupmail:{user_id}"
# The outbox owes one email per key, so a welcome email it took but whose stamp write
# failed is not mailed again by the hourly sweep.
WELCOME_EMAIL_IDEMPOTENCY_KEY_TEMPLATE = "welcome-email:{user_id}"
# So a replay of the billing effect does not welcome a subscriber twice.
PRO_SUBSCRIPTION_EMAIL_IDEMPOTENCY_KEY_TEMPLATE = "pro-subscription-email:{subscription_id}"
PAYING_TWICE_EMAIL_IDEMPOTENCY_KEY_TEMPLATE = "paying-twice-email:{dodo_id}:{apple_id}"
APPLE_ENDED_EMAIL_IDEMPOTENCY_KEY_TEMPLATE = "apple-ended-email:{subscription_id}"
# An owed welcome email older than this is abandoned, well inside the week the outbox
# remembers that one was sent.
WELCOME_EMAIL_RESEND_WINDOW = timedelta(hours=23)
# Bound on signup's Redis handoff. A lost enqueue is recovered by the sweep, so a
# stalled Redis must cost the signup this long at most, not the OAuth callback.
SIGNUP_EMAIL_ENQUEUE_TIMEOUT_SECONDS = 5
# How far back the recovery sweep looks. This is a safety bound, not a tuning
# knob: every account created before these stamps existed carries neither, so an
# unbounded window would re-mail the entire user base on the first run.
SIGNUP_EMAIL_SWEEP_LOOKBACK_DAYS = 7
# Capped per run so a backlog drains gradually rather than spiking the ESP; the
# stamps make the next run resume with whoever is left.
SIGNUP_EMAIL_SWEEP_MAX_USERS_PER_RUN = 200

SUPPORT_EMAIL_IDEMPOTENCY_KEY_TEMPLATE = "support-email:{ticket_id}:{recipient}"
# One email per request: deleting again after a restore is a new date, so a new email.
ACCOUNT_DELETION_EMAIL_IDEMPOTENCY_KEY_TEMPLATE = "account-deletion:{user_id}:{requested_at}"

# Email profile previews (email links in chat markdown)
MAILTO_PREFIX = "mailto:"
EMAIL_PROFILE_CACHE_TTL_SECONDS = 24 * 60 * 60
EMAIL_PROFILE_CACHE_KEY_TEMPLATE = "email_profile:{user_id}:{email}"
PEOPLE_SEARCH_ENDPOINT = "https://people.googleapis.com/v1/people:searchContacts"
OTHER_CONTACTS_SEARCH_ENDPOINT = "https://people.googleapis.com/v1/otherContacts:search"
PEOPLE_GET_ENDPOINT_TEMPLATE = "https://people.googleapis.com/v1/{resource_name}"
PEOPLE_SEARCH_READ_MASK = "names,emailAddresses,photos,biographies,organizations"
OTHER_CONTACTS_READ_MASK = "names,emailAddresses,photos"
# Google requires a warmup request before otherContacts/searchContacts return
# results after inactivity; retry once after this delay when a search is empty.
PEOPLE_SEARCH_WARMUP_DELAY_SECONDS = 1.5
DOMAIN_FAVICON_URL_TEMPLATE = "https://www.google.com/s2/favicons?domain={domain}&sz=64"
FREEMAIL_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "icloud.com",
        "me.com",
        "proton.me",
        "protonmail.com",
        "aol.com",
    }
)
GRAVATAR_PROFILE_URL_TEMPLATE = "https://gravatar.com/{email_hash}.json"
GRAVATAR_TIMEOUT_SECONDS = 5.0
GRAVATAR_CONNECT_TIMEOUT_SECONDS = 3.0
GOOGLE_CONTACTS_SOURCE_NAME = "Google Contacts"
GRAVATAR_SOURCE_NAME = "Gravatar"
