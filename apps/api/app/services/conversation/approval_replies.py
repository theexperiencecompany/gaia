"""The ApprovalReplies port over the HIL reply classifier, for button-less surfaces.

A reply that decides no approval may answer a question GAIA's background work sent to
this bot chat (question_reply.answer_from_bot_reply), which resumes that work.
"""

import secrets

from app.constants.hil import (
    HIL_ACK_APPROVED,
    HIL_ACK_APPROVED_ONE,
    HIL_ACK_DENIED,
    HIL_ACK_DENIED_ONE,
    HIL_ACK_NOTHING_WAITING,
    HIL_ACKS_APPROVED_ONLY,
    HIL_ACKS_DENIED_ONLY,
)
from app.constants.waits import QUESTION_ANSWERED_ACK
from app.models.message_models import MessageDict
from app.services.conversation.ports import ApprovalAnswer
from app.services.hil.conversational import (
    ApprovalReplyOutcome,
    classifier_history,
    resolve_pending_from_message,
)
from app.services.hil.describe import describe_action
from app.services.hil.question_reply import answer_from_bot_reply, awaits_bot_answer
from app.services.hil.reply_grammar import read_plain_reply


class HilApprovalReplies:
    """Resolves a typed reply against the conversation's pending approvals, each with its own decision."""

    async def resolve(
        self, conversation_id: str, user_id: str, message_text: str, history: list[MessageDict]
    ) -> ApprovalAnswer | None:
        """Return the answer acknowledging what the reply decided; None when it decided nothing and is no bare yes or no.

        Each decided approval logs its own ApprovalDecided as the HIL resolution records it. A
        failure propagates: a retry re-reads what is still pending, so nothing is decided twice.
        """
        recent = classifier_history(history)
        outcome = await resolve_pending_from_message(conversation_id, user_id, message_text, recent)
        if outcome is not None and outcome.action != "unrelated":
            return ApprovalAnswer(ack=_acknowledgement(outcome))
        if await answer_from_bot_reply(conversation_id, user_id, message_text, recent) is not None:
            return ApprovalAnswer(ack=QUESTION_ANSWERED_ACK)
        if outcome is None and read_plain_reply(message_text, ()) is not None:
            # A bare yes or no whose card was changed or decided first is no new request for the run.
            return ApprovalAnswer(ack=HIL_ACK_NOTHING_WAITING)
        return None

    async def awaits_answer(self, conversation_id: str, user_id: str) -> bool:
        """Return whether a question GAIA's background work sent to this bot chat is open."""
        return await awaits_bot_answer(conversation_id, user_id)


def _acknowledgement(outcome: ApprovalReplyOutcome) -> str | None:
    """Acknowledge the reply; name the action only when it settled one of several waiting.

    None when every approval was a yes with a change: the work asks again with the change shown,
    and a "got it" before that ask would claim the action is under way.
    """
    amended = {record.approval_id for record in outcome.amended}
    if outcome.decided and all(record.approval_id in amended for record in outcome.decided):
        return None
    approved = outcome.action == "approve"
    if len(outcome.decided) != 1:
        return HIL_ACK_APPROVED if approved else HIL_ACK_DENIED
    if outcome.waiting == 1:
        return secrets.choice(HIL_ACKS_APPROVED_ONLY if approved else HIL_ACKS_DENIED_ONLY)
    [record] = outcome.decided
    action = describe_action(record.tool_name, None)
    template = HIL_ACK_APPROVED_ONE if approved else HIL_ACK_DENIED_ONE
    return template.format(action=action[:1].lower() + action[1:])
