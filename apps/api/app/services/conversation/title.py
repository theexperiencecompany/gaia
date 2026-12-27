"""A new conversation's title, generated from its first message by the chat path's own generator."""

import re

from app.models.conversation_log_models import UserMessage
from app.models.user_models import AuthenticatedUser
from app.services.conversation.chat_utils import generate_and_update_description
from app.services.conversation.runtime import runtime_ports
from app.services.conversation_service import update_conversation_description
from shared.py.analytics.catalog.attribution import Actor
from shared.py.analytics.context import analytics_context, current_analytics_context
from shared.py.conversation_wire import ConversationUpdatedFrame

_SHORT_TITLE_MAX_INPUT = 65
_SHORT_TITLE_MAX_LEN = 45
_TITLE_LEAD_IN_RE = re.compile(
    r"^(?:hey\s+gaia[,!\s]+|hi\s+gaia[,!\s]+|please\s+|can\s+you\s+(?:please\s+)?|"
    r"could\s+you\s+(?:please\s+)?|would\s+you\s+(?:please\s+)?)+",
    re.IGNORECASE,
)


def _heuristic_short_title(text: str) -> str | None:
    """Build a crisp title for short single-line prompts without spending an uncached LLM call."""
    raw = text.strip()
    if not raw or "\n" in raw or len(raw) > _SHORT_TITLE_MAX_INPUT:
        return None
    cleaned = _TITLE_LEAD_IN_RE.sub("", raw).strip(" \t?!.,;:")
    if len(cleaned) < 4:
        return None
    if len(cleaned) > _SHORT_TITLE_MAX_LEN:
        cleaned = cleaned[:_SHORT_TITLE_MAX_LEN].rsplit(" ", 1)[0].rstrip(" ,;:")
    if not cleaned:
        return None
    return cleaned[0].upper() + cleaned[1:]


async def title_conversation(
    conversation_id: str, user: AuthenticatedUser, first: UserMessage
) -> None:
    """Title the conversation from its first message, then tell its open clients."""
    if (
        first.selected_tool is None
        and first.selected_workflow is None
        and (fast_title := _heuristic_short_title(first.text)) is not None
    ):
        await update_conversation_description(conversation_id, fast_title, user)
        description = fast_title
    else:
        # The title is the agent's work, not the user's.
        with analytics_context(current_analytics_context().acting_as(Actor.AGENT)):
            description = await generate_and_update_description(
                conversation_id,
                {"role": "user", "content": first.text},
                user,
                first.selected_tool,
                first.selected_workflow,
            )
    await runtime_ports().frames.publish(
        conversation_id, ConversationUpdatedFrame(description=description)
    )
