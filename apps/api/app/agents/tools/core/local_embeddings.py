"""LangChain-compatible embeddings backed by the LOCAL fastembed model.

Self-host instances may have no Google key at all; tool/trigger semantic
search still needs an embedder. This wraps the local memory model in the
minimal Embeddings interface Chroma's index expects, and carries its vector
size for collection creation.
"""

from langchain_core.embeddings import Embeddings

from app.constants.memory import LOCAL_EMBEDDING_MODEL
from app.embeddings.engine import embed_local_query_sync, embed_local_sync


class FastEmbedEmbeddings(Embeddings):
    """Local, keyless embeddings matching the self-host memory model."""

    embedding_dims = LOCAL_EMBEDDING_MODEL.dims

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return embed_local_sync(texts)

    def embed_query(self, text: str) -> list[float]:
        return embed_local_query_sync(text)
