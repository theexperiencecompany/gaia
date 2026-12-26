"""The outbox: effects a committed change owes that must not be lost (app/services/outbox/)."""

from datetime import timedelta
from enum import StrEnum
from typing import Final


class OutboxEffect(StrEnum):
    """One kind of effect the outbox runs; each has one payload model and one handler."""

    SUBSCRIPTION_WELCOME_EMAIL = "subscription_welcome_email"
    SUBSCRIPTION_WORKFLOW_SYNC = "subscription_workflow_sync"
    INBOX_DESK_PROVISION = "inbox_desk_provision"
    PAID_PERSON_SYNC = "paid_person_sync"
    SUPPORT_EMAILS = "support_emails"
    PROVIDER_ACCOUNT_REVOKE = "provider_account_revoke"
    ACCOUNT_DELETION = "account_deletion"
    #: The one email a locked account gets, an effect of its own so nothing else passes for it.
    ACCOUNT_DELETION_EMAIL = "account_deletion_email"
    SELLER_OVERLAP = "seller_overlap"
    APPLE_ENDED_EMAIL = "apple_ended_email"
    TASK_RUN = "task_run"
    TASK_REMINDER = "task_reminder"
    TELL = "tell"
    TASK_LISTENER = "task_listener"
    TASK_OFFER = "task_offer"
    TASK_ASKS = "task_asks"
    TASK_HELD_RESULTS = "task_held_results"
    TASK_MESSAGE = "task_message"
    TASK_DRAFT_SEND = "task_draft_send"
    APPROVAL_ANSWER = "approval_answer"
    QUESTION_ANSWER = "question_answer"
    #: One email, rendered and ready to hand to the provider.
    EMAIL = "email"


#: The effects that are one email each; every other email is owed as one of these by its effect.
EMAIL_EFFECTS: Final = (OutboxEffect.EMAIL, OutboxEffect.ACCOUNT_DELETION_EMAIL)


class OutboxStatus(StrEnum):
    """Where an outbox row is: still owed, run to completion, or given up on after every attempt."""

    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"


class OutboxOutcome(StrEnum):
    """How one attempt at an effect ended, the label the outbox counter and its alert read."""

    DONE = "done"
    RETRIED = "retried"
    FAILED = "failed"


#: Attempts before a row is given up on and lands in FAILED; the backoff below spans about 4 hours.
OUTBOX_MAX_ATTEMPTS = 10
#: The wait before the first retry; each further attempt doubles it, up to OUTBOX_RETRY_MAX.
OUTBOX_RETRY_BASE = timedelta(seconds=30)
OUTBOX_RETRY_MAX = timedelta(hours=4)
#: How long a claimed row stays invisible to other drainers. Longer than OUTBOX_EFFECT_TIMEOUT,
#: so a live drainer always finishes before its claim lapses; a dead one's rows come back after it.
OUTBOX_LEASE = timedelta(minutes=10)
OUTBOX_EFFECT_TIMEOUT = timedelta(minutes=5)
#: Rows one drain claims; the effects of a batch run concurrently.
OUTBOX_BATCH_SIZE = 20
#: The seconds of each minute the drain cron fires on.
OUTBOX_DRAIN_SECONDS = frozenset({0, 10, 20, 30, 40, 50})
#: How long a finished row is kept for inspection; FAILED rows are kept until someone acts on them.
OUTBOX_DONE_RETENTION = timedelta(days=7)
#: The longest last_error stored; a stack of nested causes is cut to this.
OUTBOX_ERROR_MAX_CHARS = 2000
