"""Published integrations in Postgres: what is embedded, the rows written and removed, and the search."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from app.constants.memory import EMBEDDING_MODELS, HOSTED_EMBEDDING_MODEL
from app.db.vector import public_integration_store as store
from app.models.integration_models import PublicIntegrationSearchHit, StoredIntegrationTool
from tests._harness.pg_session import compiled, executed, new_session, patched_session, rows
from tests.helpers import captured_wide_event

_SESSION = "app.db.vector.public_integration_store.get_db_session"
MODEL = HOSTED_EMBEDDING_MODEL.name
DIMS = EMBEDDING_MODELS[MODEL].dims


@pytest.fixture(autouse=True)
def _hosted_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store, "active_model", lambda: HOSTED_EMBEDDING_MODEL)


class TestText:
    def test_an_integration_is_embedded_from_its_name_description_and_tools(self) -> None:
        tools = [
            StoredIntegrationTool(name="list", description="List items"),
            StoredIntegrationTool(name="get"),
        ]

        text = store.public_integration_text("Garden", "plants", tools)

        assert text == "Garden\nplants\nlist: List items get: "

    def test_an_integration_with_no_tools_ends_after_its_description(self) -> None:
        assert store.public_integration_text("Garden", "plants", []) == "Garden\nplants\n"


class TestUpsert:
    async def test_nothing_to_store_opens_no_session(self) -> None:
        session = new_session()
        with patched_session(_SESSION, session) as factory:
            await store.upsert_public_integrations([], [])

        factory.assert_not_called()

    async def test_each_integration_gets_one_row_under_the_active_model_replacing_the_old(
        self,
    ) -> None:
        session = new_session(MagicMock())
        with patched_session(_SESSION, session):
            await store.upsert_public_integrations(["a", "b"], [(1.0, 2.0), [3.0]])

        (statement,) = executed(session)
        sql, params = compiled(statement)
        assert sql == (
            "INSERT INTO public_integration_embeddings "
            "(integration_id, model, embedding, updated_at) VALUES "
            "(%(integration_id_m0)s, %(model_m0)s, %(embedding_m0)s, now()), "
            "(%(integration_id_m1)s, %(model_m1)s, %(embedding_m1)s, now()) "
            "ON CONFLICT (integration_id, model) DO UPDATE SET "
            "embedding = excluded.embedding, updated_at = now()"
        )
        assert params == {
            "integration_id_m0": "a",
            "model_m0": MODEL,
            "embedding_m0": [1.0, 2.0],
            "integration_id_m1": "b",
            "model_m1": MODEL,
            "embedding_m1": [3.0],
        }
        session.commit.assert_awaited_once()

    async def test_a_vector_short_refuses_before_any_write(self) -> None:
        session = new_session()
        with patched_session(_SESSION, session), pytest.raises(ValueError, match="zip"):
            await store.upsert_public_integrations(["a", "b"], [[1.0]])

        session.commit.assert_not_awaited()


class TestIndex:
    async def test_the_integration_is_embedded_as_one_text_and_upserted(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        embed = AsyncMock(return_value=[[0.5]])
        upsert = AsyncMock()
        monkeypatch.setattr(store, "embed_batch", embed)
        monkeypatch.setattr(store, "upsert_public_integrations", upsert)
        tools = [StoredIntegrationTool(name="list", description="List items")]

        await store.index_public_integration("garden", "Garden", "plants", tools)

        embed.assert_awaited_once_with(["Garden\nplants\nlist: List items"])
        upsert.assert_awaited_once_with(["garden"], [[0.5]])

    @pytest.mark.parametrize("failing", ["embed_batch", "upsert_public_integrations"])
    async def test_a_failure_is_logged_and_raised_so_a_publish_never_misses_the_marketplace(
        self, failing: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(store, "embed_batch", AsyncMock(return_value=[[0.5]]))
        monkeypatch.setattr(store, "upsert_public_integrations", AsyncMock())
        monkeypatch.setattr(store, failing, AsyncMock(side_effect=RuntimeError("down")))

        async with captured_wide_event() as event:
            with pytest.raises(RuntimeError, match="down"):
                await store.index_public_integration("garden", "Garden", "plants", [])

        (error,) = event["errors"]
        assert error["integration_id"] == "garden"
        assert error["error"] == "down"
        assert error["error_type"] == "RuntimeError"


class TestRemove:
    async def test_every_model_row_of_the_integration_is_deleted(self) -> None:
        session = new_session(MagicMock())
        with patched_session(_SESSION, session):
            await store.remove_public_integration("garden")

        sql, params = compiled(executed(session)[0])
        assert sql == (
            "DELETE FROM public_integration_embeddings "
            "WHERE public_integration_embeddings.integration_id = %(integration_id_1)s"
        )
        assert params == {"integration_id_1": "garden"}
        session.commit.assert_awaited_once()

    async def test_a_failed_delete_is_logged_not_raised(self) -> None:
        session = new_session()
        session.execute.side_effect = RuntimeError("pg down")

        async with captured_wide_event() as event:
            with patched_session(_SESSION, session):
                await store.remove_public_integration("garden")

        (error,) = event["errors"]
        assert error["integration_id"] == "garden"
        assert error["error"] == "pg down"
        assert error["error_type"] == "RuntimeError"
        session.commit.assert_not_awaited()


class TestSearch:
    async def test_the_query_is_embedded_and_matched_against_the_active_models_rows(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        embed = AsyncMock(return_value=[0.5] * DIMS)
        monkeypatch.setattr(store, "embed_query", embed)
        session = new_session(rows())

        with patched_session(_SESSION, session):
            await store.search_public_integrations("garden tools", limit=7)

        embed.assert_awaited_once_with("garden tools")
        sql, params = compiled(executed(session)[0])
        assert sql == (
            "SELECT public_integration_embeddings.integration_id, "
            "%(param_1)s - (public_integration_embeddings.embedding <=> %(embedding_1)s) "
            "AS similarity FROM public_integration_embeddings "
            "WHERE public_integration_embeddings.model = %(model_1)s "
            "ORDER BY similarity DESC LIMIT %(param_2)s"
        )
        assert params == {"param_1": 1, "embedding_1": [0.5] * DIMS, "model_1": MODEL, "param_2": 7}

    async def test_the_default_limit_is_twenty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(store, "embed_query", AsyncMock(return_value=[0.5]))
        session = new_session(rows())

        with patched_session(_SESSION, session):
            await store.search_public_integrations("garden")

        assert compiled(executed(session)[0])[1]["param_2"] == 20

    async def test_rows_become_hits_carrying_their_similarity(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(store, "embed_query", AsyncMock(return_value=[0.5]))
        session = new_session(rows(("garden", 0.9), ("invoice", 0.4)))

        async with captured_wide_event() as event:
            with patched_session(_SESSION, session):
                hits = await store.search_public_integrations("garden")

        assert hits == [
            PublicIntegrationSearchHit(integration_id="garden", relevance_score=0.9),
            PublicIntegrationSearchHit(integration_id="invoice", relevance_score=0.4),
        ]
        assert event["vector"]["result_count"] == 2
