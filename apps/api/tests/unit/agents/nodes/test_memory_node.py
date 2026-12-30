import asyncio
from collections.abc import Iterator, Sequence
import contextlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
import pytest

from app.agents.context.slots import (
    PRESENCE_NOTE_MARKER,
    TIME_CONTEXT_MARKER,
    mark as mark_message,
)
from app.agents.core.nodes.memory_node import (
    _DELTA_MARKER,
    MAX_TOOL_OUTPUT_SIZE,
    IngestTurn,
    _check_worth_learning,
    _format_messages_for_user_memory,
    _mark_ingested,
    _messages_to_ingest,
    _precompute_next_turn_background,
    _since_forgetting,
    _store_user_memory_background,
    memory_node,
)
from app.agents.llm.multimodal import extract_text_content
from app.constants.conversation import LOG_SEQ
from app.constants.memory import (
    FORGET_MEMORY_TOOL,
    MEMORY_DELTA_CONTEXT_MESSAGES,
    MEMORY_INGEST_LOCK_KEY,
    MEMORY_INGEST_MARK_KEY,
    MEMORY_INGEST_MARK_TTL,
    MemorySourceType,
)
from app.db.repositories.conversations import conversation_repository
from app.db.vector import memory_chats
from app.memory.extraction import MemoryExtractionError
from app.memory.metrics import MEMORY_JOB_TOTAL
from app.override.langgraph_bigtool.utils import State
from tests.helpers import WideEventRecorder, last_await

pytestmark = pytest.mark.usefixtures("unlocked")

NODE = "app.agents.core.nodes.memory_node"


def nullcontext_lock() -> MagicMock:
    """Build a lock that is always free."""
    lock = MagicMock()
    lock.hold.return_value = contextlib.nullcontext()
    return lock


@pytest.fixture(autouse=True)
def nothing_forgotten() -> Iterator[None]:
    """Nothing was forgotten in any conversation, unless a test says so."""
    with patch.object(memory_chats, "forgotten_exchanges", AsyncMock(return_value=set())):
        yield


def _fake_redis(mark: str | None) -> SimpleNamespace:
    """Stand in for redis_cache, holding one high-water mark."""
    client = SimpleNamespace(
        get=AsyncMock(return_value=mark),
        set=AsyncMock(return_value=True),
    )
    return SimpleNamespace(client=client)


class TestCheckWorthLearning:
    def test_too_few_messages(self):
        """Short user messages (< MIN_USER_CONTENT_CHARS) are not worth learning."""
        msgs = [HumanMessage(content="hi"), AIMessage(content="hello")]
        result, reason = _check_worth_learning(msgs)
        assert result is False
        assert "No substantive user message" in reason

    def test_too_few_tool_calls(self):
        """Short user messages are skipped regardless of turn count."""
        msgs = [
            HumanMessage(content="q1"),
            AIMessage(content="a1"),
            HumanMessage(content="q2"),
            AIMessage(content="a2"),
        ]
        result, reason = _check_worth_learning(msgs)
        assert result is False
        assert "No substantive user message" in reason

    def test_exactly_one_tool_call_is_too_few(self):
        """Short user message is still skipped even with a tool call present."""
        msgs = [
            HumanMessage(content="q1"),
            AIMessage(
                content="",
                tool_calls=[{"id": "tc1", "name": "a", "args": {}}],
            ),
            ToolMessage(content="r1", tool_call_id="tc1"),
            AIMessage(content="done"),
        ]
        result, reason = _check_worth_learning(msgs)
        assert result is False
        assert "No substantive user message" in reason

    def test_worth_learning(self):
        """A substantive user message (>= MIN_USER_CONTENT_CHARS) is worth learning."""
        msgs = [
            HumanMessage(content="Please summarize my recent emails from the team."),
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "tc1", "name": "a", "args": {}},
                    {"id": "tc2", "name": "b", "args": {}},
                ],
            ),
            ToolMessage(content="r1", tool_call_id="tc1"),
            ToolMessage(content="r2", tool_call_id="tc2"),
        ]
        result, reason = _check_worth_learning(msgs)
        assert result is True
        assert reason == "OK"


class TestFormatMessagesForUserMemory:
    def test_formats_human_messages(self):
        msgs = [HumanMessage(content="hello world")]
        formatted = _format_messages_for_user_memory(msgs)
        assert len(formatted) == 1
        assert formatted[0] == {"role": "user", "content": "hello world"}

    def test_formats_ai_tool_calls(self):
        msgs = [
            AIMessage(
                content="",
                tool_calls=[{"id": "tc1", "name": "search", "args": {"q": "test"}}],
            )
        ]
        formatted = _format_messages_for_user_memory(msgs)
        assert len(formatted) == 1
        assert formatted[0]["role"] == "gaia"
        assert formatted[0]["content"] == "[CALLED TOOL: search({'q': 'test'})]"

    def test_formats_ai_content(self):
        msgs = [AIMessage(content="here is your answer")]
        formatted = _format_messages_for_user_memory(msgs)
        assert len(formatted) == 1
        assert formatted[0] == {"role": "gaia", "content": "here is your answer"}

    def test_truncates_tool_outputs(self):
        long_content = "x" * 600
        msgs = [ToolMessage(content=long_content, tool_call_id="tc1")]
        formatted = _format_messages_for_user_memory(msgs)
        assert len(formatted) == 1
        output = formatted[0]["content"]
        assert output.endswith("... [truncated]")
        raw_content = output[: -len("... [truncated]")]
        assert len(raw_content) == MAX_TOOL_OUTPUT_SIZE

    def test_an_output_exactly_at_the_cap_is_kept_whole(self):
        # The cap is a maximum, not a threshold: truncating at exactly the cap
        # would append a marker to content that lost nothing.
        exactly = "x" * MAX_TOOL_OUTPUT_SIZE
        msgs = [ToolMessage(content=exactly, tool_call_id="tc1")]
        formatted = _format_messages_for_user_memory(msgs)
        assert formatted[0]["content"] == exactly

    def test_skips_system_messages(self):
        msgs = [SystemMessage(content="you are helpful")]
        formatted = _format_messages_for_user_memory(msgs)
        assert len(formatted) == 0

    def test_empty_messages(self):
        formatted = _format_messages_for_user_memory([])
        assert formatted == []

    @pytest.mark.regression
    def test_the_time_slot_message_never_reaches_the_extractor(self):
        """The re-stamped current-time HumanMessage is graph plumbing, not the user speaking, and must not pollute the transcript."""
        msgs = [
            mark_message(
                HumanMessage(content="Current time: 2026-08-27 01:00 IST"),
                TIME_CONTEXT_MARKER,
            ),
            HumanMessage(content="my anniversary is October 19"),
        ]
        formatted = _format_messages_for_user_memory(msgs)
        assert formatted == [{"role": "user", "content": "my anniversary is October 19"}]


def _surface_change_note() -> HumanMessage:
    return mark_message(
        HumanMessage(
            content=(
                "[Surface change: the user is now writing from Telegram. Their previous message "
                "was on Web at 2026-10-24 16:55 UTC.]"
            )
        ),
        PRESENCE_NOTE_MARKER,
    )


class TestThePresenceNoteIsNotTheUserSpeaking:
    """GAIA's surface-change note rides the thread as a HumanMessage; memory must never learn from it."""

    def test_the_note_never_reaches_the_extractor(self) -> None:
        msgs: list[AnyMessage] = [
            _surface_change_note(),
            HumanMessage(content="my anniversary is October 19"),
        ]

        formatted = _format_messages_for_user_memory(msgs)

        assert formatted == [{"role": "user", "content": "my anniversary is October 19"}]

    def test_a_trivial_turn_with_a_note_is_not_worth_learning(self) -> None:
        worth, reason = _check_worth_learning(
            [_surface_change_note(), HumanMessage(content="hi"), AIMessage(content="hello")]
        )

        assert worth is False
        assert reason == "No substantive user message"

    def test_trivial_comms_tools_and_call_executor_args_stay_lean(self) -> None:
        from app.agents.core.nodes.memory_node import _delta_worth_learning, _memory_entries

        react_delta = [
            HumanMessage(content="thanks"),
            AIMessage(
                content="",
                tool_calls=[{"name": "react", "args": {"emoji": "👍"}, "id": "r1"}],
            ),
            ToolMessage(content="reacted", name="react", tool_call_id="r1"),
        ]
        assert _delta_worth_learning(react_delta) is False

        handoff = AIMessage(
            content="",
            tool_calls=[{"name": "call_executor", "args": {"task": "x" * 2000}, "id": "e1"}],
        )
        assert _memory_entries(handoff) == [("gaia", "[CALLED TOOL: call_executor(...)]")]


class TestExtractTextContent:
    def test_string_content(self):
        assert extract_text_content("hello") == "hello"

    def test_list_content(self):
        blocks = [
            {"type": "text", "text": "part1"},
            {"type": "text", "text": "part2"},
        ]
        result = extract_text_content(blocks)
        assert "part1" in result
        assert "part2" in result

    def test_other_content(self):
        result = extract_text_content(42)
        assert result == "42"


class TestMemoryNode:
    def _make_config(self, user_id=None, thread_id="t1", subagent_id=None):
        configurable = {"thread_id": thread_id}
        if user_id:
            configurable["user_id"] = user_id
        if subagent_id:
            configurable["subagent_id"] = subagent_id
        return {"configurable": configurable}

    def _trivial_state(self):
        return {
            "messages": [
                HumanMessage(content="hi"),
                AIMessage(content="hello"),
            ]
        }

    def _rich_state(self):
        return {
            "messages": [
                HumanMessage(content="Please summarize my recent emails."),
                AIMessage(
                    content="",
                    tool_calls=[
                        {"id": "tc1", "name": "a", "args": {}},
                        {"id": "tc2", "name": "b", "args": {}},
                    ],
                ),
                ToolMessage(content="r1", tool_call_id="tc1"),
                ToolMessage(content="r2", tool_call_id="tc2"),
            ]
        }

    @pytest.mark.asyncio
    async def test_skips_trivial_conversation(self):
        state = self._trivial_state()
        config = self._make_config(user_id="u1")
        store = MagicMock()

        result = await memory_node(state, config, store)

        assert result is state

    @pytest.mark.asyncio
    async def test_skips_without_user_id(self):
        """memory_node must not spawn a background task when user_id is absent."""
        state = self._rich_state()
        config = self._make_config()  # no user_id, no subagent_id
        store = MagicMock()

        with patch("app.agents.core.nodes.memory_node.spawn_background_task") as mock_spawn:
            result = await memory_node(state, config, store)

        assert result is state
        mock_spawn.assert_not_called()

    @pytest.mark.asyncio
    async def test_spawns_background_task(self):
        """memory_node must spawn _store_user_memory_background with correct user_id and messages."""
        state = self._rich_state()
        config = self._make_config(user_id="u1")
        store = MagicMock()

        with (
            patch(
                "app.agents.core.nodes.memory_node._store_user_memory_background",
                new_callable=AsyncMock,
            ) as mock_background,
            patch(
                "app.agents.core.nodes.memory_node.spawn_background_task",
                side_effect=lambda coro, **kw: coro.close() or MagicMock(),
            ) as mock_spawn,
        ):
            result = await memory_node(state, config, store)

        mock_spawn.assert_called_once()
        mock_background.assert_called_once()

        call_kwargs = mock_background.call_args.kwargs
        assert call_kwargs["turn"].user_id == "u1"
        assert call_kwargs["messages"] == state["messages"]
        assert call_kwargs["turn"].session_id == "t1"
        assert call_kwargs["turn"].extraction_prompt is None or isinstance(
            call_kwargs["turn"].extraction_prompt, str
        )
        assert result is state

    @pytest.mark.asyncio
    async def test_background_task_exception_is_swallowed(self):
        """Retain exceptions must be caught inside _store_user_memory_background."""
        # Patch redis_cache: its client property always dials a live Redis otherwise.
        with (
            patch("app.agents.core.nodes.memory_node.memory_engine") as mock_engine,
            patch(f"{NODE}.redis_cache", _fake_redis(None)),
        ):
            mock_engine.retain = AsyncMock(side_effect=RuntimeError("memory engine is down"))

            # Must not raise — the except block must absorb RuntimeError
            await _store_user_memory_background(
                messages=[
                    HumanMessage(content="q1"),
                    AIMessage(
                        content="",
                        tool_calls=[
                            {"id": "tc1", "name": "a", "args": {}},
                            {"id": "tc2", "name": "b", "args": {}},
                        ],
                    ),
                    ToolMessage(content="r1", tool_call_id="tc1"),
                    ToolMessage(content="r2", tool_call_id="tc2"),
                ],
                turn=IngestTurn(
                    user_id="u1",
                    session_id="s1",
                    extraction_prompt=None,
                    subagent_id=None,
                    user_name=None,
                ),
            )

        # If we reach here, the exception was swallowed correctly
        mock_engine.retain.assert_awaited_once()

    async def test_the_background_event_names_the_user(self) -> None:
        recorder = WideEventRecorder()
        with (
            patch("shared.py.wide_events._loguru", recorder),
            patch(f"{NODE}.redis_cache", _fake_redis(None)),
        ):
            await _store_user_memory_background(
                messages=[],
                turn=IngestTurn(
                    user_id="u1",
                    session_id="s1",
                    extraction_prompt=None,
                    subagent_id=None,
                    user_name=None,
                ),
            )

        assert recorder.event("memory_retain")["user"] == {"id": "u1"}


@pytest.mark.unit
class TestExtractorInput:
    """What the extractor is shown: three roles, and only what is new."""

    @staticmethod
    def _thread() -> list[AnyMessage]:
        return [
            HumanMessage(content="my anniversary is October 19", id="m1"),
            AIMessage(
                content="",
                tool_calls=[{"id": "tc1", "name": "add_memory", "args": {"content": "x"}}],
                id="m2",
            ),
            ToolMessage(content="Memory stored", tool_call_id="tc1", id="m3"),
            AIMessage(content="Noted — I have saved that.", id="m4"),
        ]

    def test_gaia_tool_calls_and_tool_results_are_three_distinct_roles(self) -> None:
        formatted = _format_messages_for_user_memory(self._thread())

        roles = [entry["role"] for entry in formatted]
        assert set(roles) == {"user", "gaia", "tool"}
        assert roles[0] == "user"
        assert roles[-1] == "gaia"

    def test_a_tool_result_is_never_labelled_as_something_gaia_said(self) -> None:
        formatted = _format_messages_for_user_memory(self._thread())

        tool_entries = [entry for entry in formatted if entry["role"] == "tool"]
        assert len(tool_entries) == 1
        assert "Memory stored" in tool_entries[0]["content"]


@pytest.mark.unit
class TestDeltaIngestion:
    """A growing thread is extracted once, not re-extracted every turn."""

    @staticmethod
    def _config(thread_id: str = "t1") -> dict[str, object]:
        return {"configurable": {"user_id": "u1", "thread_id": thread_id, "user_name": "Sam"}}

    async def test_the_first_run_ingests_the_whole_thread(self) -> None:
        messages = [HumanMessage(content="my anniversary is October 19", id="m1")]

        with patch(f"{NODE}.redis_cache", _fake_redis(None)):
            to_ingest, context_count = await _messages_to_ingest("u1", "t1", messages)

        assert to_ingest == messages
        assert context_count == 0

    async def test_a_second_run_only_sees_what_arrived_since(self) -> None:
        messages: list[AnyMessage] = [
            HumanMessage(content="my anniversary is October 19", id="m1"),
            AIMessage(content="Noted.", id="m2"),
            HumanMessage(content="I also moved to Bangalore last week", id="m3"),
        ]

        with patch(f"{NODE}.redis_cache", _fake_redis("m2")):
            to_ingest, context_count = await _messages_to_ingest("u1", "t1", messages)

        assert [message.id for message in to_ingest[context_count:]] == ["m3"]
        assert [message.id for message in to_ingest[:context_count]] == ["m1", "m2"]

    async def test_an_unknown_mark_falls_back_to_the_whole_thread(self) -> None:
        messages = [HumanMessage(content="hello there", id="m9")]

        with patch(f"{NODE}.redis_cache", _fake_redis("a-message-that-was-pruned")):
            to_ingest, context_count = await _messages_to_ingest("u1", "t1", messages)

        assert to_ingest == messages
        assert context_count == 0

    @pytest.mark.parametrize("after", [0, 1])
    async def test_a_thread_that_ends_by_forgetting_teaches_nothing(self, after: int) -> None:
        """The last thing forgotten counts, wherever in the thread it is."""
        forgot = ToolMessage(content="Forgotten", name=FORGET_MEMORY_TOOL, tool_call_id="c")
        later: list[AnyMessage] = [AIMessage(content="Done.", id="m9")]

        assert (
            _since_forgetting([HumanMessage(content="x"), forgot, forgot, *later[:after]])
            == (later[:after])
        )
        assert _since_forgetting([forgot, *later]) == later

    @pytest.mark.regression
    async def test_nothing_said_up_to_a_request_to_forget_is_learned_again(self) -> None:
        """A request to forget an allergy was saved as a new note about the allergy."""
        messages: list[AnyMessage] = [
            HumanMessage(content="I am allergic to peanuts", id="m1"),
            HumanMessage(content="forget the peanut allergy", id="m2"),
            ToolMessage(content="Memory forgotten", name=FORGET_MEMORY_TOOL, tool_call_id="c"),
            AIMessage(content="Done.", id="m4"),
            HumanMessage(content="I moved to Bangalore last week", id="m5"),
        ]
        with (
            patch(f"{NODE}.memory_engine") as engine,
            patch(f"{NODE}.redis_cache", _fake_redis(None)),
        ):
            engine.retain = AsyncMock()
            await _store_user_memory_background(
                messages=messages,
                turn=IngestTurn(
                    user_id="u1",
                    session_id="t1",
                    extraction_prompt=None,
                    subagent_id=None,
                    user_name="Sam",
                ),
            )

        assert last_await(engine.retain).args[1] == [
            {"role": "gaia", "content": "Done."},
            {"role": "user", "content": "I moved to Bangalore last week"},
        ]

    async def test_the_mark_advances_only_after_a_successful_ingestion(self) -> None:
        messages = [HumanMessage(content="my anniversary is October 19", id="m1")]

        with (
            patch(f"{NODE}.memory_engine") as engine,
            patch(f"{NODE}.redis_cache", _fake_redis(None)) as fake_redis,
        ):
            engine.retain = AsyncMock(side_effect=RuntimeError("pg down"))
            await _store_user_memory_background(
                messages=messages,
                turn=IngestTurn(
                    user_id="u1",
                    session_id="t1",
                    extraction_prompt=None,
                    subagent_id=None,
                    user_name="Sam",
                ),
            )

        fake_redis.client.set.assert_not_awaited()


@pytest.mark.unit
class TestForgottenExchangesAreNeverLearned:
    """Learning began 27 s after the reply under load, and after the user asked to forget it."""

    @staticmethod
    def _said(seq: int, text: str) -> list[AnyMessage]:
        return [
            HumanMessage(content=text, id=f"u{seq}", additional_kwargs={LOG_SEQ: seq}),
            AIMessage(content=f"about {text}", id=f"g{seq}"),
        ]

    async def _learned(
        self,
        mark: str | None,
        forgotten: set[int],
        *,
        opening: Sequence[AnyMessage] = (),
    ) -> list[str]:
        thread = [*opening, *self._said(1, "one"), *self._said(4, "two"), *self._said(7, "three")]
        with (
            patch(f"{NODE}.memory_engine") as engine,
            patch(f"{NODE}.redis_cache", _fake_redis(mark)),
            patch.object(
                memory_chats, "forgotten_exchanges", AsyncMock(return_value=forgotten)
            ) as marks,
            patch(f"{NODE}.memory_lock", return_value=nullcontext_lock()) as lock,
            patch.object(
                conversation_repository, "is_system_generated", AsyncMock(return_value=False)
            ),
        ):
            engine.retain = AsyncMock()
            await _store_user_memory_background(
                messages=[*thread, *self._said(10, "a long enough new message")],
                turn=IngestTurn(
                    user_id="u1",
                    session_id="t1",
                    extraction_prompt=None,
                    subagent_id=None,
                    user_name="Sam",
                    conversation_id="c1",
                ),
            )
        assert last_await(engine.retain).kwargs["forgotten"] == forgotten
        marks.assert_awaited_once_with("c1", "u1")
        lock.assert_called_once_with(MEMORY_INGEST_LOCK_KEY.format(user_id="u1", thread_id="t1"))
        return [
            turn["content"]
            for turn in last_await(engine.retain).args[1]
            if turn["role"] in ("user", "transcript")
        ]

    async def test_only_the_forgotten_exchange_is_left_out(self) -> None:
        assert await self._learned(None, {4}) == ["one", "three", "a long enough new message"]

    async def test_an_exchange_cut_by_the_mark_is_left_out_on_both_sides(self) -> None:
        learned = await self._learned("u7", {7})

        assert "three" not in learned
        assert learned[-2:] == [_DELTA_MARKER, "a long enough new message"]

    async def test_what_no_message_opens_is_kept_and_ends_no_forgotten_exchange(self) -> None:
        note = HumanMessage(content="an older note", id="n0")
        reply = AIMessage(content="a", id="a0", additional_kwargs={LOG_SEQ: 4})

        learned = await self._learned(None, {4}, opening=[note, reply])

        assert learned == ["an older note", "one", "three", "a long enough new message"]

    async def test_a_note_inside_a_forgotten_exchange_goes_with_it(self) -> None:
        note = HumanMessage(content="she reacted to that", id="n0")

        learned = await self._learned(None, {4}, opening=[*self._said(4, "zero"), note])

        assert learned == ["one", "three", "a long enough new message"]

    async def test_nothing_forgotten_leaves_the_thread_as_it_is(self) -> None:
        assert len(await self._learned(None, set())) == 4


class TestSystemGeneratedConversations:
    """GAIA talking to itself is not the user disclosing anything."""

    @staticmethod
    async def _ingest(*, system_generated: bool) -> AsyncMock:
        engine = MagicMock()
        engine.retain = AsyncMock(return_value=None)
        with (
            patch(
                f"{NODE}.conversation_repository.is_system_generated",
                AsyncMock(return_value=system_generated),
            ),
            patch(f"{NODE}.memory_engine", engine),
            patch(f"{NODE}.redis_cache", _fake_redis(None)),
        ):
            await _store_user_memory_background(
                messages=[HumanMessage(content="Run the daily digest workflow now", id="m1")],
                turn=IngestTurn(
                    user_id="u1",
                    session_id="t1",
                    extraction_prompt=None,
                    subagent_id=None,
                    user_name="Sam",
                    conversation_id="c1",
                ),
            )
        return engine.retain

    async def test_a_system_generated_conversation_is_not_ingested(self) -> None:
        retain = await self._ingest(system_generated=True)
        retain.assert_not_awaited()

    async def test_an_ordinary_conversation_is_ingested(self) -> None:
        retain = await self._ingest(system_generated=False)
        retain.assert_awaited_once()

    async def test_the_conversation_id_reaches_the_background_task(self) -> None:
        state = State(messages=[HumanMessage(content="my anniversary is October 19")])
        config: RunnableConfig = {
            "configurable": {"user_id": "u1", "thread_id": "t1", "conversation_id": "c1"}
        }

        with (
            patch(f"{NODE}._store_user_memory_background", new_callable=AsyncMock) as background,
            patch(
                f"{NODE}.spawn_background_task",
                side_effect=lambda coro, **kw: coro.close() or MagicMock(),
            ),
        ):
            await memory_node(state, config, MagicMock())

        assert background.call_args.kwargs["turn"].conversation_id == "c1"


@pytest.mark.unit
class TestTurnsTheUserSaidNothingIn:
    """An app's text and GAIA's own report are not the user disclosing anything: neither becomes a memory."""

    @pytest.mark.parametrize(
        ("said", "ingested"),
        [
            ({"connected_app_grant_id": "grant-1"}, 0),
            ({"reports_automation": True}, 0),
            ({"reports_automation": False}, 1),
        ],
    )
    async def test_only_a_turn_the_user_spoke_in_is_ingested(
        self, said: dict[str, object], ingested: int
    ) -> None:
        state = State(
            messages=[
                HumanMessage(content="my anniversary is October 19"),
                AIMessage(content="I will remember that."),
            ]
        )
        config: RunnableConfig = {
            "configurable": {
                "user_id": "u1",
                "thread_id": "t1",
                "conversation_id": "c1",
                **said,
            }
        }

        with (
            patch(f"{NODE}._store_user_memory_background", new_callable=AsyncMock) as background,
            patch(
                f"{NODE}.spawn_background_task",
                side_effect=lambda coro, **kw: coro.close() or MagicMock(),
            ),
        ):
            await memory_node(state, config, MagicMock())

        assert background.call_count == ingested


@pytest.mark.unit
class TestNextTurnPrecompute:
    async def _run(self, configurable: dict[str, str]) -> AsyncMock:
        state = State(messages=[HumanMessage(content="hi")])
        with (
            patch(f"{NODE}.precompute_next_turn", new_callable=AsyncMock) as precompute,
            patch(f"{NODE}._store_user_memory_background", new_callable=AsyncMock),
        ):
            await memory_node(state, {"configurable": configurable}, MagicMock())
            await asyncio.sleep(0)
        return precompute

    async def test_even_a_turn_too_trivial_to_learn_from_pins_the_next_turns_memories(
        self,
    ) -> None:
        precompute = await self._run({"user_id": "u1", "conversation_id": "c1"})

        precompute.assert_awaited_once_with("u1", "c1", [HumanMessage(content="hi")])

    @pytest.mark.parametrize("configurable", [{"user_id": "u1"}, {"conversation_id": "c1"}])
    async def test_nothing_is_pinned_without_a_user_and_a_conversation(
        self, configurable: dict[str, str]
    ) -> None:
        precompute = await self._run(configurable)

        precompute.assert_not_awaited()

    @pytest.mark.parametrize(
        "cmd",
        ["list my todos", "what's the weather in Tokyo?", "check my calendar for today"],
    )
    async def test_stateless_crud_commands_skip_next_turn_precompute(self, cmd: str) -> None:
        state = State(messages=[HumanMessage(content=cmd), AIMessage(content="Here you go.")])
        with (
            patch(f"{NODE}.precompute_next_turn", new_callable=AsyncMock) as precompute,
            patch(f"{NODE}._store_user_memory_background", new_callable=AsyncMock),
        ):
            await memory_node(
                state,
                {"configurable": {"user_id": "u1", "conversation_id": "c1"}},
                MagicMock(),
            )
            await asyncio.sleep(0)

        precompute.assert_not_awaited()


@pytest.mark.unit
class TestTheFencedTranscript:
    """The context/delta fence is prose inside a transcript, so a wrong marker row is invisible to any type checker."""

    @staticmethod
    def _thread() -> list[AnyMessage]:
        return [
            HumanMessage(content="my anniversary is October 19", id="m1"),
            HumanMessage(content="I moved to Bangalore last week", id="m2"),
            HumanMessage(content="and I start at Acme on Monday", id="m3"),
        ]

    def test_no_context_means_no_fence_at_all(self) -> None:
        assert _format_messages_for_user_memory(self._thread()) == [
            {"role": "user", "content": "my anniversary is October 19"},
            {"role": "user", "content": "I moved to Bangalore last week"},
            {"role": "user", "content": "and I start at Acme on Monday"},
        ]

    def test_the_fence_opens_the_transcript_and_splits_it_at_the_delta(self) -> None:
        """Pinned verbatim: one marker row out of place and the extractor reads already-stored facts as new disclosures."""
        assert _format_messages_for_user_memory(self._thread(), context_count=2) == [
            {
                "role": "transcript",
                "content": "--- earlier context: already extracted, do NOT re-extract ---",
            },
            {"role": "user", "content": "my anniversary is October 19"},
            {"role": "user", "content": "I moved to Bangalore last week"},
            {"role": "transcript", "content": "--- new since the last extraction ---"},
            {"role": "user", "content": "and I start at Acme on Monday"},
        ]

    def test_the_delta_marker_appears_exactly_once(self) -> None:
        formatted = _format_messages_for_user_memory(self._thread(), context_count=1)

        markers = [entry["content"] for entry in formatted if entry["role"] == "transcript"]
        assert markers.count("--- new since the last extraction ---") == 1

    def test_a_tool_call_is_rendered_with_its_arguments(self) -> None:
        """The args carry the ids, names and emails the extractor mines; rendering an empty dict loses them silently."""
        formatted = _format_messages_for_user_memory(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {"id": "tc1", "name": "add_memory", "args": {"content": "anniversary"}}
                    ],
                    id="m1",
                )
            ]
        )

        assert formatted == [
            {"role": "gaia", "content": "[CALLED TOOL: add_memory({'content': 'anniversary'})]"}
        ]

    def test_a_long_tool_output_is_truncated_with_a_marker(self) -> None:
        formatted = _format_messages_for_user_memory(
            [ToolMessage(content="x" * (MAX_TOOL_OUTPUT_SIZE + 50), tool_call_id="tc1", id="m1")]
        )

        assert formatted[0]["content"] == "x" * MAX_TOOL_OUTPUT_SIZE + "... [truncated]"


@pytest.mark.unit
class TestTheHighWaterMarkRead:
    """_messages_to_ingest decides what the extraction is billed for; an off-by-one here re-pays or drops disclosures."""

    @staticmethod
    def _thread(count: int) -> list[AnyMessage]:
        return [HumanMessage(content=f"message {i}", id=f"m{i}") for i in range(count)]

    async def test_a_threadless_run_ingests_everything_as_new(self) -> None:
        messages = self._thread(2)

        assert await _messages_to_ingest("u1", None, messages) == (messages, 0)

    async def test_no_redis_client_ingests_everything_as_new(self) -> None:
        messages = self._thread(2)

        with patch(f"{NODE}.redis_cache", SimpleNamespace(client=None)):
            assert await _messages_to_ingest("u1", "t1", messages) == (messages, 0)

    async def test_the_mark_is_read_from_this_user_s_own_thread_key(self) -> None:
        """The key namespaces the mark by user AND thread, or one conversation's mark suppresses another's ingestion."""
        fake = _fake_redis(None)

        with patch(f"{NODE}.redis_cache", fake):
            await _messages_to_ingest("u1", "t1", self._thread(1))

        fake.client.get.assert_awaited_once_with(
            MEMORY_INGEST_MARK_KEY.format(user_id="u1", thread_id="t1")
        )

    async def test_a_mark_on_the_final_message_leaves_nothing_to_ingest(self) -> None:
        """The whole thread is already extracted, so the run must cost nothing."""
        with patch(f"{NODE}.redis_cache", _fake_redis("m2")):
            assert await _messages_to_ingest("u1", "t1", self._thread(3)) == ([], 0)

    async def test_an_empty_thread_with_a_mark_is_not_an_error(self) -> None:
        """A cancelled or pruned turn can leave a mark with no messages behind it."""
        with patch(f"{NODE}.redis_cache", _fake_redis("m0")):
            assert await _messages_to_ingest("u1", "t1", []) == ([], 0)

    async def test_the_context_window_is_capped_and_counted(self) -> None:
        """Only MEMORY_DELTA_CONTEXT_MESSAGES of history ride along, and context_count must say exactly how many."""
        total = MEMORY_DELTA_CONTEXT_MESSAGES + 4
        messages = self._thread(total)
        mark = f"m{MEMORY_DELTA_CONTEXT_MESSAGES + 1}"

        with patch(f"{NODE}.redis_cache", _fake_redis(mark)):
            to_ingest, context_count = await _messages_to_ingest("u1", "t1", messages)

        assert context_count == MEMORY_DELTA_CONTEXT_MESSAGES
        assert [m.id for m in to_ingest[:context_count]] == [
            f"m{i}" for i in range(2, MEMORY_DELTA_CONTEXT_MESSAGES + 2)
        ]
        assert [m.id for m in to_ingest[context_count:]] == [
            f"m{i}" for i in range(MEMORY_DELTA_CONTEXT_MESSAGES + 2, total)
        ]


@pytest.mark.unit
class TestTheHighWaterMarkWrite:
    """A wrong key on _mark_ingested writes a mark nothing reads; a missing TTL leaks it forever."""

    @staticmethod
    def _messages() -> list[HumanMessage]:
        # Three, not two: with two, messages[1] and messages[-1] are the same
        # entry, so a "last message" that is really an index-1 lookup passes.
        return [
            HumanMessage(content="first", id="m1"),
            HumanMessage(content="second", id="m2"),
            HumanMessage(content="third", id="m3"),
        ]

    async def test_the_mark_names_the_last_message_under_this_thread_s_key(self) -> None:
        fake = _fake_redis(None)

        with patch(f"{NODE}.redis_cache", fake):
            await _mark_ingested("u1", "t1", self._messages())

        fake.client.set.assert_awaited_once_with(
            MEMORY_INGEST_MARK_KEY.format(user_id="u1", thread_id="t1"),
            "m3",
            ex=MEMORY_INGEST_MARK_TTL,
        )

    @pytest.mark.parametrize(
        ("thread_id", "messages"),
        [
            (None, [HumanMessage(content="x", id="m1")]),
            ("t1", []),
            ("t1", [HumanMessage(content="x")]),
        ],
        ids=["no thread to key on", "nothing was ingested", "last message has no id"],
    )
    async def test_nothing_is_written_when_there_is_no_mark_to_write(
        self, thread_id: str | None, messages: list[HumanMessage]
    ) -> None:
        """Each guard stands alone: any one failing must stop the write."""
        fake = _fake_redis(None)

        with patch(f"{NODE}.redis_cache", fake):
            await _mark_ingested("u1", thread_id, messages)

        fake.client.set.assert_not_awaited()

    async def test_nothing_is_written_without_a_redis_client(self) -> None:
        with patch(f"{NODE}.redis_cache", SimpleNamespace(client=None)):
            await _mark_ingested("u1", "t1", self._messages())  # must not raise


@pytest.mark.unit
class TestTheIngestionHandoff:
    """What the background task passes to each collaborator: swap an id or prompt and extraction still "succeeds" wrongly."""

    @staticmethod
    def _thread() -> list[AnyMessage]:
        return [
            HumanMessage(content="my anniversary is October 19", id="m1"),
            HumanMessage(content="I moved to Bangalore last week", id="m2"),
        ]

    async def _run(
        self,
        *,
        messages: list[AnyMessage] | None = None,
        user_id: str = "u1",
        session_id: str | None = "t1",
        extraction_prompt: str | None = "pull out slack ids",
        subagent_id: str | None = "slack",
        user_name: str | None = "Sam",
    ) -> dict[str, MagicMock]:
        engine = MagicMock()
        engine.retain = AsyncMock(return_value=None)
        fake = _fake_redis(None)
        with (
            patch(f"{NODE}.memory_engine", engine),
            patch(f"{NODE}.redis_cache", fake),
        ):
            await _store_user_memory_background(
                messages=self._thread() if messages is None else messages,
                turn=IngestTurn(
                    user_id=user_id,
                    session_id=session_id,
                    extraction_prompt=extraction_prompt,
                    subagent_id=subagent_id,
                    user_name=user_name,
                ),
            )
        return {"retain": engine.retain, "redis": fake.client}

    async def test_the_extraction_is_billed_to_the_user_it_came_from(self) -> None:
        """user_id keys the memory rows AND the mark."""
        calls = await self._run()

        calls["retain"].assert_awaited_once()
        args, kwargs = calls["retain"].await_args
        assert args[0] == "u1"
        assert kwargs["source_type"] == MemorySourceType.CONVERSATION

    async def test_the_integration_hints_and_user_name_ride_along(self) -> None:
        """Dropped, extraction silently degrades to generic and nothing fails."""
        calls = await self._run()

        _, kwargs = calls["retain"].await_args
        assert kwargs["extraction_hints"] == "pull out slack ids"
        assert kwargs["user_name"] == "Sam"

    async def test_the_transcript_handed_over_is_the_formatted_one(self) -> None:
        calls = await self._run()

        args, _ = calls["retain"].await_args
        assert args[1] == [
            {"role": "user", "content": "my anniversary is October 19"},
            {"role": "user", "content": "I moved to Bangalore last week"},
        ]

    async def test_the_mark_is_read_and_written_under_the_same_user_s_thread(self) -> None:
        calls = await self._run()

        key = MEMORY_INGEST_MARK_KEY.format(user_id="u1", thread_id="t1")
        # Both halves, together: a read keyed to a different user than the write
        # computes the delta against somebody else's progress, and the thread
        # re-ingests forever.
        calls["redis"].get.assert_awaited_once_with(key)
        calls["redis"].set.assert_awaited_once_with(key, "m2", ex=MEMORY_INGEST_MARK_TTL)

    async def test_a_delta_run_hands_the_extractor_a_fenced_transcript(self) -> None:
        """context_count draws the fence in the transcript retain() receives; lose it and extracted messages arrive unmarked."""
        engine = MagicMock()
        engine.retain = AsyncMock(return_value=None)
        messages = [HumanMessage(content=f"message {i}", id=f"m{i}") for i in range(4)]

        with (
            patch(f"{NODE}.memory_engine", engine),
            patch(f"{NODE}.redis_cache", _fake_redis("m1")),
        ):
            await _store_user_memory_background(
                messages=messages,
                turn=IngestTurn(
                    user_id="u1",
                    session_id="t1",
                    extraction_prompt=None,
                    subagent_id=None,
                    user_name=None,
                ),
            )

        transcript = last_await(engine.retain).args[1]
        assert transcript[0] == {
            "role": "transcript",
            "content": "--- earlier context: already extracted, do NOT re-extract ---",
        }
        assert {
            "role": "transcript",
            "content": "--- new since the last extraction ---",
        } in transcript

    @pytest.mark.regression
    async def test_a_failed_extraction_leaves_the_mark_and_is_counted(self) -> None:
        """An outage looked like "nothing to remember", so that turn was never learned from."""
        engine = MagicMock()
        engine.retain = AsyncMock(side_effect=MemoryExtractionError("down"))
        redis = _fake_redis(None)
        failed = MEMORY_JOB_TOTAL.labels("retain", "failed")
        before = failed._value.get()

        with patch(f"{NODE}.memory_engine", engine), patch(f"{NODE}.redis_cache", redis):
            await _store_user_memory_background(
                messages=self._thread(),
                turn=IngestTurn(
                    user_id="u1",
                    session_id="t1",
                    extraction_prompt=None,
                    subagent_id=None,
                    user_name=None,
                ),
            )

        redis.client.set.assert_not_awaited()
        assert failed._value.get() == before + 1

    async def test_the_memory_is_learned_from_this_conversation(self) -> None:
        engine = MagicMock()
        engine.retain = AsyncMock(return_value=None)
        is_system = AsyncMock(return_value=False)

        with (
            patch(f"{NODE}.conversation_repository.is_system_generated", is_system),
            patch(f"{NODE}.memory_engine", engine),
            patch(f"{NODE}.redis_cache", _fake_redis(None)),
        ):
            await _store_user_memory_background(
                messages=self._thread(),
                turn=IngestTurn(
                    user_id="u1",
                    session_id="t1",
                    extraction_prompt=None,
                    subagent_id=None,
                    user_name=None,
                    conversation_id="c1",
                ),
            )

        is_system.assert_awaited_once_with("c1")
        assert last_await(engine.retain).kwargs["conversation_id"] == "c1"

    async def test_a_skipped_system_conversation_says_so_in_the_wide_event(self) -> None:
        """Without the reason on the event, a skipped ingestion and a broken one look the same in Loki."""
        engine = MagicMock()
        engine.retain = AsyncMock(return_value=None)

        with (
            patch(
                f"{NODE}.conversation_repository.is_system_generated", AsyncMock(return_value=True)
            ),
            patch(f"{NODE}.memory_engine", engine),
            patch(f"{NODE}.redis_cache", _fake_redis(None)),
        ):
            recorder = WideEventRecorder()
            with patch("shared.py.wide_events._loguru", recorder):
                await _store_user_memory_background(
                    messages=self._thread(),
                    turn=IngestTurn(
                        user_id="u1",
                        session_id="t1",
                        extraction_prompt=None,
                        subagent_id=None,
                        user_name=None,
                        conversation_id="c1",
                    ),
                )

        assert recorder.event("memory_retain")["memory_ingest"] == {
            "skipped": "system_generated_conversation"
        }

    async def test_the_wide_event_counts_the_thread_the_delta_and_the_context(self) -> None:
        """These numbers caught one conversation being re-extracted 76 times; the delta is a subtraction, not an addition."""
        messages = [HumanMessage(content=f"message {i}", id=f"m{i}") for i in range(10)]
        engine = MagicMock()
        engine.retain = AsyncMock(return_value=None)

        with (
            patch(f"{NODE}.memory_engine", engine),
            patch(f"{NODE}.redis_cache", _fake_redis("m2")),
        ):
            recorder = WideEventRecorder()
            with patch("shared.py.wide_events._loguru", recorder):
                await _store_user_memory_background(
                    messages=messages,
                    turn=IngestTurn(
                        user_id="u1",
                        session_id="t1",
                        extraction_prompt=None,
                        subagent_id=None,
                        user_name=None,
                    ),
                )

        assert recorder.event("memory_retain")["memory_ingest"] == {
            "thread_messages": 10,
            "ingested_messages": 7,
            "context_messages": 3,
        }


@pytest.mark.unit
class TestTrivialDeltaGate:
    """A turn whose NEW material is pure chatter must not buy an extraction.

    The node's worth-learning check reads the whole thread, but the extractor
    is billed for the delta — so in a long thread every "ok"/"thanks" turn
    passed the thread-level check on the strength of an OLD message and paid a
    full extraction call for nothing (measured: half of production extraction
    calls yield zero facts and zero journal entries). The delta itself must
    carry either substantive user text or tool activity (a short "yes" that
    triggered real work still journals what was done).
    """

    @staticmethod
    def _thread() -> list[AnyMessage]:
        """m1/m2 already extracted (substantive), m3/m4 the new trivial turn."""
        return [
            HumanMessage(content="my anniversary is October 19", id="m1"),
            AIMessage(content="Noted — I have saved that.", id="m2"),
            HumanMessage(content="ok", id="m3"),
            AIMessage(content="Anything else?", id="m4"),
        ]

    async def _run(self, messages: list[AnyMessage], mark: str | None) -> dict[str, AsyncMock]:
        engine = MagicMock()
        engine.retain = AsyncMock(return_value=None)
        fake = _fake_redis(mark)
        with (
            patch(f"{NODE}.memory_engine", engine),
            patch(f"{NODE}.redis_cache", fake),
        ):
            await _store_user_memory_background(
                messages=messages,
                turn=IngestTurn(
                    user_id="u1",
                    session_id="t1",
                    extraction_prompt=None,
                    subagent_id=None,
                    user_name=None,
                ),
            )
        return {"retain": engine.retain, "set": fake.client.set}

    @pytest.mark.regression
    async def test_a_chatter_only_delta_is_not_extracted(self) -> None:
        calls = await self._run(self._thread(), mark="m2")

        calls["retain"].assert_not_awaited()

    @pytest.mark.regression
    async def test_a_skipped_delta_does_not_advance_the_mark(self) -> None:
        """The trivial turn stays in the next delta so its content is extracted alongside a later substantive turn."""
        calls = await self._run(self._thread(), mark="m2")

        calls["set"].assert_not_awaited()

    @pytest.mark.regression
    async def test_a_skipped_delta_says_so_in_the_wide_event(self) -> None:
        """Without the reason on the event, a deliberately skipped turn and a broken ingestion look identical in Loki."""
        engine = MagicMock()
        engine.retain = AsyncMock(return_value=None)
        with (
            patch(f"{NODE}.memory_engine", engine),
            patch(f"{NODE}.redis_cache", _fake_redis("m2")),
        ):
            recorder = WideEventRecorder()
            with patch("shared.py.wide_events._loguru", recorder):
                await _store_user_memory_background(
                    messages=self._thread(),
                    turn=IngestTurn(
                        user_id="u1",
                        session_id="t1",
                        extraction_prompt=None,
                        subagent_id=None,
                        user_name=None,
                    ),
                )

        assert recorder.event("memory_retain")["memory_ingest"] == {
            "skipped": "trivial_delta",
            "thread_messages": 4,
            "delta_messages": 2,
        }

    async def test_a_short_confirmation_that_triggered_work_is_still_extracted(self) -> None:
        """The tool activity is the substance, not the user's word count."""
        messages: list[AnyMessage] = [
            HumanMessage(content="send that email to the team please", id="m1"),
            AIMessage(content="Ready to send — confirm?", id="m2"),
            HumanMessage(content="yes", id="m3"),
            AIMessage(
                content="",
                tool_calls=[{"id": "tc1", "name": "send_email", "args": {}}],
                id="m4",
            ),
            ToolMessage(content="sent", tool_call_id="tc1", id="m5"),
            AIMessage(content="Done — it is sent.", id="m6"),
        ]

        calls = await self._run(messages, mark="m2")

        calls["retain"].assert_awaited_once()

    async def test_a_substantive_delta_is_still_extracted(self) -> None:
        messages: list[AnyMessage] = [
            HumanMessage(content="my anniversary is October 19", id="m1"),
            AIMessage(content="Noted.", id="m2"),
            HumanMessage(content="I also moved to Bangalore last week", id="m3"),
            AIMessage(content="Got it.", id="m4"),
        ]

        calls = await self._run(messages, mark="m2")

        calls["retain"].assert_awaited_once()

    async def test_a_first_ingestion_with_a_substantive_thread_still_runs(self) -> None:
        """No mark: the delta is the whole thread, so the gate must agree rather than double-veto."""
        calls = await self._run(self._thread(), mark=None)

        calls["retain"].assert_awaited_once()

    @pytest.mark.regression
    async def test_the_time_slot_message_is_not_substance(self) -> None:
        """Re-stamped every turn, the time slot lands in EVERY delta; measured live, it made the gate a no-op across five turns."""
        messages: list[AnyMessage] = [
            HumanMessage(content="my anniversary is October 19", id="m1"),
            AIMessage(content="Noted.", id="m2"),
            mark_message(
                HumanMessage(content="Current time: 2026-08-27 01:00 IST", id="m3"),
                TIME_CONTEXT_MARKER,
            ),
            HumanMessage(content="ok", id="m4"),
            AIMessage(content="Anything else?", id="m5"),
        ]

        calls = await self._run(messages, mark="m2")

        calls["retain"].assert_not_awaited()


@pytest.mark.unit
class TestWhatTheNodeSpawns:
    """The node's whole job is handing the right arguments to the background task; it returns state either way."""

    @staticmethod
    def _spawn_capture() -> tuple[MagicMock, MagicMock]:
        spawn = MagicMock(side_effect=lambda coro, **kw: coro.close() or MagicMock())
        return spawn, MagicMock()

    async def test_the_task_is_named_so_it_is_identifiable_in_flight(self) -> None:
        """An unnamed task is unattributable in a trace."""
        spawn, store = self._spawn_capture()
        state = State(messages=[HumanMessage(content="my anniversary is October 19")])
        config: RunnableConfig = {"configurable": {"user_id": "u1", "thread_id": "t1"}}

        with (
            patch(f"{NODE}._store_user_memory_background", new_callable=AsyncMock),
            patch(f"{NODE}.spawn_background_task", spawn),
        ):
            await memory_node(state, config, store)

        assert spawn.call_args.kwargs["name"] == "user_memory"

    async def test_the_subagent_s_extraction_prompt_reaches_the_task(self) -> None:
        """Drop the prompt and every integration turn extracts with generic hints."""
        spawn, store = self._spawn_capture()
        state = State(messages=[HumanMessage(content="my anniversary is October 19")])
        config: RunnableConfig = {
            "configurable": {"user_id": "u1", "thread_id": "t1", "subagent_id": "slack"}
        }

        with (
            patch(f"{NODE}._store_user_memory_background", new_callable=AsyncMock) as background,
            patch(f"{NODE}.spawn_background_task", spawn),
            patch(f"{NODE}.get_memory_extraction_prompt", return_value="slack hints"),
        ):
            await memory_node(state, config, store)

        assert background.call_args.kwargs["turn"].extraction_prompt == "slack hints"
        assert background.call_args.kwargs["turn"].subagent_id == "slack"

    async def test_the_user_name_reaches_the_task(self) -> None:
        """Retain uses it to attribute first-person facts to a named person."""
        spawn, store = self._spawn_capture()
        state = State(messages=[HumanMessage(content="my anniversary is October 19")])
        config: RunnableConfig = {
            "configurable": {"user_id": "u1", "thread_id": "t1", "user_name": "Sam"}
        }

        with (
            patch(f"{NODE}._store_user_memory_background", new_callable=AsyncMock) as background,
            patch(f"{NODE}.spawn_background_task", spawn),
        ):
            await memory_node(state, config, store)

        assert background.call_args.kwargs["turn"].user_name == "Sam"

    async def test_pure_handoff_turn_defers_memory_extraction_until_delivery(self) -> None:
        """Pure call_executor turns skip extraction without advancing the mark; delivery ingests the user's words and the report."""
        spawn, store = self._spawn_capture()
        config: RunnableConfig = {
            "configurable": {"user_id": "u1", "thread_id": "t1", "conversation_id": "c1"}
        }
        fake_redis = _fake_redis(None)
        handoff_messages: list[AnyMessage] = [
            HumanMessage(content="I moved to Berlin; check my Acme emails", id="m1"),
            AIMessage(
                content="", tool_calls=[{"name": "call_executor", "args": {}, "id": "e1"}], id="m2"
            ),
        ]
        with (
            patch(f"{NODE}._store_user_memory_background", new_callable=AsyncMock) as background,
            patch(f"{NODE}._precompute_next_turn_background", new_callable=AsyncMock) as precompute,
            patch(f"{NODE}.spawn_background_task", spawn),
            patch(f"{NODE}.redis_cache", fake_redis),
        ):
            await memory_node(State(messages=handoff_messages), config, store)
        precompute.assert_not_called()
        background.assert_not_called()
        fake_redis.client.set.assert_not_awaited()

        delivery_messages: list[AnyMessage] = [
            *handoff_messages,
            ToolMessage(content="Handed to executor.", tool_call_id="e1", id="m3"),
            HumanMessage(content="[Background work finished.] Found two emails.", id="m4"),
            AIMessage(content="Found two urgent emails from Acme.", id="m5"),
        ]
        engine = MagicMock()
        engine.retain = AsyncMock(return_value=None)
        with (
            patch(f"{NODE}.redis_cache", fake_redis),
            patch(
                f"{NODE}.conversation_repository.is_system_generated",
                AsyncMock(return_value=False),
            ),
            patch(f"{NODE}.memory_engine", engine),
        ):
            await _store_user_memory_background(
                messages=delivery_messages,
                turn=IngestTurn(
                    user_id="u1",
                    session_id="t1",
                    extraction_prompt=None,
                    subagent_id=None,
                    user_name="Sam",
                    conversation_id="c1",
                ),
            )
        engine.retain.assert_awaited_once()
        retained_transcript = engine.retain.call_args.args[1]
        assert any(
            entry["role"] == "user" and "I moved to Berlin" in entry["content"]
            for entry in retained_transcript
        )
        assert any(
            entry["role"] == "gaia" and "Found two urgent emails from Acme." in entry["content"]
            for entry in retained_transcript
        )
        fake_redis.client.set.assert_awaited_once_with(
            MEMORY_INGEST_MARK_KEY.format(user_id="u1", thread_id="t1"),
            "m5",
            ex=MEMORY_INGEST_MARK_TTL,
        )

    async def test_handoff_with_inline_ack_still_defers_until_delivery(self) -> None:
        """An inline ack text beside call_executor is still a pure handoff and defers extraction/precompute."""
        spawn, store = self._spawn_capture()
        config: RunnableConfig = {
            "configurable": {"user_id": "u1", "thread_id": "t1", "conversation_id": "c1"}
        }
        handoff_messages: list[AnyMessage] = [
            HumanMessage(content="check my Acme emails", id="m1"),
            AIMessage(
                content="Checking your inbox.",
                tool_calls=[{"name": "call_executor", "args": {}, "id": "e1"}],
                id="m2",
            ),
        ]
        with (
            patch(f"{NODE}._store_user_memory_background", new_callable=AsyncMock) as background,
            patch(f"{NODE}._precompute_next_turn_background", new_callable=AsyncMock) as precompute,
            patch(f"{NODE}.spawn_background_task", spawn),
        ):
            await memory_node(State(messages=handoff_messages), config, store)
        precompute.assert_not_called()
        background.assert_not_called()

    async def test_refused_handoff_followed_by_later_reply_does_ingest(self) -> None:
        """When call_executor fails and a later AIMessage answers the user in words, learning runs."""
        spawn, store = self._spawn_capture()
        config: RunnableConfig = {
            "configurable": {"user_id": "u1", "thread_id": "t1", "conversation_id": "c1"}
        }
        messages: list[AnyMessage] = [
            HumanMessage(content="I moved to Berlin; check my Acme emails", id="m1"),
            AIMessage(
                content="Checking your inbox.",
                tool_calls=[{"name": "call_executor", "args": {}, "id": "e1"}],
                id="m2",
            ),
            ToolMessage(content="Error: executor unavailable", tool_call_id="e1", id="m3"),
            AIMessage(content="I couldn't reach your inbox just now.", id="m4"),
        ]
        with (
            patch(f"{NODE}._store_user_memory_background", new_callable=AsyncMock) as background,
            patch(f"{NODE}._precompute_next_turn_background", new_callable=AsyncMock) as precompute,
            patch(f"{NODE}.spawn_background_task", spawn),
        ):
            await memory_node(State(messages=messages), config, store)
        precompute.assert_called_once()
        background.assert_called_once()

    async def test_rapid_turns_on_same_thread_coalesce_to_newest_generation(self) -> None:
        """When turn 2 queues while turn 1 waits, only turn 2 invokes memory_engine.retain."""
        from app.agents.core.nodes.memory_node import _latest_ingest_gen

        key = ("u-coal", "t-coal")
        _latest_ingest_gen.pop(key, None)
        _latest_ingest_gen[key] = 2
        engine = MagicMock()
        engine.retain = AsyncMock(return_value=None)
        fake_redis = _fake_redis(None)
        msgs: list[AnyMessage] = [
            HumanMessage(content="first message", id="m1"),
            AIMessage(content="first reply", id="m2"),
        ]
        with (
            patch(f"{NODE}.redis_cache", fake_redis),
            patch(
                f"{NODE}.conversation_repository.is_system_generated",
                AsyncMock(return_value=False),
            ),
            patch(f"{NODE}.memory_engine", engine),
        ):
            await _store_user_memory_background(
                messages=msgs,
                turn=IngestTurn(
                    user_id="u-coal",
                    session_id="t-coal",
                    extraction_prompt=None,
                    subagent_id=None,
                    user_name="Sam",
                    conversation_id="c-coal",
                    generation=1,
                ),
            )
            engine.retain.assert_not_awaited()
            await _store_user_memory_background(
                messages=[*msgs, HumanMessage(content="second message", id="m3")],
                turn=IngestTurn(
                    user_id="u-coal",
                    session_id="t-coal",
                    extraction_prompt=None,
                    subagent_id=None,
                    user_name="Sam",
                    conversation_id="c-coal",
                    generation=2,
                ),
            )
        engine.retain.assert_awaited_once()
        assert key not in _latest_ingest_gen


class TestConversationSummaryIsNotUserSpeech:
    """Regression: the summary rides the thread as a HumanMessage and was read as the user's words.

    It is GAIA-authored, so it must never count as user content nor be shown to
    the extractor under the user role.
    """

    _summary = HumanMessage(
        content="Here is a summary of the conversation to date:\n\n- User lives in Berlin.",
        additional_kwargs={"lc_source": "summarization"},
        id="summary",
    )

    def test_a_summary_alone_is_not_worth_learning(self) -> None:
        worth, _ = _check_worth_learning([self._summary])
        assert worth is False

    def test_a_summary_is_never_labelled_as_the_user(self) -> None:
        formatted = _format_messages_for_user_memory(
            [self._summary, HumanMessage("hi there", id="h")]
        )
        assert [entry["role"] for entry in formatted] == ["gaia", "user"]


class TestPrecomputeNextTurnBackground:
    """The fire-and-forget precompute: its failure is recorded, never raised."""

    async def test_a_failed_precompute_is_recorded_on_its_own_event_and_not_raised(self) -> None:
        recorder = WideEventRecorder()
        with (
            patch(f"{NODE}.precompute_next_turn", new=AsyncMock(side_effect=RuntimeError("boom"))),
            patch("shared.py.wide_events._loguru", recorder),
        ):
            await _precompute_next_turn_background("u1", "c1", [])

        event = recorder.event("memory_precompute")
        assert event["user"] == {"id": "u1"}
        assert event["outcome"] == "failed"
        assert event["errors"][0]["error_type"] == "RuntimeError"
