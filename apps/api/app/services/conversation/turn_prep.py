"""Turn prep: work a chat turn starts the moment its caller is known.

Every chat endpoint calls start_turn_prep before its own lookups, so anything
here runs alongside ingress instead of after it. It must not block: each step
only starts background work that a later stage of the turn picks up.
"""

from app.agents.context.fetchers import (
    cached_user_has_live_memories_hint,
    is_trivial_ack,
    needs_gaia_knowledge,
)
from app.agents.tools.core.store import start_catalog_query_embedding
from app.db.vector import memory_chats
from app.embeddings.engine import active_model, start_query_embedding


def start_turn_prep(
    message: str,
    *,
    user_id: str | None = None,
    conversation_id: str | None = None,
) -> None:
    """Start memory and catalog query embeddings unless hints or ack gating show zero consumers.

    When HostedEmbeddings is active, start_query_embedding warms the shared hosted
    query task and start_catalog_query_embedding is a no-op.
    """
    if is_trivial_ack(message):
        return
    if user_id is not None and not needs_gaia_knowledge(message):
        has_memories = cached_user_has_live_memories_hint(user_id)
        has_passages = memory_chats.cached_has_passages_hint(
            user_id, active_model().name, exclude_conversation_id=conversation_id
        )
        if has_memories is False and has_passages is False:
            return
    start_query_embedding(message)
    start_catalog_query_embedding(message)
