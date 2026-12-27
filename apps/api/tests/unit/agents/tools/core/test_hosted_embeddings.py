"""HostedEmbeddings routes catalog documents to hosted.embed_documents and queries through the shared engine cache."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.agents.tools.core.hosted_embeddings import HostedEmbeddings
from app.config.settings import settings
from app.embeddings import engine, hosted


async def test_hosted_catalog_embeddings_go_through_the_hosted_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ENV", "production")
    documents = AsyncMock(return_value=[[1.0], [2.0]])
    query = AsyncMock(return_value=[3.0])
    monkeypatch.setattr(hosted, "embed_documents", documents)
    monkeypatch.setattr(hosted, "embed_query", query)

    embeddings = HostedEmbeddings()

    assert await embeddings.aembed_documents(["a", "b"]) == [[1.0], [2.0]]
    assert await embeddings.aembed_query("find mail") == [3.0]
    documents.assert_awaited_once_with(["a", "b"])
    query.assert_awaited_once_with("find mail")


async def test_hosted_catalog_query_shares_one_openai_call_with_memory_recall(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(hosted, "configured", lambda: True)
    query = AsyncMock(return_value=[0.25, 0.75])
    monkeypatch.setattr(hosted, "embed_query", query)

    embeddings = HostedEmbeddings()
    engine.start_query_embedding("what did sarah say?")

    memory_vec, knowledge_vec, tool_vec = await asyncio.gather(
        engine.embed_query("what did sarah say?", interactive=True),
        embeddings.aembed_query("what did sarah say?"),
        embeddings.aembed_query("what did sarah say?"),
    )

    assert memory_vec == knowledge_vec == tool_vec == [0.25, 0.75]
    query.assert_awaited_once_with("what did sarah say?")


async def test_hosted_catalog_query_bypasses_local_model_under_selfhost_sim_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ENV", "selfhost")
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", True)
    query = AsyncMock(return_value=[0.5])
    monkeypatch.setattr(hosted, "embed_query", query)
    monkeypatch.setattr(
        engine,
        "embed_local_query_sync",
        lambda _text: pytest.fail("HostedEmbeddings must not fall back to the local CPU model"),
    )

    assert await HostedEmbeddings().aembed_query("sim query") == [0.5]
    query.assert_awaited_once_with("sim query")


def test_sync_methods_are_refused() -> None:
    embeddings = HostedEmbeddings()
    with pytest.raises(NotImplementedError):
        embeddings.embed_documents(["a"])
    with pytest.raises(NotImplementedError):
        embeddings.embed_query("a")
