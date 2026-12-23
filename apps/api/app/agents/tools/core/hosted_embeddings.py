"""LangChain-compatible embeddings backed by the hosted OpenAI-wire client.

Under GAIA_SIM_MODE that client points at the scripted stub, so the catalog
embeds there like every other model call instead of on the local CPU model.
"""

from typing import override

from langchain_core.embeddings import Embeddings

from app.embeddings import hosted


class HostedEmbeddings(Embeddings):
    """The catalog's embeddings through app.embeddings.hosted, async only."""

    @override
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError("the hosted client is async; use aembed_documents")

    @override
    def embed_query(self, text: str) -> list[float]:
        raise NotImplementedError("the hosted client is async; use aembed_query")

    @override
    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        return await hosted.embed_documents(texts)

    @override
    async def aembed_query(self, text: str) -> list[float]:
        return await hosted.embed_query(text)
