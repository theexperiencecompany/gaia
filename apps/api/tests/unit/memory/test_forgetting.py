"""Forgetting one memory from Settings, and what happens when no model can say what else repeats it."""

import asyncio
from collections.abc import Coroutine, Iterator
import contextlib
from datetime import date, time
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.memory import (
    FORGET_CANDIDATES,
    FORGET_MIN_SIMILARITY,
    FORGET_SHOWN_CHARS,
    MEMORY_WRITE_LOCK_KEY,
)
from app.db.vector import memory_chats, memory_vectors
from app.db.vector.memory_chats import ChatPassage, PassageSearch
from app.embeddings.engine import active_model
from app.memory import forgetting, pg_store
from app.memory.forgetting import (
    FORGOTTEN_BY_USER,
    ForgettingUnavailableError,
    Forgotten,
    _revealing,
    forget_memory,
)
from app.utils.background_tasks import IfCut, spawn_background_task

USER, MEMORY = "user-1", "mem-1"


class _Edges:
    def __init__(self) -> None:
        self.memory = AsyncMock(
            return_value=SimpleNamespace(content="Is diabetic", source_conversation_id="c1")
        )
        self.retire = AsyncMock(return_value=True)
        self.forget_about = AsyncMock(return_value=Forgotten())
        self.forget_chats = AsyncMock()
        self.tasks: list[asyncio.Task[None]] = []

    async def settle(self) -> None:
        await asyncio.gather(*self.tasks)


@pytest.fixture
def edges() -> Iterator[_Edges]:
    edges = _Edges()

    def spawn(coro: Coroutine[object, object, None], *, name: str, if_cut: IfCut) -> None:
        edges.tasks.append(spawn_background_task(coro, name=name, if_cut=if_cut))

    with (
        patch.object(pg_store, "get_memory", edges.memory),
        patch.object(memory_chats, "forget_chats", edges.forget_chats),
        patch.multiple(
            forgetting,
            retire_memory=edges.retire,
            forget_about=edges.forget_about,
            spawn_background_task=spawn,
        ),
    ):
        yield edges


@pytest.mark.unit
class TestForgetMemory:
    async def test_it_is_gone_at_once_and_all_that_repeats_it_after(self, edges: _Edges) -> None:
        assert await forget_memory(USER, MEMORY) is True
        edges.retire.assert_awaited_once_with(USER, MEMORY, FORGOTTEN_BY_USER)
        edges.memory.assert_awaited_once_with(MEMORY, USER)
        assert [task.get_name() for task in edges.tasks] == ["memory_forget_elsewhere"]

        await edges.settle()
        edges.forget_about.assert_awaited_once_with(USER, "Is diabetic")
        edges.forget_chats.assert_not_awaited()

    async def test_with_no_model_to_ask_its_whole_chat_is_forgotten(self, edges: _Edges) -> None:
        edges.forget_about.side_effect = ForgettingUnavailableError

        assert await forget_memory(USER, MEMORY) is True

        await edges.settle()
        edges.forget_chats.assert_awaited_once_with(USER, "c1")

    async def test_a_memory_from_no_chat_never_forgets_them_all(self, edges: _Edges) -> None:
        """forget_chats without a conversation is the wipe of every chat."""
        edges.memory.return_value.source_conversation_id = None
        edges.forget_about.side_effect = ForgettingUnavailableError

        await forget_memory(USER, MEMORY)

        await edges.settle()
        edges.forget_chats.assert_not_awaited()

    async def test_an_unknown_memory_forgets_nothing(self, edges: _Edges) -> None:
        edges.memory.return_value = None

        assert await forget_memory(USER, MEMORY) is False

        edges.retire.assert_not_awaited()
        assert edges.tasks == []

    async def test_one_already_forgotten_starts_nothing(self, edges: _Edges) -> None:
        edges.retire.return_value = False

        assert await forget_memory(USER, MEMORY) is False
        assert edges.tasks == []


@pytest.mark.unit
class TestRevealing:
    @staticmethod
    async def _picked(numbers: list[int] | None) -> list[str]:
        pick = AsyncMock(return_value=numbers)
        with patch.object(forgetting, "pick_revealing", pick):
            found = await _revealing(USER, "the trip", {"a": "one", "b": "two", "c": "three"})
        pick.assert_awaited_once_with("the trip", ["one", "two", "three"], user_id=USER)
        return found

    async def test_numbers_name_the_records_shown(self) -> None:
        assert await self._picked([3, 1, 3]) == ["a", "c"]

    async def test_a_number_that_names_no_record_is_ignored(self) -> None:
        assert await self._picked([0, -1, 4, 2]) == ["b"]

    async def test_a_model_that_failed_is_not_nothing_to_forget(self) -> None:
        with pytest.raises(ForgettingUnavailableError) as raised:
            await self._picked(None)

        # What the model reads back: it must not tell the user the fact is gone.
        assert raised.value.message == (
            "Nothing was forgotten: what to forget could not be worked out just now."
        )
        assert raised.value.why == "The model that reads the candidates did not answer."
        assert raised.value.fix == "Tell the user it did not work, and try once more."
        assert raised.value.status_code == 503

    async def test_no_records_asks_no_model(self) -> None:
        with patch.object(forgetting, "pick_revealing", AsyncMock()) as pick:
            assert await _revealing(USER, "the trip", {}) == []
        pick.assert_not_awaited()


class _Kept:
    """Everything memory keeps about a trip, and what was asked of each store."""

    today, then = date(2026, 12, 24), date(2026, 12, 1)
    vector: ClassVar[list[float]] = [0.5]

    def __init__(self) -> None:
        self.calls = MagicMock()
        self.pick = AsyncMock(side_effect=lambda _subject, shown, **_: [*range(1, len(shown) + 1)])
        self.said = AsyncMock(
            return_value=[self._passage(3, "x" * (FORGET_SHOWN_CHARS + 1), "my trip")]
        )
        self.exchanges = AsyncMock(
            return_value=[self._passage(3, "user: long"), self._passage(5, "gaia: the trip")]
        )
        self.notes = AsyncMock(return_value=[(SimpleNamespace(id="n1", content="Went"), 0.9)])
        self.local_today = AsyncMock(return_value=self.today)

    def _passage(self, seq: int, content: str, closest: str = "") -> ChatPassage:
        return ChatPassage(("c1", self.then), time(9), seq, content, closest)

    async def forget(self) -> Forgotten:
        calls, model = self.calls, active_model().name
        for name in ("forget_exchanges", "index", "retire", "invalidate", "consolidate", "lines"):
            setattr(calls, name, AsyncMock())
        calls.delete_lines = AsyncMock()
        calls.lines.return_value = [(7, "Told GAIA about the trip")]
        lock = MagicMock()
        lock.return_value.hold.return_value = contextlib.nullcontext()
        with (
            patch.multiple(
                memory_chats,
                nearest_said=self.said,
                nearest_exchanges=self.exchanges,
                forget_exchanges=calls.forget_exchanges,
            ),
            patch.object(memory_vectors, "nearest_memories", self.notes),
            patch.multiple(
                pg_store, get_journal_lines=calls.lines, delete_journal_lines=calls.delete_lines
            ),
            patch.multiple(
                forgetting,
                index_missing_chats=calls.index,
                embed_query=AsyncMock(return_value=self.vector),
                pick_revealing=self.pick,
                retire_memory=calls.retire,
                invalidate_user_memory_caches=calls.invalidate,
                consolidate_pending=calls.consolidate,
                memory_lock=lock,
                local_today=self.local_today,
                spawn_background_task=calls.spawn,
            ),
        ):
            gone = await forgetting.forget_about(USER, "the trip")
            await calls.spawn.call_args.args[0]
        near = PassageSearch(FORGET_CANDIDATES, min_similarity=FORGET_MIN_SIMILARITY)
        self.said.assert_awaited_once_with(USER, model, self.vector, near)
        self.exchanges.assert_awaited_once_with(USER, model, self.vector, near)
        self.notes.assert_awaited_once_with(
            USER, model, self.vector, FORGET_CANDIDATES, min_similarity=FORGET_MIN_SIMILARITY
        )
        lock.assert_called_once_with(MEMORY_WRITE_LOCK_KEY.format(user_id=USER))
        return gone


@pytest.mark.unit
class TestForgetAbout:
    async def test_every_store_is_searched_and_emptied_for_this_user(self) -> None:
        kept = _Kept()

        assert await kept.forget() == Forgotten(notes=1, exchanges=2, journal_lines=1)

        kept.calls.index.assert_awaited_once_with(USER)
        kept.calls.forget_exchanges.assert_awaited_once_with(USER, [("c1", 3), ("c1", 5)])
        kept.calls.delete_lines.assert_awaited_once_with(USER, [7])
        kept.calls.retire.assert_awaited_once_with(USER, "n1", FORGOTTEN_BY_USER)
        kept.calls.invalidate.assert_awaited_once_with(USER)
        kept.calls.consolidate.assert_awaited_once_with(USER)
        assert kept.calls.spawn.call_args.kwargs == {
            "name": "memory_forget_consolidation",
            "if_cut": IfCut.LOST,
        }

    async def test_the_journal_is_read_for_today_and_the_days_it_was_told(self) -> None:
        kept = _Kept()
        await kept.forget()

        kept.calls.lines.assert_awaited_once_with(USER, {kept.today, kept.then})
        kept.local_today.assert_awaited_once_with(USER)

    @pytest.mark.regression
    async def test_an_aside_past_the_cut_is_shown_to_the_model_that_picks(self) -> None:
        """What was said at the end of a long message was never seen, so never forgotten."""
        kept = _Kept()
        await kept.forget()

        asked = [(call.args, call.kwargs) for call in kept.pick.await_args_list]
        long = "x" * FORGET_SHOWN_CHARS
        assert asked == [
            (("the trip", [f"{long} ... my trip", "gaia: the trip"]), {"user_id": USER}),
            (("the trip", ["Told GAIA about the trip"]), {"user_id": USER}),
            (("the trip", ["Went"]), {"user_id": USER}),
        ]
