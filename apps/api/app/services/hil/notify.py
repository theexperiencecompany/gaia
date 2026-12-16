"""Wake a user who is not watching when an approval or a question is waiting.

The approval's entry in the conversation log is its record: open clients render
it off the events stream and a bot's conversation follower asks about it. The
phone is woken by a push. An approval asked in GAIA's own work (a todo's or a
workflow's chat) has no follower, so it also goes to the chat app that work's
results go to, with a link to that chat. A run's question takes the same path,
answered by a reply there, and only from GAIA's own work: in a chat someone
follows, the reply that asks it is already in front of them. GAIA writes each message from the facts (tell.py);
one tell keyed by what waits, so a replayed gate or ask call tells once.
"""

from app.constants.chat import CONVERSATION_PATH
from app.constants.notifications import LinkPurpose, NotificationKind
from app.db.repositories.waits import wait_repository
from app.models.notification.details_models import ApprovalNotification, QuestionNotification
from app.models.notification.notification_models import NotificationSourceEnum, notification_id
from app.models.tell_models import ApprovalAsk, AskedWhere, QuestionAsk, Tell, TellLink
from app.models.wait_models import WaitDocument
from app.services.conversation.tell_queue import tell_user
from app.services.delivery.chat_channel import ChatChannel, bot_chat_address
from app.services.delivery.unwatched import is_unwatched, unwatched_chat, waiting_channels
from app.services.hil.utils import GatedApproval


async def notify_approval_pending(approval: GatedApproval) -> None:
    """Tell the user's phones about the pending approval, and their chat app when no bot follows its chat."""
    chat = await unwatched_chat(approval.user_id, approval.conversation_id)
    description = approval.description
    await tell_user(
        Tell(
            id=notification_id(approval.user_id, "approval", approval.approval_id),
            user_id=approval.user_id,
            conversation_id=approval.conversation_id,
            facts=(
                ApprovalAsk(
                    action=description.headline,
                    details=tuple(description.details),
                    changes=tuple(description.changes),
                    integration=approval.integration_name,
                    answered=AskedWhere.IN_GAIA,
                ),
            ),
            links=_chat_link(approval.conversation_id, chat),
            source=NotificationSourceEnum.APPROVAL,
            channels=tuple(waiting_channels(chat)),
            details=ApprovalNotification(
                kind=NotificationKind.APPROVAL,
                conversation_id=approval.conversation_id,
                approval_id=approval.approval_id,
            ),
        )
    )


async def notify_question_pending(asked: WaitDocument, asked_by: str) -> None:
    """Tell the user's chat app a question GAIA's own work asked, answerable there, or the app."""
    user_id, conversation_id, question = asked.user_id, asked.subject_id, asked.subject_name
    if not await is_unwatched(user_id, conversation_id):
        return
    chat = await unwatched_chat(user_id, conversation_id)
    if chat is not None:
        # A reply in that chat answers it: it is one of that chat's open items (open_items.py).
        await wait_repository.address(asked.id, reply_to=bot_chat_address(chat.source, user_id))
    await tell_user(
        Tell(
            id=notification_id(user_id, "question", conversation_id, asked_by),
            user_id=user_id,
            conversation_id=conversation_id,
            facts=(
                QuestionAsk(
                    question=question,
                    answered=AskedWhere.IN_GAIA if chat is None else AskedWhere.REPLY_HERE,
                ),
            ),
            # A reply in the chat app answers it, and a push opens the app: no link to carry.
            source=NotificationSourceEnum.AI_AGENT,
            channels=tuple(waiting_channels(chat)),
            details=QuestionNotification(
                kind=NotificationKind.QUESTION, conversation_id=conversation_id
            ),
        )
    )


def _chat_link(conversation_id: str, chat: ChatChannel | None) -> tuple[TellLink, ...]:
    """Link the chat an approval waits in, for a message a chat app shows; a push opens the app itself."""
    if chat is None:
        return ()
    return (
        TellLink(
            purpose=LinkPurpose.ANSWER_IN_CHAT,
            url=CONVERSATION_PATH.format(conversation_id=conversation_id),
        ),
    )
