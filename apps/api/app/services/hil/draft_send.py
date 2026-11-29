"""A draft send as the judge sees it: the email its draft holds, never just the draft's id."""

from app.constants.hil import GMAIL_SEND_DRAFT_TOOL
from app.models.mail_models import DraftEmail
from app.services.hil.intent import JudgedCall
from app.services.hil.prompts import JEV_DRAFT_SEND_DESCRIPTION, JEV_DRAFT_SENDER_UNKNOWN


def draft_send_call(draft: DraftEmail, summary: str) -> JudgedCall:
    """Judge the send on the draft's recipients and content; its thread's people are grounded.

    Shared by the gate and the hil-judge eval, so the eval judges the shape prod does.
    """
    return JudgedCall(
        tool_name=GMAIL_SEND_DRAFT_TOOL,
        description=JEV_DRAFT_SEND_DESCRIPTION.format(
            sender=draft.sender or JEV_DRAFT_SENDER_UNKNOWN
        ),
        # The sender is the account, not a recipient, so it is never grounded as one.
        args=draft.model_dump(exclude={"sender", "thread_participants"}, exclude_defaults=True),
        summary=summary,
        grounded_targets=tuple(draft.thread_participants),
    )
