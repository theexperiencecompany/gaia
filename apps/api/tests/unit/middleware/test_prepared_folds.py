"""A worker's history summary is written ahead in the background and swapped in at the trigger.

Real: the summarization middleware, its selection, archive call and store. Replaced: the model,
the workspace write and LangGraph's config context.
"""

import asyncio
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any, cast
from unittest.mock import AsyncMock, patch

from langchain.agents.middleware.types import AgentState
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    RemoveMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.runtime import Runtime
from pydantic import PrivateAttr
import pytest

from app.agents.context.slots import is_conversation_summary
from app.agents.llm.recorded import RecordedChatModel
from app.agents.middleware import summarization as summarization_module
from app.agents.middleware.factory import (
    create_comms_middleware,
    create_executor_middleware,
    create_subagent_middleware,
)
from app.agents.middleware.summarization import (
    NEWER_STEPS_NOTE,
    SUMMARY_RECORD_KEY,
    RunFolds,
    WorkspaceArchivingSummarizationMiddleware,
)
from app.constants.llm import HISTORY_FOLD_LABEL
from app.constants.llm_ledger import LlmStep
from app.constants.summarization import (
    PREPARED_FOLD_TTL_SECONDS,
    WORKER_FOLD_PREPARE_TOKENS,
    WORKER_FOLD_TRIGGER_TOKENS,
    WORKER_SUMMARY_APPEND_MAX_TOKENS,
)
from tests._harness.loop_clock import LoopClock
from tests._harness.waits import quiet
from tests.model_wire import LedgerRecorder

#: One token per message: the summary starts at 6 foldable messages and is applied at 10.
PREPARE_AT, TRIGGER, KEEP = 6, 10, 4
THREAD = "executor_t1"


class Summarizer(BaseChatModel):
    """Answers each summary call with its number, after whatever before_reply waits for."""

    _prompts: list[str] = PrivateAttr(default_factory=list)
    _system_prompts: list[str] = PrivateAttr(default_factory=list)
    _before_reply: Callable[[int], Awaitable[None]] | None = PrivateAttr(default=None)

    @property
    def prompts(self) -> list[str]:
        return self._prompts

    @property
    def system_prompts(self) -> list[str]:
        return self._system_prompts

    def before_reply(self, wait: Callable[[int], Awaitable[None]]) -> None:
        self._before_reply = wait

    @property
    def _llm_type(self) -> str:
        return "summarizer"

    def _generate(self, *args: Any, **kwargs: Any) -> ChatResult:
        raise NotImplementedError

    async def _agenerate(self, messages: list[BaseMessage], *_: Any, **__: Any) -> ChatResult:
        self._system_prompts.append(str(messages[0].content) if len(messages) > 1 else "")
        self._prompts.append(str(messages[-1].content))
        number = len(self._prompts)
        if self._before_reply is not None:
            await self._before_reply(number)
        usage = {"input_tokens": 100, "output_tokens": 10, "total_tokens": 110}
        reply = AIMessage(
            content=f"SUMMARY {number}",
            usage_metadata=cast(Any, usage),
            response_metadata={"model_name": "m"},
        )
        return ChatResult(generations=[ChatGeneration(message=reply)])


class _RecordedSummarizer(RecordedChatModel, Summarizer):
    """The summarizer as GAIA builds its models: each request writes its own row."""

    model: str = "m"


@pytest.fixture(autouse=True)
def _seams(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("LANGCHAIN_TRACING", "LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING"):
        monkeypatch.delenv(var, raising=False)
    config = {"configurable": {"thread_id": THREAD, "user_id": "u"}}
    monkeypatch.setattr(summarization_module, "get_config", lambda: config)
    stored = AsyncMock(return_value=(None, "/workspace/archives/a.json"))
    monkeypatch.setattr(summarization_module, "write_session_file", stored)


def _middleware(
    model: Summarizer, run: RunFolds = RunFolds("executor_agent", PREPARE_AT)
) -> WorkspaceArchivingSummarizationMiddleware:
    return WorkspaceArchivingSummarizationMiddleware(
        model=model,
        trigger=("tokens", TRIGGER),
        keep=("tokens", KEEP),
        token_counter=lambda messages: len(list(messages)),
        run=run,
    )


def _step(number: int) -> list[AnyMessage]:
    call = {"name": "fetch", "args": {"n": number}, "id": f"c{number}"}
    return [
        AIMessage(content="", tool_calls=[cast(Any, call)], id=f"a{number}"),
        ToolMessage(content=f"found {number}", tool_call_id=f"c{number}", id=f"r{number}"),
    ]


def _run(steps: int) -> list[AnyMessage]:
    """Return a brief and that many finished steps, two foldable messages each."""
    brief: list[AnyMessage] = [HumanMessage(content="Fetch every record.", id="brief")]
    return [*brief, *(m for n in range(steps) for m in _step(n))]


async def _before_model(
    mw: WorkspaceArchivingSummarizationMiddleware, messages: list[AnyMessage], **state: Any
) -> list[AnyMessage]:
    """Run the hook and return the thread as the graph's reducer would leave it."""
    given = cast("AgentState[object]", {"messages": messages, **state})
    update = await mw.abefore_model(given, Runtime(context=None))
    # The model call that follows the hook is where a background summary gets to run.
    await asyncio.sleep(0)
    if update is None:
        return messages
    writes = cast("list[AnyMessage | RemoveMessage]", update["messages"])
    gone = {m.id for m in writes if isinstance(m, RemoveMessage)}
    put = {m.id: m for m in writes if not isinstance(m, RemoveMessage)}
    return [put.get(m.id, m) for m in messages if m.id not in gone]


async def _written_ahead(mw: WorkspaceArchivingSummarizationMiddleware) -> None:
    """Wait for the summary mw started ahead of the trigger, when it has started one."""
    if (held := mw._prepared.get(THREAD)) is not None:
        await asyncio.wait({held.summary})


def _ids(messages: list[AnyMessage]) -> list[str | None]:
    return [m.id for m in messages]


async def test_the_summary_starts_under_the_trigger_and_is_applied_at_it() -> None:
    model = Summarizer()
    mw = _middleware(model)

    assert _ids(await _before_model(mw, _run(3))) == _ids(_run(3)), "the thread was touched early"
    await _written_ahead(mw)
    assert len(model.prompts) == 1

    thread = await _before_model(mw, _run(5))

    assert len(model.prompts) == 1, "the run summarized again instead of using the prepared one"
    assert _ids(thread) == ["brief", "a0", "a3", "r3", "a4", "r4"]
    assert is_conversation_summary(thread[1])
    assert "SUMMARY 1" in str(thread[1].content)
    assert "/workspace/archives/a.json" in str(thread[1].content)
    # What it wrote about is exactly what it replaced.
    assert all(f"found {n}" in model.prompts[0] for n in range(3))
    assert "found 3" not in model.prompts[0]


async def test_nothing_starts_below_prepare_at() -> None:
    model = Summarizer()
    mw = _middleware(model)
    await _before_model(mw, _run(2))
    assert mw._prepared.get(THREAD) is None
    assert model.prompts == []


async def test_a_prepared_summary_is_not_started_again_while_the_run_grows() -> None:
    model = Summarizer()
    mw = _middleware(model)
    await _before_model(mw, _run(3))
    await _before_model(mw, _run(4))
    await _written_ahead(mw)
    assert len(model.prompts) == 1


async def test_a_summary_still_running_at_the_trigger_is_waited_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = LoopClock(monkeypatch)
    clock.read_by(summarization_module)
    model = Summarizer()
    release = asyncio.Event()

    async def held(_number: int) -> None:
        await release.wait()

    model.before_reply(held)
    mw = _middleware(model)
    await _before_model(mw, _run(3))
    with patch.object(summarization_module, "observe_history_fold_wait") as observed:
        clock.move(1)
        folding = asyncio.create_task(_before_model(mw, _run(5)))
        await quiet()
        assert not folding.done()

        clock.move(2)
        release.set()
        thread = await folding
    # The reported wait is the time the run was held, not the summary's own duration.
    assert observed.call_args.args[0] == pytest.approx(2)
    assert "SUMMARY 1" in str(thread[1].content)
    assert len(model.prompts) == 1


async def test_a_failed_background_summary_folds_inline() -> None:
    model = Summarizer()

    async def fail_first(number: int) -> None:
        if number == 1:
            raise ValueError("provider down")

    model.before_reply(fail_first)
    mw = _middleware(model)
    await _before_model(mw, _run(3))
    await _written_ahead(mw)

    thread = await _before_model(mw, _run(5))
    assert "SUMMARY 2" in str(thread[1].content)
    assert _ids(thread)[-KEEP:] == ["a3", "r3", "a4", "r4"]


@pytest.mark.parametrize("change", ["edited", "removed", "verbatim"])
async def test_a_prepared_fold_that_no_longer_fits_is_dropped(change: str) -> None:
    model = Summarizer()
    mw = _middleware(model)
    await _before_model(mw, _run(3))
    await _written_ahead(mw)

    messages, state = _run(6), {}
    if change == "edited":
        messages[2] = ToolMessage(content="corrected", tool_call_id="c0", id="r0")
    elif change == "removed":
        del messages[1:3]
    else:
        state = {"verbatim_message_ids": ["r1"]}
    thread = await _before_model(mw, messages, **state)

    assert len(model.prompts) == 2
    assert "SUMMARY 2" in "".join(str(m.content) for m in thread)
    if change == "edited":
        assert "corrected" in model.prompts[1]
    if change == "verbatim":
        assert {"a1", "r1"} <= set(_ids(thread))


async def test_a_late_result_of_a_folded_call_is_never_left_without_its_call() -> None:
    model = Summarizer()
    mw = _middleware(model)
    pending = [*_run(3), _step(3)[0]]
    await _before_model(mw, pending)
    await _written_ahead(mw)

    thread = await _before_model(mw, _run(6))
    calls = {tc["id"] for m in thread if isinstance(m, AIMessage) for tc in m.tool_calls}
    results = {m.tool_call_id for m in thread if isinstance(m, ToolMessage)}
    assert results == calls


async def test_a_tail_past_the_trigger_on_its_own_is_folded_into() -> None:
    model = Summarizer()
    mw = _middleware(model)
    await _before_model(mw, _run(3))
    await _written_ahead(mw)

    thread = await _before_model(mw, _run(12))
    assert _ids(thread) == ["brief", "a0", "a10", "r10", "a11", "r11"]
    assert "SUMMARY 2" in str(thread[1].content)


async def test_an_unused_summary_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = LoopClock(monkeypatch)
    model = Summarizer()
    mw = _middleware(model)
    await _before_model(mw, _run(3))
    held = mw._prepared.get(THREAD)
    assert held is not None
    # A failed background task is reported by its name.
    assert held.summary.get_name() == HISTORY_FOLD_LABEL
    clock.move(PREPARED_FOLD_TTL_SECONDS)
    await quiet()
    assert mw._prepared.get(THREAD) is None


async def test_an_old_expiry_leaves_the_newer_fold(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = LoopClock(monkeypatch)
    mw = _middleware(Summarizer())
    await _before_model(mw, _run(3))
    clock.move(PREPARED_FOLD_TTL_SECONDS / 2)
    edited = _run(3)
    edited[2] = ToolMessage(content="corrected", tool_call_id="c0", id="r0")
    await _before_model(mw, edited)
    clock.move(PREPARED_FOLD_TTL_SECONDS / 2)
    await quiet()
    held = mw._prepared.get(THREAD)
    assert held is not None and held.folded[1].content == "corrected"


async def test_two_threads_never_share_a_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    model = Summarizer()
    mw = _middleware(model)
    await _before_model(mw, _run(3))
    await _written_ahead(mw)
    other = {"configurable": {"thread_id": "executor_t2", "user_id": "u2"}}
    monkeypatch.setattr(summarization_module, "get_config", lambda: other)
    thread = await _before_model(mw, _run(5))
    assert "SUMMARY 2" in str(thread[1].content)


async def test_a_run_cancelled_while_waiting_cancels_its_summary() -> None:
    model = Summarizer()
    asked, cancelled = asyncio.Event(), asyncio.Event()

    async def hang(_number: int) -> None:
        asked.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    model.before_reply(hang)
    mw = _middleware(model)
    await _before_model(mw, _run(3))
    await asked.wait()
    folding = asyncio.create_task(_before_model(mw, _run(5)))
    await quiet()
    folding.cancel()
    with pytest.raises(asyncio.CancelledError):
        await folding
    await asyncio.wait_for(cancelled.wait(), 1)


async def test_a_long_run_loses_no_step_and_keeps_its_tail() -> None:
    """Every step is either in the thread word for word or was given to a summary that is."""
    model = Summarizer()
    mw = _middleware(model)
    thread = _run(0)
    for number in range(60):
        thread = await _before_model(mw, [*thread, *_step(number)])
        await asyncio.sleep(0)
        assert _ids(thread)[-2:] == [f"a{number}", f"r{number}"]
        told = "".join(model.prompts)
        held = {m.id for m in thread}
        assert all(f"r{n}" in held or f"found {n}<" in told for n in range(number + 1))
    assert sum(is_conversation_summary(m) for m in thread) == 1
    # Each later summary was handed the one before it.
    assert all(f"SUMMARY {n}" in prompt for n, prompt in enumerate(model.prompts[1:], start=1))


async def _long_run(
    mw: WorkspaceArchivingSummarizationMiddleware, steps: int
) -> list[list[AnyMessage]]:
    """Drive a run of that many steps; return the thread right after each fold."""
    thread, after_fold, last = _run(0), [], ""
    for number in range(steps):
        thread = await _before_model(mw, [*thread, *_step(number)])
        await _written_ahead(mw)
        summary = next((m for m in thread if is_conversation_summary(m)), None)
        if summary is not None and summary.content != last:
            last = str(summary.content)
            after_fold.append(thread)
    return after_fold


async def test_a_worker_appends_to_its_summary_and_never_asks_for_it_again() -> None:
    model = Summarizer()
    # One token per message, so any single text is under the cap.
    folds = await _long_run(_middleware(model, RunFolds("a", PREPARE_AT, 1)), 20)

    texts = [str(next(m for m in t if is_conversation_summary(m)).content) for t in folds]
    assert len(texts) >= 3
    for number, text in enumerate(texts, start=1):
        assert [f"SUMMARY {n}" in text for n in range(1, number + 1)] == [True] * number
        # Each fold's archive stays reachable once the next summary is added under it.
        assert text.count("/workspace/archives/a.json") == number
        assert text.count("Here is a summary of the conversation to date") == 1
    second = model.prompts[1]
    sent = second[second.rindex("<recorded>") :]
    assert sent.count("SUMMARY 1") == 1
    assert sent.index("SUMMARY 1") < sent.index("</recorded>") < sent.index("<messages>")
    # Only what came after the first fold is summarized.
    assert "found 0<" not in sent and "found 3<" in sent


@pytest.mark.regression
@pytest.mark.parametrize("prepare_at", [PREPARE_AT, None])
async def test_the_summary_is_written_knowing_the_request_it_serves(prepare_at: int | None) -> None:
    """Regression: not shown the request, a summary dropped the amounts it asked for and the run made them up."""
    model = Summarizer()
    mw = _middleware(model, RunFolds("a", prepare_at, 1))
    await _long_run(mw, 12)
    assert len(model.prompts) >= 2
    for prompt in model.prompts:
        assert prompt.count("<request>\nFetch every record.\n</request>") == 1


@pytest.mark.regression
async def test_a_folded_run_is_told_its_newer_steps_follow_the_summary() -> None:
    """Regression: a summary written before the drafts were saved read as "not saved", so they were saved twice."""
    mw = _middleware(Summarizer(), RunFolds("a", PREPARE_AT, 1))
    folds = await _long_run(mw, 20)
    for thread in folds:
        summary = next(m for m in thread if is_conversation_summary(m))
        assert str(summary.content).count(NEWER_STEPS_NOTE) == 1
        assert NEWER_STEPS_NOTE not in str(summary.additional_kwargs[SUMMARY_RECORD_KEY])


async def test_older_conversation_is_summarized_without_the_running_request() -> None:
    """The request decides what its own steps must keep, never what an older exchange is worth."""
    model = Summarizer()
    older: list[AnyMessage] = [
        HumanMessage(content="old ask", id="old"),
        *_run(6)[1:],
        HumanMessage(content="new ask", id="new"),
    ]
    await _before_model(_middleware(model, RunFolds("a", None, 1)), older)
    assert len(model.prompts) == 1
    assert "new ask" not in model.prompts[0]


@pytest.mark.parametrize("append_up_to", [None, 0])
async def test_a_summary_past_the_cap_is_rewritten_whole(append_up_to: int | None) -> None:
    model = Summarizer()
    folds = await _long_run(_middleware(model, RunFolds("a", PREPARE_AT, append_up_to)), 12)
    last = str(next(m for m in folds[-1] if is_conversation_summary(m)).content)
    assert last.count("SUMMARY") == 1
    sent = model.prompts[1]
    assert "Reply with the summary only." in model.system_prompts[1]
    assert "<messages>" in sent
    assert "<recorded>\n" not in sent
    assert "SUMMARY 1" in sent[sent.index("<progress>\n") : sent.index("</progress>")]


async def test_a_summary_written_before_records_were_kept_is_rewritten_not_lost() -> None:
    """A thread folded by the previous release has a summary with no record on it."""
    model = Summarizer()
    mw = _middleware(model, RunFolds("a", None, 1))
    old = HumanMessage(
        content="OLD SUMMARY", id="s", additional_kwargs={"lc_source": "summarization"}
    )
    thread = await _before_model(mw, [_run(0)[0], old, *_run(6)[1:]])
    assert "OLD SUMMARY" in model.prompts[0]
    assert "<recorded>\n" not in model.prompts[0]
    assert "OLD SUMMARY" not in "".join(str(m.content) for m in thread)


async def test_a_thread_reloaded_from_its_checkpoint_still_uses_the_prepared_summary() -> None:
    """An approval pause or a retry reads the thread back from the checkpointer between the two calls."""
    model = Summarizer()
    mw = _middleware(model)
    await _before_model(mw, _run(3))
    await _written_ahead(mw)

    serde = JsonPlusSerializer()
    reloaded = cast("list[AnyMessage]", serde.loads_typed(serde.dumps_typed(_run(5))))
    thread = await _before_model(mw, reloaded)
    assert "SUMMARY 1" in str(thread[1].content)
    assert len(model.prompts) == 1


async def test_a_message_the_user_sends_mid_run_is_never_folded_away() -> None:
    model = Summarizer()
    mw = _middleware(model)
    await _before_model(mw, _run(3))
    await _written_ahead(mw)

    joined = HumanMessage(content="Skip the last one.", id="joined")
    thread = await _before_model(mw, [*_run(4), joined, *_run(6)[9:]])
    assert {"brief", "joined"} <= set(_ids(thread))
    assert "Skip the last one." not in "".join(model.prompts)


async def test_two_runs_at_once_each_get_their_own_history(monkeypatch: pytest.MonkeyPatch) -> None:
    """The executor's stack is one instance for the whole process."""
    model = Summarizer()
    mw = _middleware(model, RunFolds("a", PREPARE_AT, 1))
    current: ContextVar[str] = ContextVar("thread")

    def config() -> dict[str, dict[str, str]]:
        return {"configurable": {"thread_id": current.get(), "user_id": "u"}}

    monkeypatch.setattr(summarization_module, "get_config", config)

    async def drive(name: str) -> str:
        current.set(name)
        thread: list[AnyMessage] = [HumanMessage(content="go", id="brief")]
        for number in range(14):
            call = cast(Any, {"name": "fetch", "args": {}, "id": f"c{number}"})
            result = ToolMessage(
                content=f"{name} {number}", tool_call_id=f"c{number}", id=f"r{number}"
            )
            step = [AIMessage(content="", tool_calls=[call], id=f"a{number}"), result]
            thread = await _before_model(mw, [*thread, *step])
        return "".join(str(m.content) for m in thread)

    texts = dict(zip("AB", await asyncio.gather(drive("A"), drive("B")), strict=True))
    for prompt in model.prompts:
        assert (">A " in prompt) != (">B " in prompt), "one summary mixed two users' runs"
    assert "B " not in texts["A"] and "A " not in texts["B"]


async def test_a_later_request_appends_to_the_record_of_the_ones_before() -> None:
    """The executor keeps one thread per conversation, so a new request finds the last one's summary."""
    model = Summarizer()
    mw = _middleware(model, RunFolds("a", None, 1))
    thread = await _before_model(mw, _run(5))
    again = [*thread, *(m for n in range(5, 9) for m in _step(n))]
    thread = await _before_model(mw, [*again, HumanMessage(content="Now the rest.", id="next")])

    sent = model.prompts[1]
    assert sent.count("SUMMARY 1") == 1
    assert sent.index("SUMMARY 1") < sent.rindex("<messages>")
    text = str(next(m for m in thread if is_conversation_summary(m)).content)
    assert text.index("SUMMARY 1") < text.index("SUMMARY 2")


@pytest.mark.parametrize("append_up_to", [1, None])
async def test_a_summary_is_never_folded_on_its_own(append_up_to: int | None) -> None:
    """One step past the trigger by itself leaves only the old summary to fold, which frees nothing."""
    model = Summarizer()
    mw = _middleware(model, RunFolds("a", None, append_up_to))
    thread = await _before_model(mw, _run(5))
    summarized = thread[:2]
    assert is_conversation_summary(summarized[1])
    calls = [cast(Any, {"name": "fetch", "args": {}, "id": f"big{n}"}) for n in range(TRIGGER)]
    step = [
        AIMessage(content="", tool_calls=calls, id="big"),
        *(ToolMessage(content="x", tool_call_id=c["id"], id=c["id"]) for c in calls),
    ]
    grown = [*summarized, *step]
    assert await _before_model(mw, grown) == grown
    assert len(model.prompts) == 1


async def test_a_failed_append_keeps_the_record_and_the_history() -> None:
    model = Summarizer()

    async def fail_after_first(number: int) -> None:
        if number > 1:
            raise ValueError("provider down")

    model.before_reply(fail_after_first)
    mw = _middleware(model, RunFolds("a", None, 1))
    thread = await _before_model(mw, _run(5))
    grown = [*thread, *(m for n in range(5, 10) for m in _step(n))]
    assert await _before_model(mw, grown) == grown
    assert "SUMMARY 1" in str(grown[1].content)


@pytest.mark.parametrize(("prepare_at", "mode"), [(PREPARE_AT, "prepared"), (None, "inline")])
async def test_each_fold_is_metered_and_its_wait_reported(
    prepare_at: int | None, mode: str, llm_ledger: LedgerRecorder
) -> None:
    model = _RecordedSummarizer()
    mw = _middleware(model, RunFolds("executor_agent", prepare_at))
    with patch.object(summarization_module, "observe_history_fold_wait") as observed:
        await _before_model(mw, _run(3))
        await _written_ahead(mw)
        assert len(model.prompts) == (0 if prepare_at is None else 1)
        assert observed.call_count == 0
        await _before_model(mw, _run(5))

    assert observed.call_args.kwargs == {"agent": "executor_agent", "mode": mode}
    row = await llm_ledger.row()
    assert (row.user_id, row.lane_thread) == ("u", THREAD)
    assert (row.agent_name, row.step) == (HISTORY_FOLD_LABEL, LlmStep.FOLD)
    assert (row.input_tokens, row.output_tokens) == (100, 10)
    assert row.charge_to_budget is False
    assert row.duration_ms is not None


def test_workers_prepare_a_keep_ahead_of_the_trigger_and_comms_never_does() -> None:
    model = Summarizer()
    stacks = {
        "executor_agent": create_executor_middleware(chat_llm=model),
        "provider_subagent": create_subagent_middleware(chat_llm=model),
        "comms_agent": create_comms_middleware(frozenset(), model),
    }
    folds = {
        name: next(m for m in stack if isinstance(m, WorkspaceArchivingSummarizationMiddleware))
        for name, stack in stacks.items()
    }
    assert {
        name: (fold.run.agent_name, fold.run.prepare_at, fold.run.append_up_to)
        for name, fold in folds.items()
    } == {
        "executor_agent": (
            "executor_agent",
            WORKER_FOLD_PREPARE_TOKENS,
            WORKER_SUMMARY_APPEND_MAX_TOKENS,
        ),
        "provider_subagent": (
            "provider_subagent",
            WORKER_FOLD_PREPARE_TOKENS,
            WORKER_SUMMARY_APPEND_MAX_TOKENS,
        ),
        "comms_agent": ("comms_agent", None, WORKER_SUMMARY_APPEND_MAX_TOKENS),
    }
    assert WORKER_FOLD_PREPARE_TOKENS == 45_000
    assert WORKER_FOLD_PREPARE_TOKENS < WORKER_FOLD_TRIGGER_TOKENS
