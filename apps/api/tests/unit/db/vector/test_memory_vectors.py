"""The memory vector store: the SQL each operation sends and how it reads the rows back."""

from datetime import UTC, date, datetime
from unittest.mock import MagicMock
import uuid

from sqlalchemy.sql import ClauseElement

from app.constants.memory import (
    EMBEDDING_MODELS,
    HOSTED_EMBEDDING_MODEL,
    PASSAGE_VECTOR_DIMS,
    RESCORE_CANDIDATES_MIN,
)
from app.db.memory_scope import RecallScope, TimeWindow
from app.db.tables.memory import MemoryRecord
from app.db.vector import memory_vectors
from app.db.vector.memory_vectors import EpisodeHit
from tests._harness.pg_session import compiled, executed, new_session, patched_session, rows, scalar

_SESSION = "app.db.vector.memory_vectors.memory_session"
USER = "user-1"
MODEL = HOSTED_EMBEDDING_MODEL.name
DIMS = EMBEDDING_MODELS[MODEL].dims
QUERY = [0.25] * DIMS
TOKENS = {
    "<vec>": "CAST(memory_embeddings.embedding AS VECTOR(" + str(DIMS) + "))",
    "<episode-vec>": "CAST(memory_episode_embeddings.embedding AS VECTOR(" + str(DIMS) + "))",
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
            "(memory_id, model, user_id, embedding, embedding_short) VALUES "
            "(%(memory_id_m0)s::UUID, %(model_m0)s, %(user_id_m0)s, %(embedding_m0)s, "
            "%(embedding_short_m0)s), "
            "(%(memory_id_m1)s::UUID, %(model_m1)s, %(user_id_m1)s, %(embedding_m1)s, "
            "%(embedding_short_m1)s) "
            "ON CONFLICT (memory_id, model) DO UPDATE SET embedding = excluded.embedding, "
            "embedding_short = excluded.embedding_short"
        )
        assert params == {
            "memory_id_m0": first,
            "model_m0": MODEL,
            "user_id_m0": USER,
            "embedding_m0": [1.0, 2.0],
            "embedding_short_m0": [1.0, 2.0],
            "memory_id_m1": second,
            "model_m1": MODEL,
            "user_id_m1": USER,
            "embedding_m1": [3.0],
            "embedding_short_m1": [3.0],
        }
        session.commit.assert_awaited_once()


class TestNearestMemories:
    async def test_the_users_live_memories_are_ranked_short_then_rescored_full(self) -> None:
        session = new_session(rows())
        with patched_session(_SESSION, session):
            await memory_vectors.nearest_memories(USER, MODEL, QUERY, 3)

        (search,) = executed(session)
        sql, params = _sql(search)
        shortlist = sql.split("IN (SELECT memory_embeddings.memory_id ")[1].rsplit(") AND ", 1)[0]
        assert _expanded("<vec>") not in shortlist
        assert sql.endswith(_expanded("ORDER BY <vec> <=> %(param_2)s LIMIT %(param_4)s"))
        assert (params["user_id_1"], params["model_1"], params["param_4"]) == (USER, MODEL, 3)
        assert QUERY in params.values()
        assert QUERY[:PASSAGE_VECTOR_DIMS] in params.values()
        assert RESCORE_CANDIDATES_MIN in params.values()

    async def test_hits_come_back_as_memories_with_their_similarity(self) -> None:
        high, low = MemoryRecord(content="high"), MemoryRecord(content="low")
        session = new_session(rows((high, 0.9), (low, 0.4)))
        with patched_session(_SESSION, session):
            hits = await memory_vectors.nearest_memories(USER, MODEL, QUERY, 2)

        assert hits == [(high, 0.9), (low, 0.4)]

    async def test_a_similarity_floor_becomes_a_distance_ceiling(self) -> None:
        session = new_session(rows())
        with patched_session(_SESSION, session):
            await memory_vectors.nearest_memories(USER, MODEL, QUERY, 3, min_similarity=0.75)

        sql, params = _sql(executed(session)[0])
        before, after = sql.split(_expanded("AND (<vec> <=> "), 1)
        ceiling = after.split(") <= %(")[1].split(")s ORDER BY")[0]
        assert "WHERE" in before
        assert params[ceiling] == 0.25

    async def test_the_scope_filters_the_search_itself(self) -> None:
        session = new_session(rows())
        with patched_session(_SESSION, session):
            await memory_vectors.nearest_memories(
                USER, MODEL, QUERY, 2, scope=RecallScope(folder="work")
            )

        sql, params = _sql(executed(session)[0])
        where = sql.split("WHERE")[2].split("ORDER BY")[0]
        assert "memories.category_path = %(category_path_1)s" in where
        assert "LIKE %(category_path_2)s || '%%' ESCAPE '/'" in where
        # The slash is its own escape: "work/" and whatever follows, never "workshop".
        assert (params["category_path_1"], params["category_path_2"]) == ("work", "work//")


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
            "(episode_id, model, user_id, embedding) "
            "VALUES (%(episode_id)s::UUID, %(model)s, %(user_id)s, %(embedding)s) "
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

    async def test_only_days_in_the_window_are_searched(self) -> None:
        session = new_session(rows())
        window = TimeWindow(date(2026, 12, 1), date(2026, 12, 2))
        with patched_session(_SESSION, session):
            await memory_vectors.nearest_episodes(USER, MODEL, QUERY, 4, window=window)

        sql, params = _sql(executed(session)[0])
        assert "memory_episodes.date >= %(date_1)s AND memory_episodes.date <= %(date_2)s" in sql
        assert (params["date_1"], params["date_2"]) == (window.since, window.until)

    async def test_rows_become_hits_and_a_missing_summary_reads_empty(self) -> None:
        day = date(2026, 12, 1)
        session = new_session(rows((day, "ran a 10k", 0.8), (day, None, 0.1)))
        with patched_session(_SESSION, session):
            hits = await memory_vectors.nearest_episodes(USER, MODEL, QUERY, 2)

        assert hits == [EpisodeHit(day, "ran a 10k", 0.8), EpisodeHit(day, "", 0.1)]


class TestDeletes:
    async def test_a_user_loses_every_kind_of_vector_in_one_commit(self) -> None:
        session = new_session(MagicMock(), MagicMock())
        with patched_session(_SESSION, session):
            await memory_vectors.delete_user(USER)

        assert [_sql(statement)[0] for statement in executed(session)] == [
            "DELETE FROM memory_embeddings WHERE memory_embeddings.user_id = %(user_id_1)s",
            "DELETE FROM memory_episode_embeddings "
            "WHERE memory_episode_embeddings.user_id = %(user_id_1)s",
        ]
        assert {_sql(statement)[1]["user_id_1"] for statement in executed(session)} == {USER}
        session.commit.assert_awaited_once()


async def test_several_queries_share_one_connection_and_keep_their_order() -> None:
    first, second = MemoryRecord(content="first"), MemoryRecord(content="second")
    session = new_session(rows((first, 0.9)), rows((second, 0.8)))
    other = [9.0] * DIMS
    with patched_session(_SESSION, session):
        found = await memory_vectors.nearest_to_each(USER, MODEL, [QUERY, other], 4)

    assert found == [[(first, 0.9)], [(second, 0.8)]]
    searches = executed(session)
    for search, query in zip(searches, (QUERY, other), strict=True):
        one = new_session(rows())
        with patched_session(_SESSION, one):
            await memory_vectors.nearest_memories(USER, MODEL, query, 4)
        assert _sql(search) == _sql(executed(one)[0])
