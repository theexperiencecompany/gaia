"""The browser step a chat's user is asked to finish, as the turn answering their message reads it.

Comms is the one reader of what the user says to a paused browser step: its
turn context says what waits (context/live_work.py) and its tools act on it
(tools/browser_chat_tools.py). The step is found from the turn itself, never
from an id the model wrote.
"""

from dataclasses import dataclass

from app.constants.browser import HandoffStatus
from app.constants.chat import ConversationSource
from app.constants.log_tags import LogTag
from app.models.agent_models import AgentConfigurable
from app.services.browser.handoff import (
    get_handoff,
    get_pending_handoff_for_reply,
    reply_address,
)
from shared.py.wide_events import log


@dataclass(frozen=True)
class ChatTurn:
    """The user's own message being answered, in the chat it arrived in."""

    conversation_id: str
    user_id: str
    source: ConversationSource | None

    @property
    def reply_address(self) -> str:
        """Where a reply to this user's paused step arrives (handoff.reply_address)."""
        return reply_address(self.conversation_id, self.user_id, self.source)


@dataclass(frozen=True)
class PausedStep:
    """A browser step the executor is waiting for the user to finish in the live view."""

    handoff_id: str
    reason: str


def user_message_turn(configurable: AgentConfigurable) -> ChatTurn | None:
    """Return the turn when it answers the user's own message; None for a background run.

    A background run has nobody typing, so it may not read the user's word into their browser step.
    """
    conversation_id = configurable.get("thread_id")
    user_id = configurable.get("user_id")
    if configurable.get("execution_mode") == "background" or not conversation_id or not user_id:
        return None
    return ChatTurn(
        conversation_id=conversation_id,
        user_id=user_id,
        source=ConversationSource.coerce(configurable.get("conversation_source")),
    )


async def paused_step(turn: ChatTurn) -> PausedStep | None:
    """Return the user's step a reply in this chat answers; None when no browser waits on one."""
    handoff_id = await get_pending_handoff_for_reply(turn.reply_address)
    if not handoff_id:
        return None
    record = await get_handoff(handoff_id)
    if record is None or record.status is not HandoffStatus.PENDING:
        return None
    if record.user_id != turn.user_id:
        log.warning(
            f"{LogTag.BROWSER} Paused step ignored: the handoff belongs to another user",
            browser={"handoff_id": handoff_id},
            user_id=turn.user_id,
        )
        return None
    return PausedStep(handoff_id=handoff_id, reason=record.reason)
