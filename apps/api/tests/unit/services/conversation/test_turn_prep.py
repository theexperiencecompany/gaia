"""Turn prep: the work a turn starts at request arrival so it overlaps ingress."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from app.agents.tools.core import store as store_module
from app.agents.tools.core.hosted_embeddings import HostedEmbeddings
from app.config.settings import settings
from app.constants.catalog import CATALOG_EMBEDDINGS_PROVIDER
from app.core.lazy_loader import providers
from app.embeddings import engine, hosted
from app.services.conversation import turn_prep


def test_prep_starts_the_memory_and_catalog_query_embeddings() -> None:
    with (
        patch.object(turn_prep, "start_query_embedding") as memory_embed,
        patch.object(turn_prep, "start_catalog_query_embedding") as catalog_embed,
    ):
        turn_prep.start_turn_prep("who am I dating")

    memory_embed.assert_called_once_with("who am I dating")
    catalog_embed.assert_called_once_with("who am I dating")


async def test_prep_shares_one_hosted_embedding_across_memory_and_catalog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(hosted, "configured", lambda: True)
    embed_query = AsyncMock(return_value=[0.1, 0.2])
    monkeypatch.setattr(hosted, "embed_query", embed_query)
    hosted_embeddings = HostedEmbeddings()
    monkeypatch.setattr(
        providers, "is_initialized", lambda name: name == CATALOG_EMBEDDINGS_PROVIDER
    )
    monkeypatch.setattr(providers, "get", lambda _name: hosted_embeddings)
    store_module._catalog_queries.clear()

    turn_prep.start_turn_prep("how does GAIA memory work?")
    memory_vec, catalog_vec = await asyncio.gather(
        engine.embed_query("how does GAIA memory work?", interactive=True),
        hosted_embeddings.aembed_query("how does GAIA memory work?"),
    )

    assert memory_vec == catalog_vec == [0.1, 0.2]
    embed_query.assert_awaited_once_with("how does GAIA memory work?")
    assert store_module._catalog_queries == {}
