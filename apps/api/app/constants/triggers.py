"""Trigger identifiers shared by the integration catalog and the handlers that route them."""

from datetime import timedelta
from typing import Final

# Composio's sent-mail poll trigger (its slug is also the webhook event type) and
# the GAIA trigger name it is offered under.
GMAIL_EMAIL_SENT_COMPOSIO_SLUG: Final = "GMAIL_EMAIL_SENT_TRIGGER"
GMAIL_EMAIL_SENT_TRIGGER_NAME: Final = "gmail_email_sent"

# The GAIA trigger name for inbound Gmail mail (Composio's GMAIL_NEW_GMAIL_MESSAGE).
GMAIL_NEW_MESSAGE_TRIGGER_NAME: Final = "gmail_new_message"
# The interval-polled trigger on the same Composio event and payload.
GMAIL_POLL_INBOX_TRIGGER_NAME: Final = "gmail_poll_inbox"

# Minimum gap between two fires of one todo's trigger subscription.
DEFAULT_COOLDOWN_SECONDS: Final = 900

# Account-level Gmail triggers that fire once per message, inbound or sent.
PER_EMAIL_TRIGGER_NAMES: Final = frozenset(
    {GMAIL_NEW_MESSAGE_TRIGGER_NAME, GMAIL_EMAIL_SENT_TRIGGER_NAME}
)

# Every Gmail trigger that fires for an email on a thread, as opposed to an account event.
GMAIL_THREAD_MAIL_TRIGGER_NAMES: Final = PER_EMAIL_TRIGGER_NAMES | {GMAIL_POLL_INBOX_TRIGGER_NAME}

# One workflow run per real-world occurrence (e.g. a meeting seen on several calendars).
TRIGGER_OCCURRENCE_KEY: Final = "trigger_occurrence:{workflow_id}:{occurrence}"
TRIGGER_OCCURRENCE_TTL_SECONDS: Final = 24 * 60 * 60

#: How often a matched event may restamp a workflow's or a watch's last-event time: a busy
#: trigger writes once per window.
TRIGGER_EVENT_STAMP_INTERVAL: Final = timedelta(minutes=15)
# A user's app account signed in (first time or back after a disconnect); GAIA emits it itself.
INTEGRATION_CONNECTED_TRIGGER: Final = "integration_connected"
# Subscribable events GAIA emits itself: no Composio trigger stands behind them.
GAIA_EVENT_TRIGGERS: Final = frozenset({INTEGRATION_CONNECTED_TRIGGER})
# The ARQ task that fans a fired trigger out to the todos subscribed to it.
DISPATCH_TODO_SUBSCRIPTIONS_TASK: Final = "dispatch_todo_subscriptions"
