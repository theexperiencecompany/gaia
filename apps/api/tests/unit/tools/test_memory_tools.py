"""Unit tests for app.agents.tools.memory_tools.

The memory engine is mocked at the facade boundary; the payload shaping,
truncation, doc-type resolution and message formatting under test are real.
The memory_data payloads asserted here are the frontend tool-card contract
documented at the top of the module under test.
"""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date as date_type, datetime
import re
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
import pytest

from app.agents.tools.memory_tools import (
    _ADD_OUTCOMES,
    _cap,
    _document_payload,
    _entry_payload,
    _episode_payload,
    _format_entry_line,
    _hits_to_episode_payloads,
    _resolve_doc_type,
    _stream_memory_data,
    add_memory,
    forget_memory,
    get_journal,
    read_memory_document,
    search_conversations,
    search_journal,
    search_memory,
    tools,
    update_memory,
    update_memory_document,
)
from app.constants import memory as memory_constants
from app.constants.memory import (
    CHAT_MORE_RESULTS_NOTE,
    CHAT_NOTHING_NEW_NOTE,
    CHAT_RESULTS_NOTE,
    CHAT_SEARCHED_ENOUGH_NOTE,
    CHAT_SEARCHES_PER_REPLY,
    FREE_MEMORY_FACT_LIMIT,
    MEMORY_DOC_FILENAMES,
    MEMORY_TOOL_CONTENT_MAX_CHARS,
    MEMORY_TOOL_DOCUMENT_MAX_CHARS,
    MemoryDocType,
    MemorySourceType,
    ReconcileOutcome,
)
from app.db.memory_scope import EVERYTHING, RecallScope, TimeWindow
from app.memory.forgetting import Forgotten
from app.memory.ingestion import MemoryLimitReachedError
from app.memory.management import MemoryNotFoundError
from app.memory.retrieval import EpisodeHit, RecalledChat
from app.models.agent_models import RunUserMissingError
from app.models.memory_card_models import MemoryForgetCard
from app.models.memory_models import (
    MemoryDocument,
    MemoryEntry,
    MemoryEpisode,
    MemoryEpisodeEntry,
    MemoryEpisodesResponse,
    MemorySearchResult,
)
from tests.helpers import captured_wide_event, last_await
from tests.tool_helpers import tool_coroutine

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

FAKE_USER_ID = "507f1f77bcf86cd799439011"

MODULE = "app.agents.tools.memory_tools"


def _make_config(user_id: str = FAKE_USER_ID) -> dict[str, Any]:
    """Return a minimal RunnableConfig-like dict naming the run user."""
    return {"configurable": {"user_id": user_id}, "metadata": {"user_id": user_id}}


def _make_config_no_user() -> dict[str, Any]:
    """Config with no user_id to trigger auth errors."""
    return {"metadata": {}}


def _make_memory_entry(
    memory_id: str = "mem-1",
    content: str = "Test memory",
    score: float = 0.95,
) -> MemoryEntry:
    """Create a real MemoryEntry for use in test results."""
    return MemoryEntry(
        id=memory_id,
        content=content,
        relevance_score=score,
    )


def _make_document(
    doc_type: MemoryDocType = MemoryDocType.USER_MD,
    content: str = "# About the user\nLikes coffee.",
    version: int = 3,
) -> MemoryDocument:
    return MemoryDocument(
        doc_type=doc_type,
        content=content,
        version=version,
        updated_at=datetime(2026, 3, 12, 9, 30, tzinfo=UTC),
    )


@pytest.fixture
def stream() -> Iterator[MagicMock]:
    """Capture the memory_data events the tools emit to the frontend."""
    writer = MagicMock()
    with patch(f"{MODULE}.current_stream_writer", return_value=writer):
        yield writer


_FORGET_CARD = MemoryForgetCard(about="Sam is allergic to peanuts", message="Forgotten")


def _journal_json(hits: list[EpisodeHit]) -> list[dict[str, Any]]:
    return [day.model_dump(mode="json") for day in _hits_to_episode_payloads(hits)]


def _payloads(stream: MagicMock) -> list[dict[str, Any]]:
    return [call.args[0]["memory_data"] for call in stream.call_args_list]


# ---------------------------------------------------------------------------
# _stream_memory_data
# ---------------------------------------------------------------------------


class TestStreamMemoryData:
    def test_wraps_the_payload_under_the_registry_key(self, stream: MagicMock) -> None:
        _stream_memory_data(_FORGET_CARD)
        stream.assert_called_once_with(
            {
                "memory_data": {
                    "action": "forget",
                    "about": "Sam is allergic to peanuts",
                    "message": "Forgotten",
                }
            }
        )

    def test_outside_a_graph_run_it_is_a_silent_no_op(self) -> None:
        # Real langgraph raises RuntimeError here; a tool called from a script,
        # a worker or a test must not blow up because nobody is streaming.
        _stream_memory_data(_FORGET_CARD)

    def test_a_non_runtime_error_is_not_swallowed(self) -> None:
        with (
            patch(f"{MODULE}.current_stream_writer", side_effect=ValueError("boom")),
            pytest.raises(ValueError),
        ):
            _stream_memory_data(_FORGET_CARD)


# ---------------------------------------------------------------------------
# _cap
# ---------------------------------------------------------------------------


class TestCap:
    def test_text_at_the_limit_is_untouched(self) -> None:
        text = "x" * 10
        assert _cap(text, 10) == text

    def test_text_one_over_the_limit_is_truncated_to_exactly_the_limit(self) -> None:
        capped = _cap("x" * 11, 10)
        assert len(capped) == 10
        assert capped == "x" * 7 + "..."

    def test_empty_text_is_returned_as_is(self) -> None:
        assert _cap("", 10) == ""

    def test_unicode_is_truncated_by_character_not_byte(self) -> None:
        capped = _cap("é" * 11, 10)
        assert len(capped) == 10
        assert capped == "é" * 7 + "..."


# ---------------------------------------------------------------------------
# _entry_payload / _episode_payload / _document_payload
# ---------------------------------------------------------------------------


class TestEntryPayload:
    def test_serializes_json_mode_with_snake_case_keys(self) -> None:
        entry = MemoryEntry(id="mem-1", content="short", category_path="work/gaia")
        payload = _entry_payload(entry).model_dump(mode="json")
        assert payload["id"] == "mem-1"
        assert payload["category_path"] == "work/gaia"
        # mode="json" — datetimes/enums must already be JSON-native.
        assert payload["source_type"] == MemorySourceType.CONVERSATION.value

    def test_long_content_is_capped_for_the_frontend(self) -> None:
        entry = MemoryEntry(id="m", content="x" * (MEMORY_TOOL_CONTENT_MAX_CHARS + 50))
        payload = _entry_payload(entry).model_dump(mode="json")
        assert len(payload["content"]) == MEMORY_TOOL_CONTENT_MAX_CHARS
        assert payload["content"].endswith("...")

    def test_capping_does_not_mutate_the_source_entry(self) -> None:
        entry = MemoryEntry(id="m", content="x" * (MEMORY_TOOL_CONTENT_MAX_CHARS + 50))
        _entry_payload(entry)
        assert len(entry.content) == MEMORY_TOOL_CONTENT_MAX_CHARS + 50


class TestEpisodePayload:
    def test_maps_entries_and_summary(self) -> None:
        episode = MemoryEpisode(
            date="2026-03-12",
            entries=[MemoryEpisodeEntry(time="09:30", text="shipped", source="conversation")],
            summary="a good day",
        )
        assert _episode_payload(episode).model_dump(mode="json") == {
            "date": "2026-03-12",
            "entries": [{"time": "09:30", "text": "shipped", "source": "conversation"}],
            "summary": "a good day",
        }

    def test_absent_summary_stays_null(self) -> None:
        episode = MemoryEpisode(date="2026-03-12", entries=[], summary=None)
        assert _episode_payload(episode).summary is None

    def test_long_entry_text_and_summary_are_capped(self) -> None:
        long = "x" * (MEMORY_TOOL_CONTENT_MAX_CHARS + 50)
        episode = MemoryEpisode(
            date="2026-03-12",
            entries=[MemoryEpisodeEntry(time="09:30", text=long, source="email")],
            summary=long,
        )
        payload = _episode_payload(episode).model_dump(mode="json")
        assert len(payload["entries"][0]["text"]) == MEMORY_TOOL_CONTENT_MAX_CHARS
        assert len(payload["summary"]) == MEMORY_TOOL_CONTENT_MAX_CHARS


class TestDocumentPayload:
    def test_serializes_the_document_contract(self) -> None:
        assert _document_payload(_make_document()).model_dump(mode="json") == {
            "doc_type": "user_md",
            "content": "# About the user\nLikes coffee.",
            "version": 3,
            "updated_at": "2026-03-12T09:30:00+00:00",
        }

    def test_content_uses_the_larger_document_cap(self) -> None:
        # A document must NOT be squeezed to the 400-char memory cap.
        content = "x" * (MEMORY_TOOL_CONTENT_MAX_CHARS + 100)
        payload = _document_payload(_make_document(content=content)).model_dump(mode="json")
        assert payload["content"] == content

    def test_oversized_document_is_capped(self) -> None:
        content = "x" * (MEMORY_TOOL_DOCUMENT_MAX_CHARS + 10)
        payload = _document_payload(_make_document(content=content)).model_dump(mode="json")
        assert len(payload["content"]) == MEMORY_TOOL_DOCUMENT_MAX_CHARS


# ---------------------------------------------------------------------------
# _hits_to_episode_payloads
# ---------------------------------------------------------------------------


class TestHitsToEpisodePayloads:
    def test_no_hits_produce_no_days(self) -> None:
        assert _hits_to_episode_payloads([]) == []

    def test_groups_hits_of_the_same_day_into_one_entry_list(self) -> None:
        day = date_type(2026, 3, 12)
        payloads = _journal_json(
            [
                EpisodeHit(date=day, text="morning", time="09:30"),
                EpisodeHit(date=day, text="evening", time="18:00"),
            ]
        )
        assert payloads == [
            {
                "date": "2026-03-12",
                "entries": [
                    {"time": "09:30", "text": "morning", "source": None},
                    {"time": "18:00", "text": "evening", "source": None},
                ],
                "summary": None,
            }
        ]

    def test_a_timeless_hit_becomes_the_day_summary(self) -> None:
        day = date_type(2026, 3, 12)
        payloads = _journal_json(
            [
                EpisodeHit(date=day, text="a quiet day", time=None),
                EpisodeHit(date=day, text="shipped", time="09:30"),
            ]
        )
        assert payloads[0]["summary"] == "a quiet day"
        assert [entry["text"] for entry in payloads[0]["entries"]] == ["shipped"]

    def test_days_are_returned_newest_first(self) -> None:
        payloads = _journal_json(
            [
                EpisodeHit(date=date_type(2025, 1, 1), text="old", time="09:00"),
                EpisodeHit(date=date_type(2026, 3, 12), text="new", time="09:00"),
                EpisodeHit(date=date_type(2025, 6, 1), text="mid", time="09:00"),
            ]
        )
        assert [payload["date"] for payload in payloads] == [
            "2026-03-12",
            "2025-06-01",
            "2025-01-01",
        ]

    def test_dates_are_serialized_as_iso_strings(self) -> None:
        payloads = _journal_json([EpisodeHit(date=date_type(2026, 3, 12), text="t", time="09:00")])
        assert payloads[0]["date"] == "2026-03-12"

    def test_long_hit_text_is_capped(self) -> None:
        long = "x" * (MEMORY_TOOL_CONTENT_MAX_CHARS + 50)
        payloads = _journal_json([EpisodeHit(date=date_type(2026, 3, 12), text=long, time="09:00")])
        assert len(payloads[0]["entries"][0]["text"]) == MEMORY_TOOL_CONTENT_MAX_CHARS


# ---------------------------------------------------------------------------
# _format_entry_line
# ---------------------------------------------------------------------------


class TestFormatEntryLine:
    def test_includes_id_folder_date_and_score(self) -> None:
        entry = MemoryEntry(
            id="mem-1",
            content="Likes coffee",
            category_path="food",
            mentioned_at=datetime(2026, 3, 12, 9, 30, tzinfo=UTC),
            relevance_score=0.9512,
        )
        assert _format_entry_line(2, entry) == (
            "2. Likes coffee [mentioned 2026-03-12]\n   (id: mem-1, folder: food, score: 0.95)"
        )

    def test_falls_back_to_created_at_when_never_mentioned(self) -> None:
        entry = MemoryEntry(
            id="mem-1",
            content="c",
            created_at=datetime(2025, 1, 2, tzinfo=UTC),
            relevance_score=None,
        )
        assert "[mentioned 2025-01-02]" in _format_entry_line(1, entry)

    def test_mentioned_at_wins_over_created_at(self) -> None:
        entry = MemoryEntry(
            id="mem-1",
            content="c",
            created_at=datetime(2025, 1, 2, tzinfo=UTC),
            mentioned_at=datetime(2026, 3, 12, tzinfo=UTC),
        )
        assert "[mentioned 2026-03-12]" in _format_entry_line(1, entry)

    def test_undated_entry_omits_the_date_field(self) -> None:
        entry = MemoryEntry(id="mem-1", content="c")
        line = _format_entry_line(1, entry)
        assert "[mentioned" not in line

    @pytest.mark.regression
    def test_when_it_happened_and_what_it_replaced_reach_the_agent(self) -> None:
        """The agent saw only the day a fact was mentioned, so "when is the flight" had no answer."""
        entry = MemoryEntry(
            id="mem-1",
            content="Sam flies to Lisbon",
            occurred_start=datetime(2027, 1, 9, tzinfo=UTC),
            previous_content="Sam flies to Porto",
        )
        line = _format_entry_line(1, entry)
        assert "[occurred 2027-01-09]" in line
        assert "[previously: Sam flies to Porto]" in line

    def test_missing_score_omits_the_score_field(self) -> None:
        entry = MemoryEntry(id="mem-1", content="c", relevance_score=None)
        assert "score:" not in _format_entry_line(1, entry)

    def test_zero_score_is_still_rendered(self) -> None:
        # 0.0 is falsy — an `if entry.relevance_score:` check would drop it.
        entry = MemoryEntry(id="mem-1", content="c", relevance_score=0.0)
        assert "score: 0.00" in _format_entry_line(1, entry)


# ---------------------------------------------------------------------------
# _resolve_doc_type
# ---------------------------------------------------------------------------


class TestResolveDocType:
    @pytest.mark.parametrize("doc_type", list(MemoryDocType))
    def test_every_canonical_enum_value_resolves(self, doc_type: MemoryDocType) -> None:
        assert _resolve_doc_type(doc_type.value) is doc_type

    @pytest.mark.parametrize(
        ("filename", "doc_type"), [(name, kind) for kind, name in MEMORY_DOC_FILENAMES.items()]
    )
    def test_every_friendly_filename_resolves(self, filename: str, doc_type: MemoryDocType) -> None:
        assert _resolve_doc_type(filename.removesuffix(".md")) is doc_type
        assert _resolve_doc_type(filename) is doc_type

    @pytest.mark.parametrize("raw", ["  USER  ", "User.MD", "\tuser\n", "USER_MD"])
    def test_case_whitespace_and_extension_are_normalized(self, raw: str) -> None:
        assert _resolve_doc_type(raw) is MemoryDocType.USER_MD

    @pytest.mark.parametrize("raw", ["", "   ", "profile", "users", "user.txt", ".md"])
    def test_unknown_names_resolve_to_none(self, raw: str) -> None:
        assert _resolve_doc_type(raw) is None

    @pytest.mark.regression
    @pytest.mark.parametrize("doc_tool", [read_memory_document, update_memory_document])
    def test_the_doc_type_argument_offers_exactly_the_resolvable_documents(
        self, doc_tool: BaseTool
    ) -> None:
        description = doc_tool.args["doc_type"]["description"]
        offered = set(re.findall(r"'([^']+)'", description))
        friendly = {name.removesuffix(".md") for name in MEMORY_DOC_FILENAMES.values()}
        assert offered == friendly
        assert all(_resolve_doc_type(name) is not None for name in offered)


# ---------------------------------------------------------------------------
# module wiring
# ---------------------------------------------------------------------------


class TestModuleWiring:
    def test_every_reconcile_outcome_has_a_frontend_label(self) -> None:
        # add_memory does an unguarded _ADD_OUTCOMES[outcome] lookup: a new
        # ReconcileOutcome without a label would KeyError at runtime.
        assert set(_ADD_OUTCOMES) == set(ReconcileOutcome)

    def test_exported_tool_list_matches_the_defined_tools(self) -> None:
        assert [tool.name for tool in tools] == [
            "add_memory",
            "search_memory",
            "update_memory",
            "forget_memory",
            "search_journal",
            "search_conversations",
            "get_journal",
            "read_memory_document",
            "update_memory_document",
        ]


# ---------------------------------------------------------------------------
# Tests: add_memory
# ---------------------------------------------------------------------------


class TestAddMemoryAtTheCap:
    async def test_someone_without_pro_sees_the_card_and_hears_nothing_was_saved(
        self, stream: MagicMock
    ) -> None:
        full = AsyncMock(side_effect=MemoryLimitReachedError(FREE_MEMORY_FACT_LIMIT))
        with patch(f"{MODULE}.memory_engine.retain_single", full):
            result = await tool_coroutine(add_memory)(config=_make_config(), content="likes tea")

        assert result.startswith(
            f"Memory limit reached: without Pro, GAIA keeps up to {FREE_MEMORY_FACT_LIMIT} "
            "memories, and this user's memory is full. The new fact was NOT saved."
        )
        [event] = [call.args[0] for call in stream.call_args_list]
        assert event["tool_data"]["data"]["message"] == (
            f"Without Pro, GAIA keeps up to {FREE_MEMORY_FACT_LIMIT} memories, and they are all "
            "used. Everything already saved keeps working. Upgrade to Pro for unlimited memories."
        )


class TestAddMemory:
    """Tests for the add_memory tool."""

    @staticmethod
    def _retained(entry: MemoryEntry, outcome: ReconcileOutcome) -> MagicMock:
        retained = MagicMock()
        retained.entry = entry
        retained.outcome = outcome
        return retained

    @patch(f"{MODULE}.memory_engine")
    async def test_happy_path(
        self,
        mock_engine: MagicMock,
    ) -> None:
        """Successful memory storage returns the ID and folder."""
        stored = MemoryEntry(
            id="mem-1",
            content="User likes coffee",
            category_path="food-preferences",
        )
        mock_engine.retain_single = AsyncMock(
            return_value=self._retained(stored, ReconcileOutcome.NEW)
        )

        result = await tool_coroutine(add_memory, str)(
            config=_make_config(),
            content="User likes coffee",
        )

        assert "mem-1" in result
        assert "food-preferences" in result
        mock_engine.retain_single.assert_awaited_once_with(
            FAKE_USER_ID,
            "User likes coffee",
            category_path=None,
            source_type=MemorySourceType.TOOL,
        )

    @patch(f"{MODULE}.memory_engine")
    async def test_explicit_folder_is_forwarded_to_the_engine(self, mock_engine: MagicMock) -> None:
        stored = MemoryEntry(id="mem-1", content="c", category_path="work/gaia")
        mock_engine.retain_single = AsyncMock(
            return_value=self._retained(stored, ReconcileOutcome.NEW)
        )

        await tool_coroutine(add_memory, str)(
            config=_make_config(), content="c", folder="work/gaia"
        )

        assert last_await(mock_engine.retain_single).kwargs["category_path"] == "work/gaia"

    @pytest.mark.parametrize(
        ("outcome", "expected_label", "expected_phrase"),
        [
            (ReconcileOutcome.NEW, "new", "Memory stored under"),
            (ReconcileOutcome.UPDATES, "updated", "Updated an existing memory"),
            (ReconcileOutcome.EXTENDS, "extended", "extending a related memory"),
            (ReconcileOutcome.DUPLICATE, "duplicate", "Already known"),
        ],
    )
    @patch(f"{MODULE}.memory_engine")
    async def test_each_reconcile_outcome_has_its_own_message(
        self,
        mock_engine: MagicMock,
        outcome: ReconcileOutcome,
        expected_label: str,
        expected_phrase: str,
        stream: MagicMock,
    ) -> None:
        stored = MemoryEntry(id="mem-1", content="c", category_path="work")
        mock_engine.retain_single = AsyncMock(return_value=self._retained(stored, outcome))

        result = await tool_coroutine(add_memory, str)(config=_make_config(), content="c")

        assert expected_phrase in result
        payload = _payloads(stream)[0]
        assert payload["outcome"] == expected_label
        assert payload["message"] in result

    @patch(f"{MODULE}.memory_engine")
    async def test_streams_the_add_payload_contract(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        stored = MemoryEntry(id="mem-1", content="c", category_path="work/gaia")
        mock_engine.retain_single = AsyncMock(
            return_value=self._retained(stored, ReconcileOutcome.NEW)
        )

        await tool_coroutine(add_memory, str)(config=_make_config(), content="c")

        payload = _payloads(stream)[0]
        assert payload["action"] == "add"
        assert payload["folder"] == "work/gaia"
        assert [memory["id"] for memory in payload["memories"]] == ["mem-1"]

    async def test_no_user_id_is_refused(self) -> None:
        with pytest.raises(RunUserMissingError):
            await tool_coroutine(add_memory, str)(
                config=_make_config_no_user(),
                content="data",
            )

    async def test_no_config_is_refused(self) -> None:
        with pytest.raises(RunUserMissingError):
            await tool_coroutine(add_memory, str)(
                config={},
                content="data",
            )

    @patch(f"{MODULE}.memory_engine")
    async def test_missing_user_id_never_touches_the_engine(self, mock_engine: MagicMock) -> None:
        mock_engine.retain_single = AsyncMock()

        with pytest.raises(RunUserMissingError):
            await tool_coroutine(add_memory, str)(config=_make_config_no_user(), content="data")

        mock_engine.retain_single.assert_not_awaited()

    @patch(f"{MODULE}.memory_engine")
    async def test_store_failure_returns_error_message(
        self,
        mock_engine: MagicMock,
    ) -> None:
        """When the engine raises an exception, tool returns a failure message."""
        mock_engine.retain_single = AsyncMock(side_effect=Exception("storage failed"))

        result = await tool_coroutine(add_memory, str)(
            config=_make_config(),
            content="data",
        )

        assert "Error storing memory" in result
        assert "storage failed" in result

    @patch(f"{MODULE}.memory_engine")
    async def test_store_failure_streams_nothing_to_the_frontend(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.retain_single = AsyncMock(side_effect=RuntimeError("db down"))

        await tool_coroutine(add_memory, str)(config=_make_config(), content="data")

        stream.assert_not_called()


# ---------------------------------------------------------------------------
# Tests: search_memory
# ---------------------------------------------------------------------------


class TestSearchDates:
    """since and until, shared by the three search tools."""

    MARCH = TimeWindow(date_type(2026, 3, 1), date_type(2026, 3, 31))

    @patch(f"{MODULE}.memory_engine")
    async def test_every_search_tool_passes_the_dates_on(self, mock_engine: MagicMock) -> None:
        mock_engine.recall = AsyncMock(return_value=MemorySearchResult(memories=[], total_count=0))
        mock_engine.recall_episodes = AsyncMock(return_value=[])
        mock_engine.recall_chats = AsyncMock(return_value=[])
        for search in (search_memory, search_journal, search_conversations):
            read = {"messages": []} if search is search_conversations else {}
            await tool_coroutine(search, str)(
                config=_make_config(),
                query="the trip",
                since="2026-03-01",
                until="2026-03-31",
                **read,
            )

        assert last_await(mock_engine.recall).kwargs["scope"] == RecallScope(window=self.MARCH)
        assert last_await(mock_engine.recall_episodes).kwargs["window"] == self.MARCH
        # Nothing found on the dates asked for is looked for on every other day after.
        asked = mock_engine.recall_chats.await_args_list
        assert [each.kwargs["window"] for each in asked] == [self.MARCH, TimeWindow()]
        assert asked[0].args == asked[1].args
        assert asked[1].args[1] == "the trip"

    @pytest.mark.parametrize(
        ("since", "until", "message"),
        [
            ("last week", None, "since and until must be dates written as YYYY-MM-DD"),
            (None, "2026-02-30", "since and until must be dates written as YYYY-MM-DD"),
            ("2026-03-02", "2026-03-01", "since must not be after until"),
        ],
    )
    @patch(f"{MODULE}.memory_engine")
    async def test_a_date_the_tool_cannot_use_is_refused_with_the_reason(
        self, mock_engine: MagicMock, since: str | None, until: str | None, message: str
    ) -> None:
        with pytest.raises(ValueError, match=f"^{message}$"):
            await tool_coroutine(search_memory, str)(
                config=_make_config(), query="q", since=since, until=until
            )

    @patch(f"{MODULE}.memory_engine")
    async def test_one_day_can_be_searched(self, mock_engine: MagicMock) -> None:
        said = RecalledChat(datetime(2026, 3, 1, 9, 0), said=["hi"], whole=True, exchanges=[])
        mock_engine.recall_chats = AsyncMock(return_value=[said])
        await tool_coroutine(search_conversations, str)(
            config=_make_config(), messages=[], query="q", since="2026-03-01", until="2026-03-01"
        )

        day = date_type(2026, 3, 1)
        assert last_await(mock_engine.recall_chats).kwargs["window"] == TimeWindow(day, day)


class TestSearchMemory:
    """Tests for the search_memory tool."""

    @patch(f"{MODULE}.memory_engine")
    async def test_happy_path(
        self,
        mock_engine: MagicMock,
    ) -> None:
        """Successful search returns formatted results."""
        memories = [
            _make_memory_entry("mem-1", "Likes coffee", 0.95),
            _make_memory_entry("mem-2", "Works at ACME", 0.80),
        ]
        mock_engine.recall = AsyncMock(
            return_value=MemorySearchResult(memories=memories, total_count=2)
        )

        result = await tool_coroutine(search_memory, str)(
            config=_make_config(),
            query="coffee",
        )

        assert "Likes coffee" in result
        assert "Works at ACME" in result
        assert "0.95" in result
        mock_engine.recall.assert_awaited_once_with(
            FAKE_USER_ID, "coffee", limit=5, scope=EVERYTHING
        )

    @patch(f"{MODULE}.memory_engine")
    async def test_custom_limit(
        self,
        mock_engine: MagicMock,
    ) -> None:
        """Custom limit is passed to service."""
        mock_engine.recall = AsyncMock(return_value=MemorySearchResult(memories=[], total_count=0))

        await tool_coroutine(search_memory, str)(
            config=_make_config(),
            query="anything",
            limit=10,
        )

        call_kwargs = mock_engine.recall.call_args.kwargs
        assert call_kwargs["limit"] == 10

    @patch(f"{MODULE}.memory_engine")
    async def test_zero_limit_falls_back_to_the_engine_default(
        self, mock_engine: MagicMock
    ) -> None:
        from app.constants.memory import DEFAULT_RECALL_LIMIT

        mock_engine.recall = AsyncMock(return_value=MemorySearchResult(memories=[], total_count=0))

        await tool_coroutine(search_memory, str)(config=_make_config(), query="q", limit=0)

        assert last_await(mock_engine.recall).kwargs["limit"] == DEFAULT_RECALL_LIMIT

    @patch(f"{MODULE}.memory_engine")
    async def test_no_results(
        self,
        mock_engine: MagicMock,
    ) -> None:
        """Empty search results returns appropriate message."""
        mock_engine.recall = AsyncMock(return_value=MemorySearchResult(memories=[], total_count=0))

        result = await tool_coroutine(search_memory, str)(
            config=_make_config(),
            query="nonexistent",
        )

        assert "No matching memories found" in result

    @patch(f"{MODULE}.memory_engine")
    async def test_folder_scope_appears_in_the_message_and_the_query(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.recall = AsyncMock(return_value=MemorySearchResult(memories=[], total_count=0))

        result = await tool_coroutine(search_memory, str)(
            config=_make_config(), query="q", folder="relationships"
        )

        assert "in 'relationships'" in result
        assert last_await(mock_engine.recall).kwargs["scope"] == RecallScope(folder="relationships")
        assert _payloads(stream)[0]["folder"] == "relationships"

    @patch(f"{MODULE}.memory_engine")
    async def test_streams_the_search_payload_contract(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.recall = AsyncMock(
            return_value=MemorySearchResult(
                memories=[_make_memory_entry("mem-1", "Likes coffee", 0.9)], total_count=1
            )
        )

        await tool_coroutine(search_memory, str)(config=_make_config(), query="coffee")

        payload = _payloads(stream)[0]
        assert payload["action"] == "search"
        assert payload["query"] == "coffee"
        assert payload["folder"] is None
        assert [memory["content"] for memory in payload["memories"]] == ["Likes coffee"]

    @patch(f"{MODULE}.memory_engine")
    async def test_empty_search_still_streams_an_event(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.recall = AsyncMock(return_value=MemorySearchResult(memories=[], total_count=0))

        await tool_coroutine(search_memory, str)(config=_make_config(), query="q")

        assert _payloads(stream)[0]["memories"] == []

    async def test_no_user_id_is_refused(self) -> None:
        with pytest.raises(RunUserMissingError):
            await tool_coroutine(search_memory, str)(
                config=_make_config_no_user(),
                query="test",
            )

    async def test_no_config_is_refused(self) -> None:
        with pytest.raises(RunUserMissingError):
            await tool_coroutine(search_memory, str)(
                config={},
                query="test",
            )

    @patch(f"{MODULE}.memory_engine")
    async def test_engine_failure_propagates(self, mock_engine: MagicMock) -> None:
        # Unlike add_memory, a failed recall must NOT be reported to the model
        # as a plain string — a swallowed failure reads as "you have no
        # memories about that", which is a wrong answer, not a degraded one.
        mock_engine.recall = AsyncMock(side_effect=RuntimeError("vector store down"))

        with pytest.raises(RuntimeError, match="vector store down"):
            await tool_coroutine(search_memory, str)(config=_make_config(), query="q")

    @patch(f"{MODULE}.memory_engine")
    async def test_memory_without_score_omits_score(
        self,
        mock_engine: MagicMock,
    ) -> None:
        """Memories without relevance_score don't show score in output."""
        memory = MemoryEntry(
            id="mem-1",
            content="No score memory",
            relevance_score=None,
        )
        mock_engine.recall = AsyncMock(
            return_value=MemorySearchResult(memories=[memory], total_count=1)
        )

        result = await tool_coroutine(search_memory, str)(
            config=_make_config(),
            query="test",
        )

        assert "No score memory" in result
        assert "score:" not in result

    @patch(f"{MODULE}.memory_engine")
    async def test_multiple_results_numbered(
        self,
        mock_engine: MagicMock,
    ) -> None:
        """Results are numbered sequentially in the output."""
        memories = [
            _make_memory_entry("m1", "First", 0.9),
            _make_memory_entry("m2", "Second", 0.8),
            _make_memory_entry("m3", "Third", 0.7),
        ]
        mock_engine.recall = AsyncMock(
            return_value=MemorySearchResult(memories=memories, total_count=3)
        )

        result = await tool_coroutine(search_memory, str)(
            config=_make_config(),
            query="all",
        )

        assert "1." in result
        assert "2." in result
        assert "3." in result


# ---------------------------------------------------------------------------
# Tests: update_memory
# ---------------------------------------------------------------------------


class TestUpdateMemory:
    @patch(f"{MODULE}.memory_engine")
    async def test_returns_the_new_version_and_id(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        updated = MemoryEntry(id="mem-2", content="new", category_path="home", version=2)
        mock_engine.update_memory = AsyncMock(return_value=updated)

        result = await tool_coroutine(update_memory, str)(
            config=_make_config(), memory_id="mem-1", new_content="new"
        )

        assert "v2" in result
        assert "home" in result
        assert "New ID: mem-2" in result
        mock_engine.update_memory.assert_awaited_once_with(FAKE_USER_ID, "mem-1", "new")

    @patch(f"{MODULE}.memory_engine")
    async def test_streams_the_update_payload_contract(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        updated = MemoryEntry(id="mem-2", content="new", version=2)
        mock_engine.update_memory = AsyncMock(return_value=updated)

        await tool_coroutine(update_memory, str)(
            config=_make_config(), memory_id="mem-1", new_content="new"
        )

        payload = _payloads(stream)[0]
        assert payload["action"] == "update"
        assert [memory["id"] for memory in payload["memories"]] == ["mem-2"]

    @patch(f"{MODULE}.memory_engine")
    async def test_an_unknown_id_raises_instead_of_returning_a_readable_error(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        # An error STRING reads back to the model as an ordinary tool result:
        # it typo'd an id, saw "Error: ... not found", and told the user the
        # memory had been corrected. Raising is what stops that.
        mock_engine.update_memory = AsyncMock(side_effect=MemoryNotFoundError("gone"))

        with pytest.raises(MemoryNotFoundError):
            await tool_coroutine(update_memory, str)(
                config=_make_config(), memory_id="gone", new_content="new"
            )

        stream.assert_not_called()

    async def test_missing_user_id_returns_error(self) -> None:
        with pytest.raises(RunUserMissingError):
            await tool_coroutine(update_memory, str)(
                config=_make_config_no_user(), memory_id="m", new_content="c"
            )

    @patch(f"{MODULE}.memory_engine")
    async def test_engine_failure_propagates(self, mock_engine: MagicMock) -> None:
        mock_engine.update_memory = AsyncMock(side_effect=RuntimeError("pg down"))

        with pytest.raises(RuntimeError, match="pg down"):
            await tool_coroutine(update_memory, str)(
                config=_make_config(), memory_id="m", new_content="c"
            )


# ---------------------------------------------------------------------------
# Tests: forget_memory
# ---------------------------------------------------------------------------


class TestForgetMemory:
    ABOUT = "Sam is allergic to peanuts"

    @patch(f"{MODULE}.memory_engine")
    async def test_says_and_shows_what_is_gone(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.forget_about = AsyncMock(
            return_value=Forgotten(notes=1, exchanges=2, journal_lines=3)
        )

        async with captured_wide_event() as event:
            result = await tool_coroutine(forget_memory, str)(
                config=_make_config(), about=self.ABOUT
            )

        assert event["user"] == {"id": FAKE_USER_ID}
        assert event["memory"] == {"operation": "delete", "success": True}
        assert event["memory_forget"] == {"notes": 1, "exchanges": 2, "journal_lines": 3}
        assert result == (
            "Forgotten: 1 notes, 2 past messages and 3 journal lines gave it away, and are gone."
        )
        mock_engine.forget_about.assert_awaited_once_with(FAKE_USER_ID, self.ABOUT)
        assert _payloads(stream) == [
            {"action": "forget", "about": self.ABOUT, "message": "Forgotten"}
        ]

    @patch(f"{MODULE}.memory_engine")
    async def test_nothing_kept_is_said_and_shows_no_card(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.forget_about = AsyncMock(return_value=Forgotten())

        result = await tool_coroutine(forget_memory, str)(config=_make_config(), about=self.ABOUT)

        assert result.startswith("Nothing is kept about that")
        stream.assert_not_called()

    async def test_missing_user_id_returns_error(self) -> None:
        with pytest.raises(RunUserMissingError):
            await tool_coroutine(forget_memory, str)(config=_make_config_no_user(), about="m")

    @patch(f"{MODULE}.memory_engine")
    async def test_engine_failure_propagates(self, mock_engine: MagicMock) -> None:
        mock_engine.forget_about = AsyncMock(side_effect=RuntimeError("pg down"))

        with pytest.raises(RuntimeError, match="pg down"):
            await tool_coroutine(forget_memory, str)(config=_make_config(), about="m")


# ---------------------------------------------------------------------------
# Tests: search_journal
# ---------------------------------------------------------------------------


class TestSearchJournal:
    @patch(f"{MODULE}.memory_engine")
    async def test_renders_entry_hits_with_their_time(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.recall_episodes = AsyncMock(
            return_value=[
                EpisodeHit(date=date_type(2026, 3, 12), text="shipped the API", time="09:30")
            ]
        )

        result = await tool_coroutine(search_journal, str)(config=_make_config(), query="shipped")

        assert "- 2026-03-12 09:30: shipped the API" in result
        mock_engine.recall_episodes.assert_awaited_once_with(
            FAKE_USER_ID, "shipped", window=TimeWindow()
        )

    @patch(f"{MODULE}.memory_engine")
    async def test_timeless_hit_is_labelled_a_day_summary(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.recall_episodes = AsyncMock(
            return_value=[EpisodeHit(date=date_type(2026, 3, 12), text="a quiet day", time=None)]
        )

        result = await tool_coroutine(search_journal, str)(config=_make_config(), query="quiet")

        assert "- 2026-03-12 (day summary): a quiet day" in result

    @patch(f"{MODULE}.memory_engine")
    async def test_day_count_reflects_distinct_days_not_hits(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        day = date_type(2026, 3, 12)
        mock_engine.recall_episodes = AsyncMock(
            return_value=[
                EpisodeHit(date=day, text="a", time="09:00"),
                EpisodeHit(date=day, text="b", time="18:00"),
            ]
        )

        result = await tool_coroutine(search_journal, str)(config=_make_config(), query="q")

        assert "Found journal activity on 1 days" in result

    @patch(f"{MODULE}.memory_engine")
    async def test_streams_the_journal_payload_contract(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.recall_episodes = AsyncMock(
            return_value=[EpisodeHit(date=date_type(2026, 3, 12), text="shipped", time="09:30")]
        )

        await tool_coroutine(search_journal, str)(config=_make_config(), query="shipped")

        payload = _payloads(stream)[0]
        assert payload["action"] == "journal"
        assert payload["query"] == "shipped"
        assert payload["episodes"][0]["date"] == "2026-03-12"

    @patch(f"{MODULE}.memory_engine")
    async def test_no_hits_reports_the_query_back(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.recall_episodes = AsyncMock(return_value=[])

        result = await tool_coroutine(search_journal, str)(config=_make_config(), query="nothing")

        assert result == "No journal entries matching 'nothing'."
        assert _payloads(stream)[0]["episodes"] == []

    async def test_missing_user_id_returns_error(self) -> None:
        with pytest.raises(RunUserMissingError):
            await tool_coroutine(search_journal, str)(config=_make_config_no_user(), query="q")

    @patch(f"{MODULE}.memory_engine")
    async def test_engine_failure_propagates(self, mock_engine: MagicMock) -> None:
        mock_engine.recall_episodes = AsyncMock(side_effect=RuntimeError("pg down"))

        with pytest.raises(RuntimeError, match="pg down"):
            await tool_coroutine(search_journal, str)(config=_make_config(), query="q")


# ---------------------------------------------------------------------------
# Tests: search_conversations
# ---------------------------------------------------------------------------


class TestSearchConversations:
    @patch(f"{MODULE}.memory_engine")
    async def test_each_chat_shows_when_it_was_what_was_said_and_what_matched(
        self, mock_engine: MagicMock
    ) -> None:
        moved = RecalledChat(
            datetime(2025, 1, 1, 9, 5),
            said=["I moved to Goa", "for work"],
            whole=True,
            exchanges=[],
        )
        hotel = RecalledChat(
            datetime(2026, 3, 12, 18, 30),
            said=["back to Goa"],
            whole=False,
            exchanges=["gaia: Casa Balthazar", "gaia: It has a pool"],
        )
        mock_engine.recall_chats = AsyncMock(return_value=[moved, hotel])

        result = await tool_coroutine(search_conversations, str)(
            config=_make_config(), messages=[], query="goa"
        )

        assert result == (
            f"{CHAT_RESULTS_NOTE}\n\n"
            "[2025-01-01 09:05]\nThe user said:\n- I moved to Goa\n- for work\n\n"
            "[2026-03-12 18:30]\nThe user said, among other things:\n- back to Goa\n"
            "From the conversation:\ngaia: Casa Balthazar\n...\ngaia: It has a pool"
        )
        mock_engine.recall_chats.assert_awaited_once_with(FAKE_USER_ID, "goa", window=TimeWindow())

    @staticmethod
    async def _ask_about_tuesday(mock_engine: MagicMock, *read: AnyMessage) -> str:
        """Search one day that nothing was said on, for something told three days later."""
        told_later = RecalledChat(
            datetime(2026, 3, 13, 9, 0),
            said=["lunch with Nadia on Tuesday"],
            whole=True,
            exchanges=[],
        )

        async def recall(_user: str, _query: str, *, window: TimeWindow) -> list[RecalledChat]:
            return [told_later] if window == TimeWindow() else []

        mock_engine.recall_chats = recall
        return await tool_coroutine(search_conversations, str)(
            config=_make_config(),
            messages=list(read),
            query="lunch on Tuesday",
            since="2026-03-10",
            until="2026-03-10",
        )

    @pytest.mark.regression
    @patch(f"{MODULE}.memory_engine")
    async def test_what_was_told_outside_the_dates_asked_for_is_found(
        self, mock_engine: MagicMock
    ) -> None:
        """Asked who they had lunch with on Tuesday, the search looked only at what was said that Tuesday."""
        # Read off the module: a marked test that imports a new name proves nothing on the base.
        assert await self._ask_about_tuesday(mock_engine) == (
            f"{memory_constants.CHAT_OTHER_DAYS_NOTE}\n\n{CHAT_RESULTS_NOTE}\n\n"
            "[2026-03-13 09:00]\nThe user said:\n- lunch with Nadia on Tuesday"
        )

    @patch(f"{MODULE}.memory_engine")
    async def test_dates_that_held_nothing_are_named_even_when_the_rest_was_read(
        self, mock_engine: MagicMock
    ) -> None:
        shown = ToolMessage(
            "The user said:\n- lunch with Nadia on Tuesday",
            name="search_conversations",
            tool_call_id="1",
        )

        assert await self._ask_about_tuesday(mock_engine, shown) == (
            f"{memory_constants.CHAT_OTHER_DAYS_NOTE}\n\n{CHAT_NOTHING_NEW_NOTE}"
        )

    @patch(f"{MODULE}.memory_engine")
    async def test_no_hits_reports_the_query_back(self, mock_engine: MagicMock) -> None:
        mock_engine.recall_chats = AsyncMock(return_value=[])

        result = await tool_coroutine(search_conversations, str)(
            config=_make_config(), messages=[], query="nothing"
        )

        assert result == "No past conversations matching 'nothing'."

    @patch(f"{MODULE}.memory_engine")
    async def test_never_streams_a_tool_card(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        # search_conversations is deliberately absent from the memory_data
        # contract — raw transcript text must not be pushed to the tool card.
        mock_engine.recall_chats = AsyncMock(
            return_value=[
                RecalledChat(datetime(2026, 3, 12), said=["text"], whole=True, exchanges=[])
            ]
        )

        async with captured_wide_event() as event:
            await tool_coroutine(search_conversations, str)(
                config=_make_config(), messages=[], query="q"
            )

        stream.assert_not_called()
        assert (event["memory"]["operation"], event["memory"]["result_count"]) == (
            "recall_chats",
            1,
        )

    @patch(f"{MODULE}.memory_engine")
    async def test_a_failed_search_is_recorded_as_one(self, mock_engine: MagicMock) -> None:
        mock_engine.recall_chats = AsyncMock(side_effect=RuntimeError("pg down"))

        async with captured_wide_event() as event:
            with pytest.raises(RuntimeError, match="pg down"):
                await tool_coroutine(search_conversations, str)(
                    config=_make_config(), messages=[], query="q"
                )

        assert event["memory"] == {"operation": "recall_chats", "success": False}
        (error,) = event["errors"]
        assert (error["msg"], error["operation"]) == ("memory_tool_failed", "recall_chats")

    async def test_missing_user_id_returns_error(self) -> None:
        with pytest.raises(RunUserMissingError):
            await tool_coroutine(search_conversations, str)(
                config=_make_config_no_user(), messages=[], query="q"
            )

    @patch(f"{MODULE}.memory_engine")
    async def test_engine_failure_propagates(self, mock_engine: MagicMock) -> None:
        mock_engine.recall_chats = AsyncMock(side_effect=RuntimeError("vector store down"))

        with pytest.raises(RuntimeError, match="vector store down"):
            await tool_coroutine(search_conversations, str)(
                config=_make_config(), messages=[], query="q"
            )


class TestSearchingTheChatsAgain:
    """A second search shows only what the first did not."""

    GOA = RecalledChat(
        datetime(2025, 1, 1, 9, 5), said=["I moved to Goa", "for work"], whole=True, exchanges=[]
    )

    @staticmethod
    def _read(text: str, tool: str = "search_conversations") -> ToolMessage:
        return ToolMessage(text, name=tool, tool_call_id="1")

    async def _search(
        self, mock_engine: MagicMock, chats: list[RecalledChat], *read: AnyMessage
    ) -> str:
        mock_engine.recall_chats = AsyncMock(return_value=chats)
        return await tool_coroutine(search_conversations, str)(
            config=_make_config(), messages=list(read), query="goa"
        )

    @patch(f"{MODULE}.memory_engine")
    async def test_what_was_read_is_left_out_and_the_rest_shown(
        self, mock_engine: MagicMock
    ) -> None:
        first = await self._search(mock_engine, [self.GOA])
        grown = replace(self.GOA, said=[*self.GOA.said, "work"], exchanges=["gaia: Casa Balthazar"])
        partly = RecalledChat(datetime(2026, 3, 12, 18, 30), ["back in Goa"], False, [])

        again = await self._search(mock_engine, [grown, partly], self._read(first))

        assert again == (
            f"{CHAT_MORE_RESULTS_NOTE}\n\n"
            "[2025-01-01 09:05]\nThe user said, among other things:\n- work\n"
            "From the conversation:\ngaia: Casa Balthazar\n\n"
            "[2026-03-12 18:30]\nThe user said, among other things:\n- back in Goa"
        )

    @patch(f"{MODULE}.memory_engine")
    async def test_a_chat_read_only_in_part_is_not_called_whole(
        self, mock_engine: MagicMock
    ) -> None:
        shown = self._read("The user said, among other things:\n- for work")

        again = await self._search(mock_engine, [self.GOA], shown)

        assert "The user said, among other things:\n- I moved to Goa" in again
        assert "- for work" not in again

    @patch(f"{MODULE}.memory_engine")
    async def test_an_exchange_already_read_is_not_shown_beside_a_new_message(
        self, mock_engine: MagicMock
    ) -> None:
        matched = replace(self.GOA, exchanges=["gaia: Casa Balthazar"])
        shown = self._read("From the conversation:\ngaia: Casa Balthazar")

        assert "Casa Balthazar" not in await self._search(mock_engine, [matched], shown)

    @patch(f"{MODULE}.memory_engine")
    async def test_it_says_when_nothing_is_new(self, mock_engine: MagicMock) -> None:
        matched = replace(self.GOA, exchanges=["gaia: Casa Balthazar"])
        first = await self._search(mock_engine, [matched])

        # Read over two searches: the last line of the one and the first of the next stay apart.
        reads = [self._read("- unrelated"), self._read(first), self._read("- more")]
        assert await self._search(mock_engine, [matched], *reads) == CHAT_NOTHING_NEW_NOTE

    @patch(f"{MODULE}.memory_engine")
    async def test_only_searches_of_the_chats_count_as_read(self, mock_engine: MagicMock) -> None:
        first = await self._search(mock_engine, [self.GOA])
        elsewhere = [self._read(first, "search_memory"), AIMessage(first)]

        assert await self._search(mock_engine, [self.GOA], *elsewhere) == first

    @patch(f"{MODULE}.memory_engine")
    async def test_a_reply_searches_only_so_often(self, mock_engine: MagicMock) -> None:
        looked = [self._read("- unrelated")] * CHAT_SEARCHES_PER_REPLY

        told = await self._search(mock_engine, [self.GOA], HumanMessage("where?"), *looked)

        assert told == CHAT_SEARCHED_ENOUGH_NOTE.format(searches=CHAT_SEARCHES_PER_REPLY)
        mock_engine.recall_chats.assert_not_awaited()

    @pytest.mark.parametrize("asked_after", [0, 1])
    @patch(f"{MODULE}.memory_engine")
    async def test_the_last_search_allowed_and_the_next_question_still_look(
        self, mock_engine: MagicMock, asked_after: int
    ) -> None:
        looked = [self._read("- unrelated")] * (CHAT_SEARCHES_PER_REPLY - 1 + asked_after)
        asked = [HumanMessage("and then?")] * asked_after

        told = await self._search(mock_engine, [self.GOA], HumanMessage("where?"), *looked, *asked)

        assert "- I moved to Goa" in told

    async def test_the_model_is_not_asked_for_what_it_has_read(self) -> None:
        assert set(
            convert_to_openai_tool(search_conversations)["function"]["parameters"]["properties"]
        ) == {"query", "since", "until"}


# ---------------------------------------------------------------------------
# Tests: get_journal
# ---------------------------------------------------------------------------


class TestGetJournal:
    @staticmethod
    def _response(episode: MemoryEpisode | None) -> MemoryEpisodesResponse:
        return MemoryEpisodesResponse(episodes=[episode] if episode else [])

    @patch(f"{MODULE}.memory_engine")
    async def test_renders_summary_and_entries_for_the_day(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        episode = MemoryEpisode(
            date="2026-03-12",
            entries=[
                MemoryEpisodeEntry(time="09:30", text="shipped", source="conversation"),
                MemoryEpisodeEntry(time="18:00", text="gym", source="conversation"),
            ],
            summary="a productive day",
        )
        mock_engine.get_episodes = AsyncMock(return_value=self._response(episode))

        result = await tool_coroutine(get_journal, str)(config=_make_config(), date="2026-03-12")

        assert "Journal for 2026-03-12 (2 entries)" in result
        assert "Summary: a productive day" in result
        assert "- 09:30 shipped" in result
        assert "- 18:00 gym" in result
        mock_engine.get_episodes.assert_awaited_once_with(
            FAKE_USER_ID, date_type(2026, 3, 12), date_type(2026, 3, 12)
        )

    @patch(f"{MODULE}.memory_engine")
    async def test_summary_only_day_is_rendered_without_entry_lines(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        episode = MemoryEpisode(date="2026-03-12", entries=[], summary="a quiet day")
        mock_engine.get_episodes = AsyncMock(return_value=self._response(episode))

        result = await tool_coroutine(get_journal, str)(config=_make_config(), date="2026-03-12")

        assert "Summary: a quiet day" in result
        assert "(0 entries)" in result

    @patch(f"{MODULE}.memory_engine")
    async def test_entries_without_a_summary_omit_the_summary_line(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        episode = MemoryEpisode(
            date="2026-03-12",
            entries=[MemoryEpisodeEntry(time="09:30", text="shipped", source="conversation")],
            summary=None,
        )
        mock_engine.get_episodes = AsyncMock(return_value=self._response(episode))

        result = await tool_coroutine(get_journal, str)(config=_make_config(), date="2026-03-12")

        assert "Summary:" not in result
        assert "- 09:30 shipped" in result

    @patch(f"{MODULE}.memory_engine")
    async def test_streams_the_journal_payload_for_a_populated_day(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        episode = MemoryEpisode(
            date="2026-03-12",
            entries=[MemoryEpisodeEntry(time="09:30", text="shipped", source="conversation")],
            summary=None,
        )
        mock_engine.get_episodes = AsyncMock(return_value=self._response(episode))

        await tool_coroutine(get_journal, str)(config=_make_config(), date="2026-03-12")

        payload = _payloads(stream)[0]
        assert payload["action"] == "journal"
        assert payload["query"] is None
        assert payload["episodes"][0]["entries"][0]["text"] == "shipped"

    @patch(f"{MODULE}.memory_engine")
    async def test_empty_day_streams_an_empty_episode_list(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.get_episodes = AsyncMock(return_value=self._response(None))

        result = await tool_coroutine(get_journal, str)(config=_make_config(), date="2026-03-12")

        assert result == "No journal entries for 2026-03-12."
        assert _payloads(stream)[0]["episodes"] == []

    @patch(f"{MODULE}.memory_engine")
    async def test_day_row_with_neither_entries_nor_summary_counts_as_empty(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        episode = MemoryEpisode(date="2026-03-12", entries=[], summary=None)
        mock_engine.get_episodes = AsyncMock(return_value=self._response(episode))

        result = await tool_coroutine(get_journal, str)(config=_make_config(), date="2026-03-12")

        assert result == "No journal entries for 2026-03-12."

    @patch(f"{MODULE}.memory_engine")
    @patch(f"{MODULE}.local_today", new_callable=AsyncMock)
    async def test_omitted_date_defaults_to_the_users_local_today(
        self, mock_local_today: AsyncMock, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        # A UTC+5:30 user asking "what did I do today" at 2am local must read
        # THEIR today, not UTC's (which is still yesterday for them).
        mock_local_today.return_value = date_type(2026, 8, 27)
        mock_engine.get_episodes = AsyncMock(return_value=self._response(None))

        result = await tool_coroutine(get_journal, str)(config=_make_config(), date="")

        mock_local_today.assert_awaited_once_with(FAKE_USER_ID)
        mock_engine.get_episodes.assert_awaited_once_with(
            FAKE_USER_ID, date_type(2026, 8, 27), date_type(2026, 8, 27)
        )
        assert result == "No journal entries for 2026-08-27."

    @patch(f"{MODULE}.memory_engine")
    @patch(f"{MODULE}.local_today", new_callable=AsyncMock)
    async def test_calling_without_a_date_argument_defaults_to_local_today(
        self, mock_local_today: AsyncMock, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        # The schema default is the empty string, so a model that omits the
        # argument entirely must land on the local-today path — any other
        # default would be parsed as a date and bounce with an error.
        mock_local_today.return_value = date_type(2026, 8, 27)
        mock_engine.get_episodes = AsyncMock(return_value=self._response(None))

        result = await tool_coroutine(get_journal, str)(config=_make_config())

        mock_local_today.assert_awaited_once_with(FAKE_USER_ID)
        assert result == "No journal entries for 2026-08-27."

    @pytest.mark.parametrize(
        "bad_date", ["12/03/2026", "March 12", "2026-13-45", "2026-03-12T09:30:00"]
    )
    @patch(f"{MODULE}.log")
    @patch(f"{MODULE}.memory_engine")
    async def test_unparseable_date_is_rejected_before_any_query(
        self, mock_engine: MagicMock, mock_log: MagicMock, bad_date: str
    ) -> None:
        mock_engine.get_episodes = AsyncMock()

        result = await tool_coroutine(get_journal, str)(config=_make_config(), date=bad_date)

        # The exact model-facing refusal: the echoed input and the format hint.
        assert result == f"Error: invalid date '{bad_date}'. Use YYYY-MM-DD."
        mock_engine.get_episodes.assert_not_awaited()
        # The rejection is a queryable wide-event warning with the offending
        # input attached — event name and kwargs are the alerting contract.
        mock_log.warning.assert_called_once_with(
            "memory_tool_invalid_date", operation="episodes", start=bad_date
        )

    async def test_missing_user_id_returns_error(self) -> None:
        with pytest.raises(RunUserMissingError):
            await tool_coroutine(get_journal, str)(config=_make_config_no_user(), date="2026-03-12")

    @patch(f"{MODULE}.memory_engine")
    async def test_engine_failure_propagates(self, mock_engine: MagicMock) -> None:
        mock_engine.get_episodes = AsyncMock(side_effect=RuntimeError("pg down"))

        with pytest.raises(RuntimeError, match="pg down"):
            await tool_coroutine(get_journal, str)(config=_make_config(), date="2026-03-12")


# ---------------------------------------------------------------------------
# Tests: read_memory_document
# ---------------------------------------------------------------------------


class TestReadMemoryDocument:
    @patch(f"{MODULE}.memory_engine")
    async def test_returns_the_full_uncapped_content_to_the_agent(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        # The agent gets the whole document; only the streamed tool card is
        # capped, so a long user.md is not silently truncated mid-reasoning.
        content = "y" * (MEMORY_TOOL_DOCUMENT_MAX_CHARS + 100)
        mock_engine.get_document = AsyncMock(return_value=_make_document(content=content))

        result = await tool_coroutine(read_memory_document, str)(
            config=_make_config(), doc_type="user"
        )

        assert result == content
        assert len(_payloads(stream)[0]["document"]["content"]) == MEMORY_TOOL_DOCUMENT_MAX_CHARS

    @patch(f"{MODULE}.memory_engine")
    async def test_resolves_a_friendly_name_to_the_canonical_doc_type(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.get_document = AsyncMock(
            return_value=_make_document(doc_type=MemoryDocType.PEOPLE_MD)
        )

        await tool_coroutine(read_memory_document, str)(
            config=_make_config(), doc_type="  People.md "
        )

        mock_engine.get_document.assert_awaited_once_with(FAKE_USER_ID, MemoryDocType.PEOPLE_MD)

    @patch(f"{MODULE}.memory_engine")
    async def test_streams_the_document_payload_marked_not_updated(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.get_document = AsyncMock(return_value=_make_document())

        await tool_coroutine(read_memory_document, str)(config=_make_config(), doc_type="user")

        payload = _payloads(stream)[0]
        assert payload["action"] == "document"
        assert payload["updated"] is False
        assert payload["document"]["doc_type"] == "user_md"
        assert "v3" in payload["message"]

    @patch(f"{MODULE}.memory_engine")
    async def test_missing_document_explains_it_fills_in_automatically(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.get_document = AsyncMock(return_value=None)

        result = await tool_coroutine(read_memory_document, str)(
            config=_make_config(), doc_type="agenda"
        )

        assert "The 'agenda' document is empty" in result
        stream.assert_not_called()

    @pytest.mark.parametrize("blank", ["", "   ", "\n\t "])
    @patch(f"{MODULE}.memory_engine")
    async def test_whitespace_only_document_counts_as_empty(
        self, mock_engine: MagicMock, blank: str, stream: MagicMock
    ) -> None:
        mock_engine.get_document = AsyncMock(return_value=_make_document(content=blank))

        result = await tool_coroutine(read_memory_document, str)(
            config=_make_config(), doc_type="user"
        )

        assert "is empty" in result
        stream.assert_not_called()

    @patch(f"{MODULE}.memory_engine")
    async def test_unknown_doc_type_lists_the_valid_choices(self, mock_engine: MagicMock) -> None:
        mock_engine.get_document = AsyncMock()

        result = await tool_coroutine(read_memory_document, str)(
            config=_make_config(), doc_type="diary"
        )

        assert "unknown document 'diary'" in result
        for filename in MEMORY_DOC_FILENAMES.values():
            assert filename.removesuffix(".md") in result
        mock_engine.get_document.assert_not_awaited()

    async def test_missing_user_id_returns_error(self) -> None:
        with pytest.raises(RunUserMissingError):
            await tool_coroutine(read_memory_document, str)(
                config=_make_config_no_user(), doc_type="user"
            )

    @patch(f"{MODULE}.memory_engine")
    async def test_engine_failure_propagates(self, mock_engine: MagicMock) -> None:
        mock_engine.get_document = AsyncMock(side_effect=RuntimeError("pg down"))

        with pytest.raises(RuntimeError, match="pg down"):
            await tool_coroutine(read_memory_document, str)(config=_make_config(), doc_type="user")


# ---------------------------------------------------------------------------
# Tests: update_memory_document
# ---------------------------------------------------------------------------


class TestUpdateMemoryDocument:
    @patch(f"{MODULE}.memory_engine")
    async def test_reports_the_new_version_and_the_replace_semantics(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.update_document = AsyncMock(return_value=_make_document(version=4))

        result = await tool_coroutine(update_memory_document, str)(
            config=_make_config(), doc_type="user", content="# New"
        )

        assert "Rewrote the 'user' memory document (now v4)" in result
        assert "full content was replaced" in result
        mock_engine.update_document.assert_awaited_once_with(
            FAKE_USER_ID, MemoryDocType.USER_MD, "# New"
        )

    @patch(f"{MODULE}.memory_engine")
    async def test_streams_the_document_payload_marked_updated(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.update_document = AsyncMock(
            return_value=_make_document(doc_type=MemoryDocType.PEOPLE_MD, version=2)
        )

        await tool_coroutine(update_memory_document, str)(
            config=_make_config(), doc_type="people", content="# New"
        )

        payload = _payloads(stream)[0]
        assert payload["action"] == "document"
        assert payload["updated"] is True
        assert payload["document"]["doc_type"] == "people_md"
        assert payload["document"]["version"] == 2

    @patch(f"{MODULE}.memory_engine")
    async def test_empty_content_is_a_legitimate_full_replace(
        self, mock_engine: MagicMock, stream: MagicMock
    ) -> None:
        mock_engine.update_document = AsyncMock(return_value=_make_document(content="", version=5))

        result = await tool_coroutine(update_memory_document, str)(
            config=_make_config(), doc_type="user", content=""
        )

        assert "now v5" in result
        assert last_await(mock_engine.update_document).args[2] == ""

    @patch(f"{MODULE}.memory_engine")
    async def test_unknown_doc_type_is_rejected_before_any_write(
        self, mock_engine: MagicMock
    ) -> None:
        mock_engine.update_document = AsyncMock()

        result = await tool_coroutine(update_memory_document, str)(
            config=_make_config(), doc_type="scratchpad", content="# New"
        )

        assert "unknown document 'scratchpad'" in result
        mock_engine.update_document.assert_not_awaited()

    async def test_missing_user_id_returns_error(self) -> None:
        with pytest.raises(RunUserMissingError):
            await tool_coroutine(update_memory_document, str)(
                config=_make_config_no_user(), doc_type="user", content="c"
            )

    @patch(f"{MODULE}.memory_engine")
    async def test_engine_failure_propagates(self, mock_engine: MagicMock) -> None:
        mock_engine.update_document = AsyncMock(side_effect=RuntimeError("pg down"))

        with pytest.raises(RuntimeError, match="pg down"):
            await tool_coroutine(update_memory_document, str)(
                config=_make_config(), doc_type="user", content="c"
            )
