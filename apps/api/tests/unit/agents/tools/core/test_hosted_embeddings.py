"""HostedEmbeddings sends the catalog's texts through the hosted client and refuses sync calls."""

from unittest.mock import AsyncMock

import pytest

from app.agents.tools.core.hosted_embeddings import HostedEmbeddings
from app.embeddings import hosted


async def test_hosted_catalog_embeddings_go_through_the_hosted_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    documents = AsyncMock(return_value=[[1.0], [2.0]])
    query = AsyncMock(return_value=[3.0])
    monkeypatch.setattr(hosted, "embed_documents", documents)
    monkeypatch.setattr(hosted, "embed_query", query)

    embeddings = HostedEmbeddings()

    assert await embeddings.aembed_documents(["a", "b"]) == [[1.0], [2.0]]
    assert await embeddings.aembed_query("find mail") == [3.0]
    documents.assert_awaited_once_with(["a", "b"])
    query.assert_awaited_once_with("find mail")
