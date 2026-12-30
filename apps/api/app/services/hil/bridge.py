"""Announce a ledger approval to the user, and remember declines.

The approval's ApprovalRequested entry is its card: every client draws it from the
conversation screen. What is left here is telling the people who are not looking
(a push), counting the card, and keeping a declined call from being asked again
in the same turn.
"""

from app.services.analytics_service import capture
from app.services.hil.notify import notify_approval_pending
from app.services.hil.utils import GatedApproval
from shared.py.analytics import UserId
from shared.py.analytics.catalog.hil import HilCardShown
from shared.py.wide_events import log, spawn_logged_task


def announce_approval(approval: GatedApproval, *, background: bool) -> None:
    """Count the card the log now shows, and push it."""
    log.set(
        hil={
            "approval_id": approval.approval_id,
            "tool": approval.tool_call.name,
            "stream_id": approval.stream_id,
        }
    )
    why, judged = approval.why, approval.why.judged
    capture(
        UserId(approval.user_id),
        HilCardShown(
            approval_id=approval.approval_id,
            tool_name=approval.tool_call.name,
            ledger_version=0,
            background=background,
            asked_because=why.asked_because,
            guarded_by=why.guarded_by,
            integration=approval.integration_id,
            judge_choice=judged.choice if judged else None,
            judge_confidence=judged.confidence if judged else None,
            judge_objection=judged.objection if judged else None,
        ),
    )
    # Detached, since a push failure must never block the gate.
    spawn_logged_task(
        "approval_pending_notification",
        notify_approval_pending(approval),
        user={"id": approval.user_id},
        conversation_id=approval.conversation_id,
        approval_id=approval.approval_id,
    )
