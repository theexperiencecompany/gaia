"""One message is one request in the ledger, from the turn it starts to the reply that delivers its work.

The real turn builder, conversation log rules, run config and recorder; only stores are stood in for.
"""

import asyncio
from collections.abc import Callable, Coroutine, Iterator
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.runnables.config import set_config_context
import pytest

from app.agents.core.background.todo_run import TodoRunRequest, _log_the_wake
from app.agents.core.messages import TurnContext
from app.agents.llm.client import call_config, metered_config
from app.agents.llm.lane import ModelLane
from app.constants.chat import ConversationSource
from app.constants.llm import LLMProviderName
from app.constants.llm_ledger import EMBEDDING_LABEL, LlmJob
from app.db.timeline_context import caused_by, current_cause
from app.helpers import agent_helpers
from app.helpers.agent_helpers import (
    AgentIdentity,
    AgentLane,
    AgentThread,
    AgentTurn,
    build_agent_config,
)
from app.models.agent_config import AgentConfigurable
from app.models.agent_models import agent_configurable
from app.models.conversation_log_models import (
    Batch,
    Entry,
    LoggedEntry,
    TodoWoke,
    UserMessage,
    WorkflowFired,
    WorkOutcome,
)
from app.models.payment_models import PlanType
from app.services import llm_metering
from app.services.conversation import comms_turn, request_booking, settled_asks, work_log
from app.services.conversation.comms_turn import build_comms_turn
from app.services.conversation.request_booking import Booking, booking_of_work
from app.services.conversation.work_log import (
    Continuing,
    WorkReport,
    record_work_carried,
    record_work_finished,
    record_work_started,
)
from app.services.delivery.chat_channel import InApp
from app.services.hil.their_words import TheirWords
from app.services.llm_attribution import CallSubject, calling_with
from app.services.llm_metering import TokenUsage, recorded_call
from tests.factories import make_authenticated_user
from tests.model_wire import LedgerRecorder
from tests.unit.services.conversation.log_helpers import fired, todo_run
from tests.unit.services.conversation.runtime_doubles import CONVERSATION, USER, Runtime

LANE = ModelLane(
    provider=LLMProviderName.OPENAI, model="gpt-5.6-luna", reasoning=None, provider_pin=None
)
USAGE = TokenUsage(input_tokens=1_000, output_tokens=10, cached_tokens=0, reasoning_tokens=0)


@pytest.fixture
def budget() -> Iterator[AsyncMock]:
    with patch.object(llm_metering, "record_model_call_usage", AsyncMock()) as record:
        yield record


@pytest.fixture
def conversations() -> Iterator[MagicMock]:
    with patch.object(comms_turn, "conversation_repository") as stored:
        stored.get_todo_id = AsyncMock(return_value=None)
        stored.connected_app_grant_id = AsyncMock(return_value=None)
        stored.is_workflow_execution = AsyncMock(return_value=False)
        stored.get_source = AsyncMock(return_value=ConversationSource.WEB)
        yield stored


@pytest.fixture
def todo_job() -> Iterator[AsyncMock]:
    """Answer which job a stored todo or workflow is."""
    named = AsyncMock()
    with (
        patch.object(request_booking, "job_of_run", named),
        patch.object(agent_helpers, "job_of_run", named),
    ):
        yield named


@pytest.fixture
def chat(
    conversations: MagicMock, fake_redis: object, conversation_runtime: Runtime
) -> Iterator[Runtime]:
    """Return an empty chat on the in-memory log, whose turns the production builder builds."""
    context = TurnContext(chain=[], presence=None, clock=HumanMessage(content="clock"))
    user = make_authenticated_user(user_id=USER, name="Priya", timezone="UTC")
    lane = AsyncMock(return_value=(LANE, PlanType.PRO))
    with (
        patch.object(comms_turn, "require_owner", AsyncMock(return_value=user)),
        patch.object(comms_turn, "presence_before", AsyncMock(return_value=None)),
        patch.object(comms_turn, "schedule_last_active_touch"),
        patch.object(comms_turn, "build_turn_context", AsyncMock(return_value=context)),
        patch.object(comms_turn, "resolve_proactive_target", AsyncMock(return_value=InApp())),
        patch.object(agent_helpers, "resolve_lane", lane),
        patch.object(work_log, "reconcile_artifacts", AsyncMock(return_value=())),
        patch.object(
            settled_asks.conversation_log_repository,
            "read_task_entries",
            AsyncMock(return_value=[]),
        ),
    ):
        yield conversation_runtime


async def _log(chat: Runtime, entry: Entry) -> LoggedEntry:
    return (await chat.log.append(CONVERSATION, USER, entry)).logged


async def _say(chat: Runtime, entry_id: str) -> LoggedEntry:
    return await _log(chat, UserMessage(id=entry_id, text="hi", surface=ConversationSource.WEB))


async def _turn_on(chat: Runtime, *waking: LoggedEntry) -> AgentConfigurable:
    """Build the attempt that answers waking, under the chat's claim, and return its run config."""
    # Each attempt holds the step from its own claim on; the last one's has lapsed by then.
    await chat.lapse()
    claim = await chat.log.claim(CONVERSATION, USER)
    assert claim is not None
    batch = Batch(start=waking[0].seq, end=waking[-1].seq, waking=waking, first_at=waking[0].at)
    turn = await build_comms_turn(claim, batch)
    return agent_configurable(cast(RunnableConfig, turn.config))


def _message(entry_id: str) -> str:
    return f"{CONVERSATION}:{entry_id}"


def _booked(run: AgentConfigurable) -> tuple[str | None, LlmJob | None]:
    return run.get("booked_request_id"), run.get("job")


async def _start(run: AgentConfigurable, task_id: str, joins: str | None = None) -> None:
    """Hand the turn's work off, as call_executor logs it."""
    step = run["conversation_step"]
    assert await record_work_started(step, CONVERSATION, USER, task_id, joins=joins)


async def _finish(chat: Runtime, task_id: str) -> LoggedEntry:
    await record_work_finished(CONVERSATION, USER, task_id, WorkOutcome.DONE, WorkReport("done"))
    return (await chat.entries())[-1]


async def _executor_of(comms: AgentConfigurable) -> AgentConfigurable:
    """Return the config of the executor a comms turn hands work to."""
    config = await build_agent_config(
        identity=AgentIdentity(
            conversation_id=CONVERSATION,
            user={"user_id": USER, "email": None, "name": "Priya", "timezone": "UTC"},
            agent_name="executor_agent",
        ),
        lane=AgentLane(),
        thread=AgentThread(thread_id=f"executor_{CONVERSATION}", base_configurable=comms),
        turn=AgentTurn(),
    )
    return agent_configurable(cast(RunnableConfig, config))


async def _call(
    run: AgentConfigurable, make: Callable[[], Coroutine[object, object, None]]
) -> None:
    config: RunnableConfig = {"configurable": dict(run), "metadata": {"llm_label": "comms_agent"}}
    with set_config_context(config) as context:
        await asyncio.create_task(make(), context=context)


async def _step() -> None:
    async with recorded_call("gpt-6-luna", CallSubject("agent", agent_step=True)) as answer:
        answer.usage = USAGE


async def _follow_ups() -> None:
    with calling_with(call_config("follow_up_actions")):
        async with recorded_call("gpt-6-luna") as answer:
            answer.usage = USAGE


async def _learning() -> None:
    """Memory names only its user in the config it calls with."""
    with calling_with(call_config("memory:extract", metered_config(USER))):
        async with recorded_call("gpt-6-luna") as answer:
            answer.usage = USAGE


async def _embedding() -> None:
    async with recorded_call("text-embedding-3-small", CallSubject(EMBEDDING_LABEL)) as answer:
        answer.usage = USAGE


@pytest.mark.regression
async def test_one_message_is_one_request_through_the_reply_that_delivers_its_work(
    chat: Runtime, llm_ledger: LedgerRecorder
) -> None:
    """Regression: 52 messages were 103 requests, so a chat message read as half its cost."""
    asked = await _turn_on(chat, await _say(chat, "u1"))
    await _call(asked, _step)
    await _start(asked, "t1")
    await _call(await _executor_of(asked), _step)
    delivering = await _turn_on(chat, await _finish(chat, "t1"))
    for make in (_step, _follow_ups, _learning, _embedding):
        await _call(delivering, make)

    rows = await llm_ledger.rows()
    assert len(rows) == 6
    assert {row.root_request_id for row in rows} == {_message("u1")}
    assert {row.job for row in rows if row.agent_name == "agent"} == {LlmJob.CHAT}


@pytest.mark.usefixtures("llm_ledger")
async def test_the_reply_that_delivers_work_has_a_token_ceiling_of_its_own(
    chat: Runtime, budget: AsyncMock
) -> None:
    """Counted on the message's, work stopped for its size could never be delivered."""
    asked = await _turn_on(chat, await _say(chat, "u1"))
    await _start(asked, "t1")
    await _call(await _executor_of(asked), _step)
    delivering = await _turn_on(chat, await _finish(chat, "t1"))
    await _call(delivering, _step)

    counted_by = [call.args[2] for call in budget.await_args_list]
    assert counted_by == [asked["root_request_id"], delivering["root_request_id"]]
    assert counted_by[0] != counted_by[1]


async def test_a_retried_turn_is_the_same_request(chat: Runtime) -> None:
    said = await _say(chat, "u1")

    first, second = await _turn_on(chat, said), await _turn_on(chat, said)

    assert first["root_request_id"] != second["root_request_id"]
    assert _booked(first) == _booked(second) == (_message("u1"), LlmJob.CHAT)


async def test_a_reply_that_also_answers_a_new_message_is_that_messages(chat: Runtime) -> None:
    await _start(await _turn_on(chat, await _say(chat, "u1")), "t1")
    finished = await _finish(chat, "t1")

    newer_last = await _turn_on(chat, finished, await _say(chat, "u2"))

    assert _booked(newer_last) == (_message("u2"), LlmJob.CHAT)


async def test_a_message_that_came_before_the_work_finished_is_still_the_request(
    chat: Runtime,
) -> None:
    await _start(await _turn_on(chat, await _say(chat, "u1")), "t1")
    said = await _say(chat, "u2")

    both = await _turn_on(chat, said, await _finish(chat, "t1"))

    assert _booked(both) == (_message("u2"), LlmJob.CHAT)


async def test_a_reply_delivering_the_work_of_two_messages_is_the_newest_ones(
    chat: Runtime,
) -> None:
    await _start(await _turn_on(chat, await _say(chat, "u1")), "t1")
    await _start(await _turn_on(chat, await _say(chat, "u2")), "t2")

    delivering = await _turn_on(chat, await _finish(chat, "t1"), await _finish(chat, "t2"))

    assert _booked(delivering) == (_message("u2"), LlmJob.CHAT)


async def test_work_handed_to_a_running_task_is_delivered_as_the_newer_messages(
    chat: Runtime,
) -> None:
    await _start(await _turn_on(chat, await _say(chat, "u1")), "t1")
    await _start(await _turn_on(chat, await _say(chat, "u2")), "t2", joins="t1")

    delivering = await _turn_on(chat, await _finish(chat, "t1"))

    assert _booked(delivering) == (_message("u2"), LlmJob.CHAT)


async def test_work_carried_on_after_an_approval_is_still_the_messages(chat: Runtime) -> None:
    """Twice over: the run an approval starts can ask for another."""
    await _start(await _turn_on(chat, await _say(chat, "u1")), "t1")
    await _finish(chat, "t1")
    await record_work_carried(CONVERSATION, USER, "t2", Continuing("t1"))
    await _finish(chat, "t2")
    await record_work_carried(CONVERSATION, USER, "t3", Continuing("t2"))

    delivering = await _turn_on(chat, await _finish(chat, "t3"))

    assert _booked(delivering) == (_message("u1"), LlmJob.CHAT)


async def test_work_nothing_logged_asked_for_is_a_request_of_its_own(chat: Runtime) -> None:
    await record_work_carried(CONVERSATION, USER, "t1")

    delivering = await _turn_on(chat, await _finish(chat, "t1"))

    assert _booked(delivering) == (f"{CONVERSATION}:work:t1", LlmJob.CHAT)


async def test_a_todos_run_and_the_turn_reporting_it_are_one_request(
    chat: Runtime, conversations: MagicMock, todo_job: AsyncMock
) -> None:
    """An email thread's run is delivered by a later turn of the todo's own chat."""
    conversations.get_todo_id.return_value = "todo_1"
    todo_job.return_value = LlmJob.EMAIL_THREAD
    request = TodoRunRequest(
        user=make_authenticated_user(user_id=USER, name="Priya", timezone="UTC"),
        todo_run=todo_run(),
        task="Reply to Sam",
        conversation_id=CONVERSATION,
        fresh_thread=True,
        their_words=TheirWords(),
    )

    with caused_by("event.received:1"):
        await _log_the_wake(request, "t1")
        assert current_cause() == "log:todo:run_1"
    with patch.object(comms_turn, "write_up_note", AsyncMock(return_value="write it up")):
        delivering = await _turn_on(chat, await _finish(chat, "t1"))

    assert _booked(delivering) == (f"{CONVERSATION}:todo:run_1", LlmJob.EMAIL_THREAD)
    todo_job.assert_awaited_with(USER, workflow_id=None, todo_id="todo_1")


async def test_a_run_continued_for_a_todo_is_booked_as_the_todos_job(
    chat: Runtime, todo_job: AsyncMock
) -> None:
    """An approved email thread's run is built from its user alone, so nothing else names its job."""
    todo_job.return_value = LlmJob.EMAIL_THREAD
    woke = await _log(chat, TodoWoke(id="todo:run_1", run=todo_run()))
    await record_work_carried(CONVERSATION, USER, "t1", woke)

    booked = await booking_of_work(CONVERSATION, USER, "t1")

    assert booked == Booking(f"{CONVERSATION}:todo:run_1", LlmJob.EMAIL_THREAD)
    todo_job.assert_awaited_once_with(USER, workflow_id=None, todo_id="todo_1")


async def test_a_message_in_a_todos_chat_is_a_chat_whatever_the_todo_is(
    chat: Runtime, conversations: MagicMock, todo_job: AsyncMock
) -> None:
    conversations.get_todo_id.return_value = "todo_1"
    todo_job.return_value = LlmJob.EMAIL_THREAD

    asked = await _turn_on(chat, await _say(chat, "u1"))
    await _start(asked, "t1")
    delivering = await _turn_on(chat, await _finish(chat, "t1"))

    assert _booked(asked) == _booked(delivering) == (_message("u1"), LlmJob.CHAT)


async def test_a_workflows_delivery_is_the_workflows_and_not_a_chat(
    chat: Runtime, todo_job: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The turn that delivers it names no workflow, so it read as a chat message of its own."""
    monkeypatch.setattr(comms_turn, "words_for_workflow", AsyncMock(return_value=TheirWords()))
    todo_job.return_value = LlmJob.MEETING_PREP
    fire = await _log(chat, fired("workflow:exec_a"))
    await _start(await _turn_on(chat, fire), "t1")

    delivering = await _turn_on(chat, await _finish(chat, "t1"))

    assert _booked(delivering) == (f"{CONVERSATION}:workflow:exec_a", LlmJob.MEETING_PREP)
    assert _booked(await _executor_of(delivering)) == _booked(delivering)
    assert isinstance(fire.entry, WorkflowFired)
    todo_job.assert_awaited_with(USER, workflow_id=fire.entry.run.workflow.id, todo_id=None)
