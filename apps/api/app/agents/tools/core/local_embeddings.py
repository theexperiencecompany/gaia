"""LangChain-compatible embeddings backed by the LOCAL fastembed model.

Self-host instances may have no Google key at all; tool/trigger semantic
search still needs an embedder. This wraps the local memory model in the
minimal Embeddings interface the catalog store expects.
"""

from typing import override

from langchain_core.embeddings import Embeddings

from app.embeddings.local import embed_local_query_sync, embed_local_sync


class FastEmbedEmbeddings(Embeddings):
    """Local, keyless embeddings matching the self-host memory model."""

    @override
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return embed_local_sync(texts)

    @override
    def embed_query(self, text: str) -> list[float]:
        return embed_local_query_sync(text)
