"""The memory vector store: the SQL each operation sends and how it reads the rows back."""

from datetime import UTC, date, datetime
from unittest.mock import MagicMock
import uuid

import pytest
from sqlalchemy.sql import ClauseElement

from app.constants.memory import (
    EMBEDDING_MODELS,
    HNSW_EF_SEARCH,
    HNSW_ITERATIVE_SCAN,
    HOSTED_EMBEDDING_MODEL,
)
from app.db.vector import memory_vectors
from app.db.vector.memory_vectors import ChunkHit, ConversationChunk, EpisodeHit
from tests._harness.pg_session import compiled, executed, new_session, patched_session, rows, scalar

_SESSION = "app.db.vector.memory_vectors.memory_session"
USER = "user-1"
MODEL = HOSTED_EMBEDDING_MODEL.name
DIMS = EMBEDDING_MODELS[MODEL].dims
QUERY = [0.25] * DIMS
TOKENS = {
    "<vec>": "CAST(memory_embeddings.embedding AS VECTOR(" + str(DIMS) + "))",
    "<episode-vec>": "CAST(memory_episode_embeddings.embedding AS VECTOR(" + str(DIMS) + "))",
    "<chunk-vec>": "CAST(memory_conversation_chunks.embedding AS VECTOR(" + str(DIMS) + "))",
    "<live>": (
        "memories.is_latest IS true AND memories.is_forgotten IS false "
        "AND (memories.forget_after IS NULL OR memories.forget_after > %(forget_after_1)s)"
    ),
}


def _expanded(sql: str) -> str:
    for token, text in TOKENS.items():
        sql = sql.replace(token, text)
    return sql


def _sql(statement: ClauseElement) -> tuple[str, dict[str, object]]:
    sql, params = compiled(statement)
    return sql, {
        key: ("<now>" if isinstance(value, datetime) and value.tzinfo is UTC else value)
        for key, value in params.items()
    }


class TestUpsertMemories:
    async def test_nothing_to_store_opens_no_session(self) -> None:
        session = new_session()
        with patched_session(_SESSION, session) as factory:
            await memory_vectors.upsert_memories(USER, MODEL, [])

        factory.assert_not_called()

    async def test_each_vector_is_stored_under_its_memory_and_model_replacing_the_old_one(
        self,
    ) -> None:
        first, second = uuid.uuid4(), uuid.uuid4()
        session = new_session(MagicMock())
        with patched_session(_SESSION, session):
            await memory_vectors.upsert_memories(
                USER, MODEL, [(first, (1.0, 2.0)), (second, [3.0])]
            )

        (statement,) = executed(session)
        sql, params = _sql(statement)
        assert sql == (
            "INSERT INTO memory_embeddings "
            "(memory_id, model, user_id, embedding, created_at, updated_at) VALUES "
            "(%(memory_id_m0)s::UUID, %(model_m0)s, %(user_id_m0)s, %(embedding_m0)s, now(), now()), "
            "(%(memory_id_m1)s::UUID, %(model_m1)s, %(user_id_m1)s, %(embedding_m1)s, now(), now()) "
            "ON CONFLICT (memory_id, model) DO UPDATE SET embedding = excluded.embedding, "
            "updated_at = now()"
        )
        assert params == {
            "memory_id_m0": first,
            "model_m0": MODEL,
            "user_id_m0": USER,
            "embedding_m0": [1.0, 2.0],
            "memory_id_m1": second,
            "model_m1": MODEL,
            "user_id_m1": USER,
            "embedding_m1": [3.0],
        }
        session.commit.assert_awaited_once()


class TestNearestMemories:
    async def test_the_scan_is_tuned_then_scoped_to_the_users_live_memories(self) -> None:
        session = new_session(MagicMock(), rows())
        with patched_session(_SESSION, session):
            await memory_vectors.nearest_memories(USER, MODEL, QUERY, 3)

        tune, search = executed(session)
        tune_sql, tune_params = _sql(tune)
        assert tune_sql == (
            "SELECT set_config(%(set_config_2)s, %(set_config_3)s, %(set_config_4)s) "
            "AS set_config_1, set_config(%(set_config_6)s, %(set_config_7)s, %(set_config_8)s) "
            "AS set_config_5"
        )
        assert tune_params == {
            "set_config_2": "hnsw.ef_search",
            "set_config_3": str(HNSW_EF_SEARCH),
            "set_config_4": True,
            "set_config_6": "hnsw.iterative_scan",
            "set_config_7": HNSW_ITERATIVE_SCAN,
            "set_config_8": True,
        }
        sql, params = _sql(search)
        assert sql == _expanded(
            "SELECT memory_embeddings.memory_id, %(param_1)s - (<vec> <=> %(param_2)s) "
            "AS similarity FROM memory_embeddings JOIN memories "
            "ON memories.id = memory_embeddings.memory_id "
            "AND memories.user_id = memory_embeddings.user_id "
            "WHERE memory_embeddings.user_id = %(user_id_1)s "
            "AND memory_embeddings.model = %(model_1)s "
            "AND <live> ORDER BY <vec> <=> %(param_2)s LIMIT %(param_3)s"
        )
        assert params == {
            "param_1": 1,
            "param_2": QUERY,
            "user_id_1": USER,
            "model_1": MODEL,
            "forget_after_1": "<now>",
            "param_3": 3,
        }

    async def test_a_similarity_floor_becomes_a_distance_ceiling(self) -> None:
        session = new_session(MagicMock(), rows())
        with patched_session(_SESSION, session):
            await memory_vectors.nearest_memories(USER, MODEL, QUERY, 3, min_similarity=0.75)

        sql, params = _sql(executed(session)[1])
        assert sql.endswith(
            _expanded(
                "AND (<vec> <=> %(param_2)s) <= %(param_3)s "
                "ORDER BY <vec> <=> %(param_2)s LIMIT %(param_4)s"
            )
        )
        assert params["param_3"] == 0.25
        assert params["param_4"] == 3

    async def test_hits_come_back_as_string_ids_best_first(self) -> None:
        low, high = uuid.UUID(int=2), uuid.UUID(int=1)
        session = new_session(MagicMock(), rows((low, 0.4), (high, 0.9)))
        with patched_session(_SESSION, session):
            hits = await memory_vectors.nearest_memories(USER, MODEL, QUERY, 2)

        assert hits == [(str(high), 0.9), (str(low), 0.4)]


class TestHasMemories:
    @pytest.mark.parametrize("found", [True, False])
    async def test_asks_whether_the_user_has_a_live_vector_under_the_model(
        self, found: bool
    ) -> None:
        session = new_session(scalar(found))
        with patched_session(_SESSION, session):
            assert await memory_vectors.has_memories(USER, MODEL) is found

        sql, params = _sql(executed(session)[0])
        assert sql == _expanded(
            "SELECT EXISTS (SELECT * FROM memory_embeddings, memories "
            "WHERE memory_embeddings.user_id = %(user_id_1)s "
            "AND memory_embeddings.model = %(model_1)s "
            "AND memories.id = memory_embeddings.memory_id AND <live>) AS anon_1"
        )
        assert params == {"user_id_1": USER, "model_1": MODEL, "forget_after_1": "<now>"}


class TestUpsertEpisode:
    DAY = date(2026, 12, 1)

    async def test_a_day_with_no_journal_page_stores_nothing(self) -> None:
        session = new_session(scalar(None))
        with patched_session(_SESSION, session):
            await memory_vectors.upsert_episode(USER, self.DAY, MODEL, [0.5])

        assert len(executed(session)) == 1
        session.commit.assert_not_awaited()

    async def test_the_summary_vector_is_stored_against_the_days_episode(self) -> None:
        episode_id = uuid.uuid4()
        session = new_session(scalar(episode_id), MagicMock())
        with patched_session(_SESSION, session):
            await memory_vectors.upsert_episode(USER, self.DAY, MODEL, (0.5, 0.25))

        lookup, insert = executed(session)
        lookup_sql, lookup_params = _sql(lookup)
        assert lookup_sql == (
            "SELECT memory_episodes.id FROM memory_episodes "
            "WHERE memory_episodes.user_id = %(user_id_1)s AND memory_episodes.date = %(date_1)s"
        )
        assert lookup_params == {"user_id_1": USER, "date_1": self.DAY}
        insert_sql, insert_params = _sql(insert)
        assert insert_sql == (
            "INSERT INTO memory_episode_embeddings "
            "(episode_id, model, user_id, embedding, created_at) "
            "VALUES (%(episode_id)s::UUID, %(model)s, %(user_id)s, %(embedding)s, now()) "
            "ON CONFLICT (episode_id, model) DO UPDATE SET embedding = excluded.embedding"
        )
        assert insert_params == {
            "episode_id": episode_id,
            "model": MODEL,
            "user_id": USER,
            "embedding": [0.5, 0.25],
        }
        session.commit.assert_awaited_once()


class TestNearestEpisodes:
    async def test_searches_the_users_summarized_days_under_the_model(self) -> None:
        session = new_session(rows())
        with patched_session(_SESSION, session):
            await memory_vectors.nearest_episodes(USER, MODEL, QUERY, 4)

        sql, params = _sql(executed(session)[0])
        assert sql == _expanded(
            "SELECT memory_episodes.date, memory_episodes.summary, "
            "%(param_1)s - (<episode-vec> <=> %(param_2)s) "
            "AS similarity FROM memory_episode_embeddings JOIN memory_episodes "
            "ON memory_episodes.id = memory_episode_embeddings.episode_id "
            "AND memory_episodes.user_id = memory_episode_embeddings.user_id "
            "WHERE memory_episode_embeddings.user_id = %(user_id_1)s "
            "AND memory_episode_embeddings.model = %(model_1)s "
            "AND memory_episodes.summary IS NOT NULL ORDER BY similarity DESC LIMIT %(param_3)s"
        )
        assert params == {
            "param_1": 1,
            "param_2": QUERY,
            "user_id_1": USER,
            "model_1": MODEL,
            "param_3": 4,
        }

    async def test_rows_become_hits_and_a_missing_summary_reads_empty(self) -> None:
        day = date(2026, 12, 1)
        session = new_session(rows((day, "ran a 10k", 0.8), (day, None, 0.1)))
        with patched_session(_SESSION, session):
            hits = await memory_vectors.nearest_episodes(USER, MODEL, QUERY, 2)

        assert hits == [EpisodeHit(day, "ran a 10k", 0.8), EpisodeHit(day, "", 0.1)]


class TestUpsertConversationChunks:
    async def test_nothing_to_store_opens_no_session(self) -> None:
        session = new_session()
        with patched_session(_SESSION, session) as factory:
            await memory_vectors.upsert_conversation_chunks(USER, MODEL, [])

        factory.assert_not_called()

    async def test_chunks_are_stored_whole_and_a_re_sent_one_replaces_its_text_and_vector(
        self,
    ) -> None:
        day = date(2026, 12, 1)
        chunks = [
            ConversationChunk("c0", "conv-1", day, "user: hi", (0.5,)),
            ConversationChunk("c1", "conv-1", day, "user: bye", [0.25]),
        ]
        session = new_session(MagicMock())
        with patched_session(_SESSION, session):
            await memory_vectors.upsert_conversation_chunks(USER, MODEL, chunks)

        (statement,) = executed(session)
        sql, params = _sql(statement)
        assert sql == (
            "INSERT INTO memory_conversation_chunks "
            "(id, model, user_id, source_id, date, content, embedding, created_at) VALUES "
            "(%(id_m0)s, %(model_m0)s, %(user_id_m0)s, %(source_id_m0)s, %(date_m0)s, "
            "%(content_m0)s, %(embedding_m0)s, now()), "
            "(%(id_m1)s, %(model_m1)s, %(user_id_m1)s, %(source_id_m1)s, %(date_m1)s, "
            "%(content_m1)s, %(embedding_m1)s, now()) "
            "ON CONFLICT (id, model) DO UPDATE SET content = excluded.content, "
            "embedding = excluded.embedding"
        )
        assert params == {
            "id_m0": "c0",
            "model_m0": MODEL,
            "user_id_m0": USER,
            "source_id_m0": "conv-1",
            "date_m0": day,
            "content_m0": "user: hi",
            "embedding_m0": [0.5],
            "id_m1": "c1",
            "model_m1": MODEL,
            "user_id_m1": USER,
            "source_id_m1": "conv-1",
            "date_m1": day,
            "content_m1": "user: bye",
            "embedding_m1": [0.25],
        }
        session.commit.assert_awaited_once()


class TestNearestConversationChunks:
    async def test_searches_the_users_chunks_under_the_model(self) -> None:
        session = new_session(rows())
        with patched_session(_SESSION, session):
            await memory_vectors.nearest_conversation_chunks(USER, MODEL, QUERY, 5)

        sql, params = _sql(executed(session)[0])
        assert sql == _expanded(
            "SELECT memory_conversation_chunks.date, memory_conversation_chunks.content, "
            "%(param_1)s - (<chunk-vec> <=> %(param_2)s) AS similarity FROM memory_conversation_chunks "
            "WHERE memory_conversation_chunks.user_id = %(user_id_1)s "
            "AND memory_conversation_chunks.model = %(model_1)s "
            "ORDER BY similarity DESC LIMIT %(param_3)s"
        )
        assert params == {
            "param_1": 1,
            "param_2": QUERY,
            "user_id_1": USER,
            "model_1": MODEL,
            "param_3": 5,
        }

    async def test_rows_become_hits(self) -> None:
        day = date(2026, 12, 1)
        session = new_session(rows((day, "user: hi", 0.7)))
        with patched_session(_SESSION, session):
            hits = await memory_vectors.nearest_conversation_chunks(USER, MODEL, QUERY, 1)

        assert hits == [ChunkHit(day, "user: hi", 0.7)]


class TestDeletes:
    async def test_one_conversations_chunks_go_under_every_model(self) -> None:
        session = new_session(MagicMock())
        with patched_session(_SESSION, session):
            await memory_vectors.delete_conversation_chunks(USER, "conv-1")

        sql, params = _sql(executed(session)[0])
        assert sql == (
            "DELETE FROM memory_conversation_chunks "
            "WHERE memory_conversation_chunks.user_id = %(user_id_1)s "
            "AND memory_conversation_chunks.source_id = %(source_id_1)s"
        )
        assert params == {"user_id_1": USER, "source_id_1": "conv-1"}
        session.commit.assert_awaited_once()

    async def test_a_user_loses_every_kind_of_vector_in_one_commit(self) -> None:
        session = new_session(MagicMock(), MagicMock(), MagicMock())
        with patched_session(_SESSION, session):
            await memory_vectors.delete_user(USER)

        assert [_sql(statement)[0] for statement in executed(session)] == [
            "DELETE FROM memory_embeddings WHERE memory_embeddings.user_id = %(user_id_1)s",
            "DELETE FROM memory_episode_embeddings "
            "WHERE memory_episode_embeddings.user_id = %(user_id_1)s",
            "DELETE FROM memory_conversation_chunks "
            "WHERE memory_conversation_chunks.user_id = %(user_id_1)s",
        ]
        assert {_sql(statement)[1]["user_id_1"] for statement in executed(session)} == {USER}
        session.commit.assert_awaited_once()
