"""Cards older than the retention lose their tool outputs and thinking; the cards, recent entries and MCP App data stay.

Real seams: Postgres (a conversation head and its conversation_entries rows, with the sweep's
partial index) and the ARQ task the daily cron runs.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Collection
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import captured_wide_event, shown_items

from app.constants.chat import SUBAGENT_GROUP_TOOL_NAME, TOOL_CALLS_CARD
from app.constants.conversation import TOOL_OUTPUT_RETENTION
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.conversation_output_retention import (
    EntryCards,
    tool_output_retention_repository,
)
from app.db.repositories.conversations import ConversationRepository
from app.models.chat_models import ConversationSource
from app.models.conversation_log_models import Notice, Reply, UserMessage
from app.models.conversation_models import ConversationDocument
from app.models.conversation_screen_models import NoticeItem
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation.tool_cards import (
    MCP_APP_CARD,
    OUTPUT_ORIGINAL_LENGTH,
    REASONING_STEP,
)
from app.utils.errors import ConversationStoreError
from app.workers.tasks import conversation_retention_tasks
from app.workers.tasks.conversation_retention_tasks import drop_expired_tool_outputs
from shared.py.conversation_wire import ReplyItem, ToolDataEntry
from shared.py.ids import new_object_id

RESULT = "rows of the forecast " * 50
THOUGHT = "the user wants the weekend forecast"
APP_DATA = {"content": [{"type": "text", "text": RESULT}], "structuredContent": {"days": 3}}


def _call(call_id: str, output: str) -> dict[str, object]:
    return {
        "tool_name": "get_forecast",
        "tool_call_id": call_id,
        "message": "Get forecast",
        "inputs": {"city": "Pune"},
        "output": output,
    }


def _thinking() -> dict[str, object]:
    return {
        "tool_name": REASONING_STEP,
        "tool_category": REASONING_STEP,
        "message": "",
        "reasoning": THOUGHT,
    }


def _cards() -> tuple[ToolDataEntry, ...]:
    calls: ToolDataEntry = {
        "tool_name": TOOL_CALLS_CARD,
        "data": [_thinking(), _call("tc-1", RESULT)],
    }
    nested = {
        "subagent_id": "sa-2",
        "subagent_name": "Weather",
        "tool_calls": [_call("tc-3", RESULT)],
    }
    group: ToolDataEntry = {
        "tool_name": SUBAGENT_GROUP_TOOL_NAME,
        "tool_category": "subagent",
        "data": {
            "subagent_id": "sa-1",
            "subagent_name": "Planner",
            "tool_calls": [_thinking(), _call("tc-2", RESULT)],
            "nested_subagents": [nested],
        },
    }
    app: ToolDataEntry = {
        "tool_name": MCP_APP_CARD,
        "data": {"tool_call_id": "tc-4", "tool_result": APP_DATA},
    }
    return (calls, group, app)


@dataclass(frozen=True)
class StoredCards:
    """An entry row holding cards, as the table stores it."""

    id: str
    revision: int | None
    tool_data: list[dict[str, object]]
    outputs_dropped: bool


class Chats:
    """Stores chats whose reply and notice carry cards, and reads their rows back."""

    def __init__(self, engine: AsyncEngine, make_user: MakeUser) -> None:
        self.engine = engine
        self.make_user = make_user
        self.repo = ConversationRepository()

    async def chat(self, age: timedelta | None = None) -> ConversationDocument:
        """Store a chat committed age ago (now when None)."""
        doc = ConversationDocument.model_validate(
            {
                "user_id": await self.make_user(new_object_id()),
                "conversation_id": f"c-{uuid.uuid4().hex}",
                "source": "web",
                "createdAt": datetime.now(UTC).isoformat(),
            }
        )
        await self.repo.create(doc)
        log = ConversationLogStore(conversation_log_repository, lambda: datetime.now(UTC))
        reply_id = f"r-{uuid.uuid4().hex}"
        for entry in (
            UserMessage(
                id=f"u-{uuid.uuid4().hex}", text="forecast?", surface=ConversationSource.WEB
            ),
            Reply(
                id=f"o-{reply_id}",
                reply_id=reply_id,
                attempt_id="a1",
                text="sunny",
                tool_data=_cards(),
            ),
            Notice(
                id=f"n-{uuid.uuid4().hex}", text="rain later", origin="test", tool_data=_cards()
            ),
        ):
            await log.append(doc.conversation_id, doc.user_id, entry)
        if age is not None:
            await self.execute(
                "UPDATE conversation_entries SET at = :at WHERE conversation_id = :c",
                at=datetime.now(UTC) - age,
                c=doc.conversation_id,
            )
        return doc

    async def stored(self, *docs: ConversationDocument) -> list[StoredCards]:
        """Return the carded rows of docs, in conversation then seq order."""
        rows: list[StoredCards] = []
        for doc in docs:
            async with self.engine.connect() as connection:
                found = await connection.execute(
                    text(
                        "SELECT id, revision, tool_data, outputs_dropped FROM conversation_entries"
                        " WHERE conversation_id = :c AND jsonb_array_length(tool_data) > 0"
                        " ORDER BY seq"
                    ),
                    {"c": doc.conversation_id},
                )
                rows += [StoredCards(**dict(row)) for row in found.mappings()]
        return rows

    async def execute(self, sql: str, **params: object) -> None:
        async with self.engine.begin() as connection:
            await connection.execute(text(sql), params)


@pytest.fixture
def chats(pg_engine: AsyncEngine, make_user: MakeUser) -> Chats:
    return Chats(pg_engine, make_user)


_PAST = TOOL_OUTPUT_RETENTION + timedelta(days=1)


def _cut_call(call_id: str) -> dict[str, object]:
    return {**_call(call_id, ""), OUTPUT_ORIGINAL_LENGTH: len(RESULT)}


def _cards_bytes(rows: list[StoredCards]) -> int:
    return sum(len(json.dumps(row.tool_data, separators=(",", ":")).encode()) for row in rows)


async def test_old_cards_lose_outputs_and_thinking_while_recent_ones_and_app_data_stay(
    chats: Chats,
) -> None:
    old, recent = await chats.chat(_PAST), await chats.chat()
    recent_before = await chats.stored(recent)

    summary = await drop_expired_tool_outputs({})

    assert summary.startswith("entries=2 ")
    calls, group, app = _cards()
    for stored in await chats.stored(old):
        assert stored.outputs_dropped is True
        assert stored.tool_data == [
            {**calls, "data": [_cut_call("tc-1")]},
            {
                **group,
                "data": {
                    **group["data"],
                    "tool_calls": [_cut_call("tc-2")],
                    "nested_subagents": [
                        {
                            "subagent_id": "sa-2",
                            "subagent_name": "Weather",
                            "tool_calls": [_cut_call("tc-3")],
                            "nested_subagents": [],
                        }
                    ],
                },
            },
            app,
        ]
    assert await chats.stored(recent) == recent_before

    page = await chats.repo.get(old.conversation_id, user_id=old.user_id)
    assert page is not None
    carded = [
        item
        for item in shown_items(old.conversation_id, page)
        if isinstance(item, ReplyItem | NoticeItem)
    ]
    assert [item.bubbles for item in carded] == [("sunny",), ("rain later",)]
    for item in carded:
        assert item.tool_data[2] == app
        [first_call] = item.tool_data[0]["data"]
        assert first_call["output"] == "" and first_call[OUTPUT_ORIGINAL_LENGTH] == len(RESULT)


async def test_a_backlog_past_one_page_is_cut_page_by_page_and_totalled(
    chats: Chats, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conversation_retention_tasks, "TOOL_OUTPUT_DROP_PAGE", 2)
    old = [await chats.chat(TOOL_OUTPUT_RETENTION + timedelta(hours=1)) for _ in range(3)]
    kept = await chats.chat(TOOL_OUTPUT_RETENTION - timedelta(hours=1))
    before = await chats.stored(*old)
    kept_before = await chats.stored(kept)

    async with captured_wide_event() as event:
        summary = await drop_expired_tool_outputs({})

    after = await chats.stored(*old)
    freed = _cards_bytes(before) - _cards_bytes(after)
    assert freed > 0
    assert summary == f"entries=6 bytes_freed={freed}"
    assert event["tool_output_retention"] == {
        "entries_cut": 6,
        "bytes_freed": freed,
        "entries_passed_over": 0,
        "out_of_time": False,
    }
    assert [row.outputs_dropped for row in after] == [True] * 6
    assert await chats.stored(kept) == kept_before


@pytest.mark.usefixtures("local_time_offset_from_utc")
async def test_the_cutoff_is_a_utc_instant_whatever_zone_the_worker_runs_in(
    chats: Chats,
) -> None:
    nearly = await chats.chat(TOOL_OUTPUT_RETENTION - timedelta(hours=1))
    before = await chats.stored(nearly)

    assert await drop_expired_tool_outputs({}) == "entries=0 bytes_freed=0"
    assert await chats.stored(nearly) == before


async def test_a_second_run_finds_nothing_and_changes_nothing(chats: Chats) -> None:
    old = await chats.chat(_PAST)
    assert (await drop_expired_tool_outputs({})).startswith("entries=2 ")
    swept = await chats.stored(old)

    assert await drop_expired_tool_outputs({}) == "entries=0 bytes_freed=0"
    assert await chats.stored(old) == swept


async def test_a_page_whose_every_entry_changed_since_it_was_read_fails_loud(
    chats: Chats, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = await chats.chat(_PAST)
    read = tool_output_retention_repository.list_unswept

    async def read_then_amended(
        at_before: datetime, limit: int, *, excluding: Collection[str] = ()
    ) -> list[EntryCards]:
        page = await read(at_before, limit, excluding=excluding)
        await chats.execute("UPDATE conversation_entries SET revision = coalesce(revision, 0) + 1")
        return page

    monkeypatch.setattr(tool_output_retention_repository, "list_unswept", read_then_amended)

    with pytest.raises(ConversationStoreError) as failed:
        await drop_expired_tool_outputs({})
    assert failed.value.message == "the tool output retention sweep stored no entry of a page"
    assert failed.value.meta == {"page": "2"}
    assert [row.outputs_dropped for row in await chats.stored(old)] == [False, False]


async def test_an_entry_that_changes_after_every_read_is_passed_over_and_the_rest_counted(
    chats: Chats, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conversation_retention_tasks, "TOOL_OUTPUT_DROP_PAGE", 3)
    old = [await chats.chat(_PAST) for _ in range(2)]
    [moving, *steady] = await chats.stored(*old)
    read = tool_output_retention_repository.list_unswept

    async def read_then_moved(
        at_before: datetime, limit: int, *, excluding: Collection[str] = ()
    ) -> list[EntryCards]:
        page = await read(at_before, limit, excluding=excluding)
        await chats.execute(
            "UPDATE conversation_entries SET revision = coalesce(revision, 0) + 1 WHERE id = :id",
            id=moving.id,
        )
        return page

    monkeypatch.setattr(tool_output_retention_repository, "list_unswept", read_then_moved)

    async with captured_wide_event() as event:
        summary = await drop_expired_tool_outputs({})

    after = await chats.stored(*old)
    cut_rows = [row for row in after if row.id != moving.id]
    freed = _cards_bytes(steady) - _cards_bytes(cut_rows)
    assert summary == f"entries=3 bytes_freed={freed}"
    assert event["tool_output_retention"] == {
        "entries_cut": 3,
        "bytes_freed": freed,
        "entries_passed_over": 1,
        "out_of_time": False,
    }
    [still] = [row for row in after if row.id == moving.id]
    assert (still.outputs_dropped, still.tool_data) == (False, moving.tool_data)


async def test_a_run_out_of_time_stops_between_pages_and_the_next_carries_on(
    chats: Chats, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conversation_retention_tasks, "TOOL_OUTPUT_DROP_PAGE", 2)
    # Each reading of the clock is one budget later: the first page spends the whole of it.
    ticks = iter(range(0, 100 * 900, 900))
    monkeypatch.setattr(conversation_retention_tasks, "RUN_BUDGET_SECONDS", 900)
    monkeypatch.setattr(conversation_retention_tasks, "clock", lambda: next(ticks))
    old = [await chats.chat(_PAST) for _ in range(2)]

    async with captured_wide_event() as event:
        assert (await drop_expired_tool_outputs({})).startswith("entries=2 ")
    assert event["tool_output_retention"]["out_of_time"] is True

    assert (await drop_expired_tool_outputs({})).startswith("entries=2 ")
    assert [row.outputs_dropped for row in await chats.stored(*old)] == [True] * 4


async def test_a_run_within_its_budget_sweeps_every_page_whatever_the_clock_reads(
    chats: Chats, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conversation_retention_tasks, "TOOL_OUTPUT_DROP_PAGE", 2)
    # A monotonic clock reads far from zero; a second per reading never spends the budget.
    ticks = iter(range(10**6, 10**6 + 100))
    monkeypatch.setattr(conversation_retention_tasks, "RUN_BUDGET_SECONDS", 900)
    monkeypatch.setattr(conversation_retention_tasks, "clock", lambda: next(ticks))
    old = [await chats.chat(_PAST) for _ in range(2)]

    async with captured_wide_event() as event:
        assert (await drop_expired_tool_outputs({})).startswith("entries=4 ")
    assert event["tool_output_retention"]["out_of_time"] is False
    assert [row.outputs_dropped for row in await chats.stored(*old)] == [True] * 4


async def test_an_entry_committed_exactly_at_the_cutoff_is_not_yet_listed(chats: Chats) -> None:
    doc = await chats.chat()
    cutoff = datetime.now(UTC)
    await chats.execute(
        "UPDATE conversation_entries SET at = :at WHERE conversation_id = :c",
        at=cutoff,
        c=doc.conversation_id,
    )

    assert await tool_output_retention_repository.list_unswept(cutoff, 10) == []


@pytest.fixture
async def scans_in_heap_order(chats: Chats) -> AsyncIterator[None]:
    """Keep the planner off every index, so rows come back as stored unless the query orders them."""
    for setting in ("enable_indexscan", "enable_bitmapscan", "enable_indexonlyscan"):
        await chats.execute(
            "DO $$ BEGIN EXECUTE format('ALTER DATABASE %I SET " + setting + " = off',"
            " current_database()); END $$"
        )
    yield
    for setting in ("enable_indexscan", "enable_bitmapscan", "enable_indexonlyscan"):
        await chats.execute(
            "DO $$ BEGIN EXECUTE format('ALTER DATABASE %I RESET " + setting + "',"
            " current_database()); END $$"
        )


@pytest.mark.usefixtures("scans_in_heap_order")
async def test_unswept_entries_come_oldest_first_whatever_order_they_were_stored_in(
    chats: Chats,
) -> None:
    newer, older = await chats.chat(_PAST), await chats.chat(_PAST + timedelta(days=5))

    page = await tool_output_retention_repository.list_unswept(datetime.now(UTC), 10)

    oldest_two = {row.id for row in page[:2]}
    assert oldest_two == {row.id for row in await chats.stored(older)}
    assert len(page) == len(await chats.stored(older, newer))


async def test_a_cut_entry_is_written_once_and_never_rewritten(chats: Chats) -> None:
    await chats.chat(_PAST)
    page = await tool_output_retention_repository.list_unswept(datetime.now(UTC), 10)

    first = await tool_output_retention_repository.store_cut(page)
    again = await tool_output_retention_repository.store_cut(page)

    assert first == {row.id for row in page}
    assert again == frozenset()
