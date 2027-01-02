"""Turn prep: work a chat turn starts the moment its caller is known.

Every chat endpoint calls start_turn_prep before its own lookups, so anything
here runs alongside ingress instead of after it. It must not block: each step
only starts background work that a later stage of the turn picks up.
"""

from app.db.vector.knowledge_catalog import start_knowledge_search
from app.embeddings.engine import start_query_embedding
from app.utils.background_tasks import spawn_background_task


def start_turn_prep(message: str) -> None:
    """Start the turn's background prep: the embeddings its memory and knowledge searches wait for."""
    start_query_embedding(message)
    spawn_background_task(start_knowledge_search(message))
