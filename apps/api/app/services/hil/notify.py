"""Wake a user who is not watching when an approval or a question is waiting.

The approval's entry in the conversation log is its record: open clients render
it off the events stream and a bot's conversation follower asks about it. The
phone is woken by a push. An approval asked in GAIA's own work (a todo's or a
workflow's chat) has no follower, so it also goes to the chat app that work's
results go to, as its question and a link to that chat. A run's question takes
the same path, and only from GAIA's own work: in a chat someone follows, the reply
that asks it is already in front of them. One notification keyed by what waits,
so a replayed gate or a replayed ask call sends nothing twice.
"""

from app.constants.notifications import (
    APPROVAL_CHAT_LINK_LABEL,
    APPROVAL_PUSH_TITLE,
    QUESTION_CHAT_LINK_LABEL,
    QUESTION_REPLY_PROMPT,
    QUESTION_TITLE,
    NotificationKind,
)
from app.db.repositories.waits import wait_repository
from app.models.notification.details_models import ApprovalNotification, QuestionNotification
from app.models.notification.notification_models import (
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
    notification_id,
)
from app.models.wait_models import WaitDocument
from app.services.delivery.chat_channel import bot_chat_address
from app.services.delivery.unwatched import is_unwatched, unwatched_chat, waiting_channels
from app.services.hil.utils import GatedApproval
from app.services.notification_service import notification_service
from app.utils.artifact_utils import FILE_LINKS


async def notify_approval_pending(approval: GatedApproval) -> None:
    """Push the pending approval to the user's phones, and to their chat app when no bot follows its chat."""
    chat = await unwatched_chat(approval.user_id, approval.conversation_id)
    await notification_service.notify(
        NotificationRequest(
            id=notification_id(approval.user_id, "approval", approval.approval_id),
            user_id=approval.user_id,
            source=NotificationSourceEnum.APPROVAL,
            channels=waiting_channels(chat),
            content=NotificationContent(title=APPROVAL_PUSH_TITLE, body=approval.summary),
            details=ApprovalNotification(
                kind=NotificationKind.APPROVAL,
                conversation_id=approval.conversation_id,
                approval_id=approval.approval_id,
            ),
            message=_asked_in(
                approval.conversation_id, approval.question, APPROVAL_CHAT_LINK_LABEL
            ),
        )
    )


async def notify_question_pending(asked: WaitDocument, asked_by: str) -> None:
    """Send a question GAIA's own work asked to the user's chat app, answerable there, or to the app, with a link to its chat."""
    user_id, conversation_id, question = asked.user_id, asked.subject_id, asked.subject_name
    if not await is_unwatched(user_id, conversation_id):
        return
    chat = await unwatched_chat(user_id, conversation_id)
    if chat is not None:
        # A reply in that chat answers it (question_reply.answer_from_bot_reply).
        await wait_repository.address(asked.id, reply_to=bot_chat_address(chat.source, user_id))
    await notification_service.notify(
        NotificationRequest(
            id=notification_id(user_id, "question", conversation_id, asked_by),
            user_id=user_id,
            source=NotificationSourceEnum.AI_AGENT,
            channels=waiting_channels(chat),
            content=NotificationContent(title=QUESTION_TITLE, body=question),
            details=QuestionNotification(
                kind=NotificationKind.QUESTION, conversation_id=conversation_id
            ),
            message=_asked_in(
                conversation_id,
                question if asked.number is None else f"{asked.number}. {question}",
                QUESTION_CHAT_LINK_LABEL,
                lead=QUESTION_REPLY_PROMPT if chat is not None else None,
            ),
        )
    )


def _asked_in(
    conversation_id: str, question: str, link_label: str, *, lead: str | None = None
) -> str:
    """Word what waits as its question, how to answer it when there is a way, then a link to its chat."""
    link = f"[{link_label}]({FILE_LINKS.conversation_page(conversation_id)})"
    return "\n\n".join(part for part in (f"**{question}**", lead, link) if part)
