"""How each stored status and reason reads on the timeline: the one place they meet its lists."""

from app.constants.browser import BrowserEnd, BrowserSessionStatus
from app.constants.outbox import OutboxStatus
from app.constants.payments import CLAIMED_STATUS
from app.constants.timeline import Result, Why
from app.models.notification.notification_models import NotificationStatus
from app.models.webhook_models import WebhookProcessingStatus
from app.models.workflow_execution_models import RunEndReason
from shared.py.approvals import ActionResult, ApprovalOutcome

RUN_RESULTS: dict[str, Result] = {
    "running": Result.OPEN,
    "success": Result.DONE,
    "failed": Result.FAILED,
    "skipped": Result.REFUSED,
    "stopped": Result.NOTHING,
}
RUN_REASONS: dict[str, Why] = {
    RunEndReason.OVERLAPPED: Why.ALREADY_HANDLED,
    RunEndReason.UNPAID: Why.NO_PLAN,
    RunEndReason.OWNER_DORMANT: Why.USER_AWAY,
    RunEndReason.ONBOARDING_INCOMPLETE: Why.SETUP_UNFINISHED,
    RunEndReason.AWAITING_ANSWER: Why.AWAITING_ANSWER,
    RunEndReason.NOT_CONNECTED: Why.NOT_CONNECTED,
    RunEndReason.QUOTA_EXHAUSTED: Why.LIMIT_REACHED,
    RunEndReason.COST_BUDGET: Why.LIMIT_REACHED,
    RunEndReason.TIMED_OUT: Why.TIMED_OUT,
    RunEndReason.INTERRUPTED: Why.SERVER_RESTARTED,
    RunEndReason.AGENT_ERROR: Why.MODEL_FAILED,
    RunEndReason.PLAYBOOK_FALLBACK_FAILED: Why.OUR_ERROR,
    RunEndReason.STOPPED_BY_USER: Why.STOPPED_BY_USER,
}

#: An approval's action is read first: once it ran, how it went is what matters.
APPROVAL_RESULTS: dict[str, Result] = {
    "": Result.OPEN,
    ActionResult.EXECUTING: Result.OPEN,
    ActionResult.EXECUTED: Result.DONE,
    ActionResult.FAILED: Result.FAILED,
    ActionResult.UNKNOWN: Result.UNCONFIRMED,
    ApprovalOutcome.APPROVED: Result.OPEN,
    ApprovalOutcome.DENIED: Result.REFUSED,
    ApprovalOutcome.EXPIRED: Result.REFUSED,
    ApprovalOutcome.CANCELLED: Result.NOTHING,
    ApprovalOutcome.WITHDRAWN: Result.NOTHING,
}
APPROVAL_REASONS: dict[str, Why] = {
    "": Why.AWAITING_ANSWER,
    ActionResult.UNKNOWN: Why.SERVER_RESTARTED,
    ApprovalOutcome.DENIED: Why.DENIED,
    ApprovalOutcome.EXPIRED: Why.NEVER_ANSWERED,
    ApprovalOutcome.CANCELLED: Why.STOPPED_BY_USER,
    ApprovalOutcome.WITHDRAWN: Why.WITHDRAWN,
}

NOTIFICATION_RESULTS: dict[str, Result] = {
    NotificationStatus.PENDING: Result.OPEN,
    NotificationStatus.DELIVERED: Result.DONE,
    NotificationStatus.FAILED: Result.FAILED,
    NotificationStatus.READ: Result.DONE,
    NotificationStatus.ARCHIVED: Result.DONE,
}

OUTBOX_RESULTS: dict[str, Result] = {
    OutboxStatus.PENDING: Result.OPEN,
    OutboxStatus.DONE: Result.DONE,
    OutboxStatus.FAILED: Result.FAILED,
}

PAYMENT_RESULTS: dict[str, Result] = {
    CLAIMED_STATUS: Result.OPEN,
    WebhookProcessingStatus.PROCESSED: Result.DONE,
    WebhookProcessingStatus.IGNORED: Result.NOTHING,
    WebhookProcessingStatus.FAILED: Result.FAILED,
    WebhookProcessingStatus.DEFERRED: Result.OPEN,
    WebhookProcessingStatus.ABANDONED: Result.FAILED,
}

#: Why the browser was released is read first; its last status only on rows stored before that was kept.
BROWSER_RESULTS: dict[str, Result] = {
    BrowserEnd.CLOSED: Result.DONE,
    BrowserEnd.RUN_FAILED: Result.FAILED,
    BrowserEnd.STOPPED: Result.NOTHING,
    BrowserEnd.IDLE: Result.DONE,
    BrowserEnd.HOST_GONE: Result.FAILED,
    BrowserEnd.PAUSED: Result.REFUSED,
    BrowserEnd.CAPPED: Result.NOTHING,
    BrowserEnd.UNREACHABLE: Result.FAILED,
    BrowserEnd.OUT_OF_TIME: Result.FAILED,
    BrowserEnd.GOING_IN_CIRCLES: Result.FAILED,
    BrowserSessionStatus.RUNNING: Result.OPEN,
    BrowserSessionStatus.AWAITING_USER: Result.OPEN,
    BrowserSessionStatus.COMPLETED: Result.DONE,
    BrowserSessionStatus.FAILED: Result.FAILED,
    BrowserSessionStatus.CANCELLED: Result.NOTHING,
}
BROWSER_REASONS: dict[str, Why] = {
    BrowserEnd.RUN_FAILED: Why.MODEL_FAILED,
    BrowserEnd.STOPPED: Why.STOPPED_BY_USER,
    BrowserEnd.HOST_GONE: Why.SERVICE_DOWN,
    BrowserEnd.PAUSED: Why.NEVER_ANSWERED,
    BrowserEnd.CAPPED: Why.LIMIT_REACHED,
    BrowserEnd.UNREACHABLE: Why.SERVICE_DOWN,
    BrowserEnd.OUT_OF_TIME: Why.TIMED_OUT,
    BrowserEnd.GOING_IN_CIRCLES: Why.MODEL_FAILED,
}
