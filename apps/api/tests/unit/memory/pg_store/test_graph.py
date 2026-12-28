"""Unit tests for app.memory.pg_store.graph — the entity register queries.

Same seam and style as test_memories.py: the memory_session seam is
mocked and the built SQL is compiled against the Postgres dialect and
asserted on, so scoping is pinned without I/O.
"""

from collections.abc import Generator
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

import pytest

from app.memory.pg_store.graph import (
    MemoryEdge,
    _collapse_batch_aliases,
    get_entities_by_type,
    get_graph,
    insert_edges,
    link_entities,
    upsert_entities,
)
from tests.unit.memory.pg_store.test_memories import (
    _all_result,
    _compiled,
    _executed_stmts,
    _param_values,
)


@contextmanager
def _patched_graph_session(session: MagicMock) -> Generator[MagicMock]:
    """Patch graph.memory_session so async with yields session."""
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=session)
    ctx.__aexit__ = AsyncMock(return_value=None)
    with patch("app.memory.pg_store.graph.memory_session", return_value=ctx) as patched:
        yield patched


pytestmark = pytest.mark.unit

USER = "user-1"


class TestGetEntitiesByType:
    async def test_only_entities_with_a_live_memory_are_returned(self) -> None:
        """An entity whose every supporting memory is gone must not appear — register-only names were shipped."""
        session = MagicMock()
        session.execute = AsyncMock(return_value=_all_result([]))
        with _patched_graph_session(session):
            await get_entities_by_type(USER, "person")

        (stmt,) = _executed_stmts(session)
        sql, params = _compiled(stmt)
        # The join columns are the register's meaning: entity -> its links ->
        # the memories those links support. Asserted ON-clause exact so a
        # flipped or rewired join cannot pass as "some join happened".
        assert "JOIN memory_entity_links ON memory_entity_links.entity_id = memory_entities.id" in (
            sql
        )
        assert "JOIN memories ON memories.id = memory_entity_links.memory_id" in sql
        assert "memories.is_latest IS true" in sql
        assert "memories.is_forgotten IS false" in sql
        assert "memories.forget_after IS NULL OR memories.forget_after >" in sql
        # One row per entity however many live memories support it, in the
        # alphabetical order the people.md register renders.
        assert sql.startswith("SELECT DISTINCT ")
        assert sql.rstrip().endswith("ORDER BY memory_entities.name")
        assert params["user_id_1"] == USER
        assert params["entity_type_1"] == "person"


class TestGetGraph:
    async def test_each_entity_comes_with_its_live_memory_count(self) -> None:
        entity = MagicMock()
        edges = MagicMock()
        edges.scalars.return_value.all.return_value = []
        session = MagicMock()
        session.execute = AsyncMock(side_effect=[_all_result([(entity, 3)]), edges])
        with _patched_graph_session(session):
            result = await get_graph(USER)

        assert result == ([(entity, 3)], [])


class TestCollapseBatchAliases:
    def test_the_fullest_name_survives_and_its_shorter_mentions_map_to_it(self) -> None:
        survivors, alias_to_survivor = _collapse_batch_aliases(
            [
                ("Sam", "sam", "person"),
                ("Sam Carter", "sam carter", "person"),
                ("Rome", "rome", "place"),
            ]
        )

        assert survivors == [("Sam Carter", "sam carter", "person"), ("Rome", "rome", "place")]
        assert alias_to_survivor == {"sam": "sam carter"}

    def test_the_longest_name_wins_whatever_the_alphabet_says(self) -> None:
        survivors, alias_to_survivor = _collapse_batch_aliases(
            [("Sam", "sam", "person"), ("Carter Sam", "carter sam", "person")]
        )

        assert survivors == [("Carter Sam", "carter sam", "person")]
        assert alias_to_survivor == {"sam": "carter sam"}

    def test_the_same_word_under_another_type_stays_its_own_entity(self) -> None:
        survivors, alias_to_survivor = _collapse_batch_aliases(
            [("Sam Carter", "sam carter", "person"), ("Sam", "sam", "place")]
        )

        assert [name for name, _, _ in survivors] == ["Sam Carter", "Sam"]
        assert alias_to_survivor == {}


class TestUpsertEntities:
    async def test_a_batch_inserts_its_survivors_and_resolves_the_aliases_to_them(self) -> None:
        carter_id = uuid.uuid4()
        existing = MagicMock()
        existing.scalars.return_value.all.return_value = []
        created = MagicMock()
        created.tuples.return_value.all.return_value = [("sam carter", carter_id)]
        session = MagicMock()
        session.execute = AsyncMock(side_effect=[existing, MagicMock(), created])
        session.commit = AsyncMock()

        with _patched_graph_session(session):
            id_map = await upsert_entities(USER, [("Sam", "person"), ("Sam Carter", "person")])

        _, insert, _ = _executed_stmts(session)
        sql, params = _compiled(insert)
        assert "ON CONFLICT ON CONSTRAINT uq_memory_entities_user_name DO NOTHING" in sql
        assert _param_values(params, "user_id") == [USER]
        assert _param_values(params, "name_lower") == ["sam carter"]
        assert params["name_m0"] == "Sam Carter"
        assert _param_values(params, "entity_type") == ["person"]
        assert id_map == {"sam carter": carter_id, "sam": carter_id}
        session.commit.assert_awaited_once()


def _writing_session(*results: MagicMock) -> MagicMock:
    session = MagicMock()
    session.execute = AsyncMock(side_effect=list(results))
    session.commit = AsyncMock()
    return session


class TestLinkEntities:
    async def test_the_links_of_several_memories_go_in_one_insert(self) -> None:
        first, second, sam, acme = (uuid.uuid4() for _ in range(4))
        session = _writing_session(MagicMock())
        with _patched_graph_session(session):
            await link_entities([(first, sam), (second, acme)])

        (stmt,) = _executed_stmts(session)
        sql, params = _compiled(stmt)
        assert "INSERT INTO memory_entity_links" in sql
        assert "ON CONFLICT DO NOTHING" in sql
        assert params == {
            "memory_id_m0": first,
            "entity_id_m0": sam,
            "memory_id_m1": second,
            "entity_id_m1": acme,
        }
        session.commit.assert_awaited_once()

    async def test_no_links_ask_nothing_of_the_database(self) -> None:
        session = _writing_session()
        with _patched_graph_session(session) as opened:
            await link_entities([])
        opened.assert_not_called()


class TestInsertEdges:
    async def test_the_first_edge_of_each_new_pair_is_written_with_its_own_memory(self) -> None:
        sam, acme, goa, first, second = (uuid.uuid4() for _ in range(5))
        written = MagicMock(rowcount=1)
        session = _writing_session(_all_result([(goa, sam)]), written)
        with _patched_graph_session(session):
            added = await insert_edges(
                USER,
                [
                    MemoryEdge(sam, "works at", acme, first),
                    MemoryEdge(acme, "employs", sam, second),
                    MemoryEdge(sam, "lives in", goa, second),
                ],
            )

        assert added == 1
        known, insert = _executed_stmts(session)
        _, asked = _compiled(known)
        assert set(asked["source_entity_id_1"]) == {sam, acme, goa}
        assert set(asked["target_entity_id_1"]) == {sam, acme, goa}
        assert _compiled(insert)[1] == {
            "user_id_m0": USER,
            "source_entity_id_m0": sam,
            "relationship_m0": "works at",
            "target_entity_id_m0": acme,
            "memory_id_m0": first,
        }
        session.commit.assert_awaited_once()
