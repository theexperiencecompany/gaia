"""The memory vector fill: what it embeds, what it reuses, what it writes and in what order."""

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import date
from unittest.mock import AsyncMock, MagicMock
import uuid

import pytest
from sqlalchemy.sql import ClauseElement

from app.embeddings.engine import active_model
from app.embeddings.fill import PAGE, Tally
from app.memory import vector_fill, vector_store
from app.memory.vector_fill import Item, Source
from tests._harness.pg_session import compiled, executed, new_session, patched_session, rows

_SESSION = "app.memory.vector_fill.memory_session"
MODEL = "text-embedding-3-small"
PRESENT_IDS = vector_fill.present_ids


async def _pages(*pages: list[Item]) -> AsyncIterator[list[Item]]:
    for page in pages:
        yield page


def _item(
    item_id: str,
    text: str = "text",
    *,
    owner: str = "u1",
    vector: list[float] | None = None,
    day: date | None = None,
) -> Item:
    return Item(id=item_id, user_id=owner, text=text, vector=vector, day=day)


@pytest.fixture
def embed(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    mock = AsyncMock(side_effect=lambda texts: [[float(len(text))] for text in texts])
    monkeypatch.setattr(vector_fill, "embed_batch", mock)
    return mock


def _source(
    pages: AsyncIterator[list[Item]],
    *,
    present: set[str] | None = None,
    legacy_present: Callable[[str, list[str]], Awaitable[set[str]]] | None = None,
    legacy_vectors: Callable[[list[str]], Awaitable[dict[str, list[float]]]] | None = None,
) -> tuple[Source, AsyncMock]:
    write = AsyncMock()
    source = Source(
        "things",
        pages,
        MagicMock(),
        write,
        legacy_vectors=legacy_vectors,
        legacy_present=legacy_present,
    )
    return source, write


asked: list[tuple[object, str, list[str]]] = []


@pytest.fixture(autouse=True)
def _present(monkeypatch: pytest.MonkeyPatch) -> dict[str, set[str]]:
    holder: dict[str, set[str]] = {"ids": set()}

    async def present_ids(query: object, model: str, ids: list[str]) -> set[str]:
        asked.append((query, model, list(ids)))
        return holder["ids"] & set(ids)

    asked.clear()
    monkeypatch.setattr(vector_fill, "present_ids", present_ids)
    return holder


class TestFillSource:
    async def test_a_missing_item_is_embedded_written_under_its_owner_and_counted(
        self, embed: AsyncMock
    ) -> None:
        source, write = _source(_pages([_item("a", "alpha")]))

        tally = await vector_fill.fill_source(source, model=MODEL, dry_run=False)

        embed.assert_awaited_once_with(["alpha"])
        write.assert_awaited_once_with("u1", [_item("a", "alpha")], [[5.0]])
        assert tally == Tally(seen=1, present=0, copy=0, embed=1, embed_chars=5, written=1)

    async def test_items_already_filled_or_without_text_are_skipped_but_counted_present(
        self, embed: AsyncMock, _present: dict[str, set[str]]
    ) -> None:
        _present["ids"] = {"have"}
        source, write = _source(_pages([_item("have"), _item("blank", ""), _item("new", "n")]))

        tally = await vector_fill.fill_source(source, model=MODEL, dry_run=False)

        embed.assert_awaited_once_with(["n"])
        assert [call.args[1] for call in write.await_args_list] == [[_item("new", "n")]]
        assert (tally.seen, tally.present, tally.embed, tally.written) == (3, 2, 1, 1)

    async def test_a_dry_run_counts_what_it_would_embed_and_writes_nothing(
        self, embed: AsyncMock
    ) -> None:
        source, write = _source(_pages([_item("a", "alpha"), _item("b", "be")]))

        tally = await vector_fill.fill_source(source, model=MODEL, dry_run=True)

        embed.assert_not_awaited()
        write.assert_not_awaited()
        assert tally == Tally(seen=2, present=0, copy=0, embed=2, embed_chars=7, written=0)

    async def test_a_page_with_nothing_missing_embeds_nothing(self, embed: AsyncMock) -> None:
        source, write = _source(_pages([_item("a", "")]))

        tally = await vector_fill.fill_source(source, model=MODEL, dry_run=False)

        embed.assert_not_awaited()
        write.assert_not_awaited()
        assert (tally.seen, tally.present, tally.written) == (1, 1, 0)

    async def test_legacy_present_ids_count_as_filled(self, embed: AsyncMock) -> None:
        legacy = AsyncMock(return_value={"a"})
        source, write = _source(
            _pages([_item("a", "alpha"), _item("b", "be")]), legacy_present=legacy
        )

        tally = await vector_fill.fill_source(source, model=MODEL, dry_run=False)

        legacy.assert_awaited_once_with(MODEL, ["a", "b"])
        embed.assert_awaited_once_with(["be"])
        assert (tally.present, tally.embed) == (1, 1)

    async def test_vectors_an_item_or_the_legacy_store_already_holds_are_copied_not_embedded(
        self, embed: AsyncMock
    ) -> None:
        carried = _item("carried", "c", vector=[9.0])
        legacy = AsyncMock(return_value={"old": [7.0]})
        source, write = _source(
            _pages([carried, _item("old", "o"), _item("new", "nnn")]), legacy_vectors=legacy
        )

        tally = await vector_fill.fill_source(source, model=MODEL, dry_run=False)

        legacy.assert_awaited_once_with(["old", "new"])
        embed.assert_awaited_once_with(["nnn"])
        (_, written, vectors) = write.await_args.args
        assert [item.id for item in written] == ["carried", "old", "new"]
        assert vectors == [[9.0], [7.0], [3.0]]
        assert (tally.copy, tally.embed, tally.embed_chars, tally.written) == (2, 1, 3, 3)

    async def test_each_owner_gets_one_write_of_only_their_items(self, embed: AsyncMock) -> None:
        source, write = _source(
            _pages(
                [
                    _item("a", "x", owner="u1"),
                    _item("b", "yy", owner="u2"),
                    _item("c", "z", owner="u1"),
                ]
            )
        )

        await vector_fill.fill_source(source, model=MODEL, dry_run=False)

        assert [
            (call.args[0], [i.id for i in call.args[1]], call.args[2])
            for call in write.await_args_list
        ] == [
            ("u1", ["a", "c"], [[1.0], [1.0]]),
            ("u2", ["b"], [[2.0]]),
        ]

    async def test_every_page_is_walked_and_tallied(self, embed: AsyncMock) -> None:
        source, write = _source(_pages([_item("a", "x")], [_item("b", "y")]))

        tally = await vector_fill.fill_source(source, model=MODEL, dry_run=False)

        assert (tally.seen, tally.written) == (2, 2)
        assert write.await_count == 2

    async def test_a_present_query_failure_stops_the_fill_loudly(
        self, embed: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            vector_fill, "present_ids", AsyncMock(side_effect=RuntimeError("pg down"))
        )
        source, write = _source(_pages([_item("a", "x")]))

        with pytest.raises(RuntimeError, match="pg down"):
            await vector_fill.fill_source(source, model=MODEL, dry_run=False)

        write.assert_not_awaited()

    async def test_the_present_query_is_asked_for_the_model_and_each_pages_ids(
        self, embed: AsyncMock
    ) -> None:
        source, _ = _source(_pages([_item("a", "x"), _item("b", "y")], [_item("c", "z")]))

        await vector_fill.fill_source(source, model=MODEL, dry_run=False)

        assert asked == [
            (source.present_query, MODEL, ["a", "b"]),
            (source.present_query, MODEL, ["c"]),
        ]

    async def test_stored_and_legacy_present_ids_both_count_as_filled(
        self, embed: AsyncMock, _present: dict[str, set[str]]
    ) -> None:
        _present["ids"] = {"stored"}
        legacy = AsyncMock(return_value={"legacy"})
        source, _ = _source(
            _pages([_item("stored", "s"), _item("legacy", "l"), _item("new", "n")]),
            legacy_present=legacy,
        )

        tally = await vector_fill.fill_source(source, model=MODEL, dry_run=False)

        embed.assert_awaited_once_with(["n"])
        assert tally.present == 2

    async def test_counts_accumulate_across_pages_and_an_all_filled_page_does_not_end_the_walk(
        self, embed: AsyncMock, _present: dict[str, set[str]]
    ) -> None:
        _present["ids"] = {"p1", "p3"}
        carried = _item("c1", "cc", vector=[4.0])
        source, write = _source(
            _pages(
                [_item("p1", "x"), _item("n1", "ab"), _item("c0", "c", vector=[3.0])],
                [_item("p2", "")],
                [_item("p3", "x"), carried, _item("n2", "abc")],
            )
        )

        tally = await vector_fill.fill_source(source, model=MODEL, dry_run=False)

        assert tally == Tally(seen=7, present=3, copy=2, embed=2, embed_chars=5, written=4)
        assert write.await_count == 2

    async def test_a_dry_run_keeps_counting_through_every_page(self, embed: AsyncMock) -> None:
        source, write = _source(_pages([_item("a", "xx")], [_item("b", "yyy")]))

        tally = await vector_fill.fill_source(source, model=MODEL, dry_run=True)

        assert (tally.seen, tally.embed, tally.embed_chars) == (2, 2, 5)
        write.assert_not_awaited()

    async def test_an_embedder_returning_the_wrong_number_of_vectors_writes_nothing(
        self, embed: AsyncMock
    ) -> None:
        embed.side_effect = None
        embed.return_value = []
        source, write = _source(_pages([_item("a", "x")]))

        with pytest.raises(ValueError, match="zip"):
            await vector_fill.fill_source(source, model=MODEL, dry_run=False)

        write.assert_not_awaited()


class TestWriters:
    async def test_memory_vectors_are_upserted_under_the_model_by_memory_id(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        upsert = AsyncMock()
        monkeypatch.setattr(vector_store, "upsert_memories", upsert)
        first, second = uuid.uuid4(), uuid.uuid4()
        source = vector_fill.memory_source(MODEL, None)

        await source.write("u1", [_item(str(first)), _item(str(second))], [[1.0], [2.0]])

        upsert.assert_awaited_once_with("u1", MODEL, [(first, [1.0]), (second, [2.0])])

    async def test_episode_vectors_are_upserted_per_day_skipping_items_with_no_day(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        upsert = AsyncMock()
        monkeypatch.setattr(vector_store, "upsert_episode", upsert)
        source = vector_fill.episode_source(MODEL, None)
        day = date(2026, 12, 1)

        await source.write("u1", [_item("e1", day=day), _item("e2")], [[1.0], [2.0]])

        upsert.assert_awaited_once_with("u1", day, MODEL, [1.0])

    async def test_a_memory_write_with_a_vector_short_refuses(self) -> None:
        source = vector_fill.memory_source(MODEL, None)

        with pytest.raises(ValueError, match="zip"):
            await source.write("u1", [_item(str(uuid.uuid4())), _item(str(uuid.uuid4()))], [[1.0]])

    async def test_an_episode_write_with_a_vector_short_refuses(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(vector_store, "upsert_episode", AsyncMock())
        source = vector_fill.episode_source(MODEL, None)

        with pytest.raises(ValueError, match="zip"):
            await source.write("u1", [_item("e1", day=date(2026, 12, 1)), _item("e2")], [[1.0]])

    def test_the_memory_source_pages_the_users_memories_and_asks_the_memory_present_query(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pages = MagicMock(return_value="memory-pages")
        monkeypatch.setattr(vector_fill, "_memory_pages", pages)

        source = vector_fill.memory_source(MODEL, "u1")

        pages.assert_called_once_with("u1")
        assert (source.name, source.pages) == (vector_fill.MEMORIES, "memory-pages")
        assert source.present_query is vector_fill.memories_present

    def test_the_episode_source_pages_the_users_episodes_and_asks_the_episode_present_query(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pages = MagicMock(return_value="episode-pages")
        monkeypatch.setattr(vector_fill, "_episode_pages", pages)

        source = vector_fill.episode_source(MODEL, "u1")

        pages.assert_called_once_with("u1")
        assert (source.name, source.pages) == (vector_fill.EPISODES, "episode-pages")
        assert source.present_query is vector_fill.episodes_present


def _sql(statement: ClauseElement) -> tuple[str, dict[str, object]]:
    return compiled(statement)


class TestPresentQueries:
    def test_memories_present_names_the_memory_ids_with_a_vector_under_the_model(self) -> None:
        first = uuid.uuid4()

        sql, params = _sql(vector_fill.memories_present(MODEL, [str(first)]))

        assert sql == (
            "SELECT CAST(memory_embeddings.memory_id AS VARCHAR) AS memory_id "
            "FROM memory_embeddings WHERE memory_embeddings.model = %(model_1)s "
            "AND memory_embeddings.memory_id IN (__[POSTCOMPILE_memory_id_1])"
        )
        assert params == {"model_1": MODEL, "memory_id_1": [first]}

    def test_episodes_present_names_the_episode_ids_with_a_vector_under_the_model(self) -> None:
        first = uuid.uuid4()

        sql, params = _sql(vector_fill.episodes_present(MODEL, [str(first)]))

        assert sql == (
            "SELECT CAST(memory_episode_embeddings.episode_id AS VARCHAR) AS episode_id "
            "FROM memory_episode_embeddings WHERE memory_episode_embeddings.model = %(model_1)s "
            "AND memory_episode_embeddings.episode_id IN (__[POSTCOMPILE_episode_id_1])"
        )
        assert params == {"model_1": MODEL, "episode_id_1": [first]}

    async def test_present_ids_runs_the_query_and_returns_the_ids(self) -> None:
        result = MagicMock()
        result.scalars.return_value = iter(["a", "b"])
        session = new_session(result)
        query = MagicMock(return_value="statement")

        with patched_session(_SESSION, session):
            present = await PRESENT_IDS(query, MODEL, ["a", "b", "c"])

        query.assert_called_once_with(MODEL, ["a", "b", "c"])
        assert executed(session) == ["statement"]
        assert present == {"a", "b"}


async def _drain(pages: AsyncIterator[list[Item]]) -> list[list[Item]]:
    return [page async for page in pages]


class TestPages:
    async def test_memory_pages_walk_live_memories_by_id_until_a_page_comes_back_empty(
        self,
    ) -> None:
        first, second, third = uuid.UUID(int=1), uuid.UUID(int=2), uuid.UUID(int=3)
        session = new_session(
            rows((first, "u1", "likes tea"), (second, "u2", "runs"), (third, "u3", "reads")), rows()
        )

        with patched_session(_SESSION, session):
            pages = await _drain(vector_fill._memory_pages(None))

        assert pages == [
            [
                Item(id=str(first), user_id="u1", text="likes tea"),
                Item(id=str(second), user_id="u2", text="runs"),
                Item(id=str(third), user_id="u3", text="reads"),
            ]
        ]
        first_query, next_query = [compiled(statement) for statement in executed(session)]
        assert first_query[0] == (
            "SELECT memories.id, memories.user_id, memories.content FROM memories "
            "WHERE memories.is_latest IS true AND memories.is_forgotten IS false "
            "ORDER BY memories.id LIMIT %(param_1)s"
        )
        assert first_query[1] == {"param_1": PAGE}
        assert next_query[0].endswith(
            "AND memories.id > %(id_1)s::UUID ORDER BY memories.id LIMIT %(param_1)s"
        )
        assert next_query[1] == {"id_1": third, "param_1": PAGE}

    async def test_memory_pages_can_be_limited_to_one_user(self) -> None:
        session = new_session(rows())

        with patched_session(_SESSION, session):
            await _drain(vector_fill._memory_pages("u1"))

        sql, params = compiled(executed(session)[0])
        assert "AND memories.user_id = %(user_id_1)s ORDER BY" in sql
        assert params == {"user_id_1": "u1", "param_1": PAGE}

    async def test_episode_pages_walk_summarized_days_by_id_until_a_page_comes_back_empty(
        self,
    ) -> None:
        first, second, third = uuid.UUID(int=1), uuid.UUID(int=2), uuid.UUID(int=3)
        day = date(2026, 12, 1)
        session = new_session(
            rows(
                (first, "u1", day, "ran a 10k"), (second, "u1", day, None), (third, "u1", day, "x")
            ),
            rows(),
        )

        with patched_session(_SESSION, session):
            pages = await _drain(vector_fill._episode_pages(None))

        assert pages == [
            [
                Item(id=str(first), user_id="u1", text="ran a 10k", day=day),
                Item(id=str(second), user_id="u1", text="", day=day),
                Item(id=str(third), user_id="u1", text="x", day=day),
            ]
        ]
        first_query, next_query = [compiled(statement) for statement in executed(session)]
        assert first_query[0] == (
            "SELECT memory_episodes.id, memory_episodes.user_id, memory_episodes.date, "
            "memory_episodes.summary FROM memory_episodes "
            "WHERE memory_episodes.summary IS NOT NULL ORDER BY memory_episodes.id "
            "LIMIT %(param_1)s"
        )
        assert first_query[1] == {"param_1": PAGE}
        assert next_query[0].endswith(
            "AND memory_episodes.id > %(id_1)s::UUID ORDER BY memory_episodes.id LIMIT %(param_1)s"
        )
        assert next_query[1] == {"id_1": third, "param_1": PAGE}

    async def test_episode_pages_can_be_limited_to_one_user(self) -> None:
        session = new_session(rows())

        with patched_session(_SESSION, session):
            await _drain(vector_fill._episode_pages("u1"))

        sql, params = compiled(executed(session)[0])
        assert "AND memory_episodes.user_id = %(user_id_1)s ORDER BY" in sql
        assert params == {"user_id_1": "u1", "param_1": PAGE}


class TestFillMemoryVectors:
    @pytest.mark.parametrize("apply", [True, False])
    async def test_both_sources_are_filled_for_the_active_model_and_only_applied_on_request(
        self, apply: bool, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        filled = AsyncMock(side_effect=[Tally(written=1), Tally(written=2)])
        monkeypatch.setattr(vector_fill, "fill_source", filled)
        memory_source = MagicMock(return_value=MagicMock(name_="m"))
        memory_source.return_value.name = "memories"
        episode_source = MagicMock(return_value=MagicMock())
        episode_source.return_value.name = "episodes"
        monkeypatch.setattr(vector_fill, "memory_source", memory_source)
        monkeypatch.setattr(vector_fill, "episode_source", episode_source)
        model = active_model().name

        result = await vector_fill.fill_memory_vectors(apply=apply, user_id="u1")

        memory_source.assert_called_once_with(model, "u1")
        episode_source.assert_called_once_with(model, "u1")
        assert [call.kwargs for call in filled.await_args_list] == [
            {"model": model, "dry_run": not apply}
        ] * 2
        assert [call.args for call in filled.await_args_list] == [
            (memory_source.return_value,),
            (episode_source.return_value,),
        ]
        assert result == {"memories": Tally(written=1), "episodes": Tally(written=2)}
