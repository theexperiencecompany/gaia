"""Turn prep: work a chat turn starts the moment its caller is known.

Every chat endpoint calls start_turn_prep before its own lookups, so anything
here runs alongside ingress instead of after it. It must not block: each step
only starts background work that a later stage of the turn picks up.
"""

from app.agents.tools.core.store import start_catalog_query_embedding
from app.embeddings.engine import start_query_embedding


def start_turn_prep(message: str) -> None:
    """Start the turn's background prep: memory and catalog query embeddings.

    When HostedEmbeddings is active, start_query_embedding warms the shared hosted
    query task and start_catalog_query_embedding is a no-op.
    """
    start_query_embedding(message)
    start_catalog_query_embedding(message)
