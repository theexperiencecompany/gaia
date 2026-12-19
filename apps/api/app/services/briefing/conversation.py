"""GAIA's in-app delivery of a brief into the user's Briefings conversation: its notice, edition attached."""

from datetime import UTC, datetime

from app.models.brief_view_models import BriefCard
from app.models.chat_models import SystemPurpose
from app.models.conversation_log_models import Notice
from app.models.tool_card_registry import tool_card_data
from app.services.conversation.log import accept
from app.services.conversation.runtime import runtime_ports
from app.services.conversation_service import get_or_create_system_conversation
from shared.py.conversation_wire import ToolDataEntry

BRIEFING_CONVERSATION_TITLE = "Briefings"
BRIEFING_TOOL_NAME = "briefing_data"


async def post_brief_message(
    user_id: str, briefing_id: str, text: str, card: BriefCard | None
) -> None:
    """Log the brief as a Notice in the Briefings conversation, keyed by the brief so a retried delivery logs it once.

    A quiet day's note has no edition, so it is the text alone.
    """
    tool_data = (
        (
            ToolDataEntry(
                tool_name=BRIEFING_TOOL_NAME,
                data=tool_card_data(BRIEFING_TOOL_NAME, card),
                timestamp=datetime.now(UTC).isoformat(),
            ),
        )
        if card is not None
        else ()
    )
    notice = Notice(
        id=f"brief:{briefing_id}",
        text=text,
        origin=f"brief {briefing_id}",
        tool_data=tool_data,
    )
    conversation_id = await get_or_create_system_conversation(
        user_id, BRIEFING_CONVERSATION_TITLE, SystemPurpose.BRIEFING
    )
    await accept(runtime_ports(), conversation_id, user_id, notice)
