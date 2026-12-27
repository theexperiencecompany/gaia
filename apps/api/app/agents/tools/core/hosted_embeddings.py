"""LangChain-compatible embeddings backed by the hosted OpenAI-wire client.

Used for the catalog whenever hosted embeddings are enabled and configured (and
under GAIA_SIM_MODE, where the hosted client points at the scripted stub instead
of the local CPU model). Query embeddings share the in-flight/TTL cache in
app.embeddings.engine so memory recall, knowledge search and tool search for the
same user message make one OpenAI request.
"""

from typing import override

from langchain_core.embeddings import Embeddings

from app.config.settings import settings
from app.embeddings import engine, hosted


class HostedEmbeddings(Embeddings):
    """The catalog's embeddings through the hosted OpenAI client, async only."""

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
        if settings.deployment.hosted_embeddings:
            return await engine.embed_query(text)
        return await hosted.embed_query(text)
