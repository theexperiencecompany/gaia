"""Replaying a playbook: what actually runs, what is refused, and what it costs.

The runner's whole value is that it is cheaper than the agent and still safe, so
the tests defend both halves. Safety is not asserted against a stubbed gate: the
steps go through the REAL graph, the real middleware chain and the real HIL gate,
which is the only way to tell that a replay still gates every call now that the
runner no longer calls the gate itself.

A replay makes one model call when the playbook has no asks (the end-of-run
result and verdict), plus one ask fill for each step that carries $ask slots,
made immediately before that step so the slots are written from what has actually
run. The scripted model's turns are not model calls and never reach a provider.
"""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
import json
from types import SimpleNamespace
from typing import Annotated, Any, ClassVar, Literal, cast
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool
from langgraph.config import get_stream_writer
from langgraph.types import Command
from pydantic import ValidationError
import pytest

from app.agents.core.background.run_stop import request_stop
from app.agents.middleware.factory import (
    AccountingOptions,
    ContextOptions,
    create_middleware_stack as real_create_middleware_stack,
)
from app.agents.prompts.playbook_prompts import PLAYBOOK_ASK_ELEMENT, TASK_RESULT_LAYOUT
from app.agents.tools.core.registry import UNKNOWN_TOOL_CATEGORY, ToolRegistry
from app.agents.tools.execute.effect_claims import StoredEffect, doc_create_key
from app.agents.tools.execute.resolver import ResolvedTool
from app.agents.workspace.offload import mark_offload
from app.constants.agents import PLAYBOOK_SUSPECT_BASELINE_WINDOW
from app.constants.hil import HIL_STATUS_KWARG
from app.constants.log_tags import LogTag
from app.constants.tasks import RunCause
from app.models.agent_models import AgentConfigurable, get_user_id
from app.models.playbook_models import (
    DEFAULT_ASK_MAX_TOKENS,
    AskKind,
    AskSlot,
    ForEachStep,
    LocatedAsk,
    PickStep,
    PlaybookAskAnswer,
    PlaybookAskFill,
    PlaybookDocument,
    PlaybookStep,
    ToolStep,
)
from app.models.task_models import TaskRunDocument
from app.models.workflow_execution_models import (
    RECORD_CUT_MARKER,
    RESULT_DIGEST_MAX_CHARS,
    RecordedCall,
    RunEndReason,
    RunMode,
    build_result_digest,
)
from app.override.langgraph_bigtool.create_agent import create_agent as real_create_agent
from app.services.conversation.runtime import install_runtime_ports
from app.services.conversation.work_log import record_work_carried
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from app.services.workflow.playbook.evaluator import (
    NO_ITEM,
    AskAnswers,
    PlaybookUser,
    RunContext,
    StepResult,
)
from app.services.workflow.playbook.runner import (
    PlaybookNarration,
    PlaybookRunResult,
    ReplayFire,
    ReplaySubject,
    _call_step,
    _empty_where_previous_had_items,
    _fill_asks,
    _for_each_items,
    _items_not_in_results,
    _narrate,
    _new_run,
    _pre_step_answer,
    _primary_account_segment,
    _render_asks,
    _render_element,
    _Run,
    _run_tool_step,
    _StepCall,
    _StepFailure,
    _suspect_verdict,
    replay_calls,
    run_playbook,
)
from app.services.workflow.playbook.scripted_model import (
    REPLAY_FINISHED_CONTENT,
    ScriptedCall,
    ScriptedModel,
    scripted_call_id,
)
from app.services.workflow.playbook.tool_space import ToolSpace
from app.utils.timezone import Timezone
from tests.factories import make_user_id
from tests.helpers import last_await, present

#: A replay records every call it makes into its run record, which lives in Redis;
#: a per-test fake keeps that hermetic and off the import-time client, whose loop
#: belongs to whichever test ran first when real services are up.
pytestmark = pytest.mark.usefixtures("fake_redis")

MODULE = "app.services.workflow.playbook.runner"
TOOL_GRAPH = "app.services.workflow.playbook.tool_graph"
GATE = "app.services.hil.gate"

#: A real ObjectId: the gated tool call captures analytics, and UserId refuses anything else.
USER_ID = make_user_id()
USER = PlaybookUser(email="ada@example.com", name="Ada", timezone="Europe/Berlin")
from tests.unit.services.conversation.log_helpers import user
from tests.unit.services.conversation.runtime_doubles import Runtime


class _Recorder:
    """Collects the calls the tools actually received, in order."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []


def _tools(
    recorder: _Recorder, *, failing: str | None = None, events_result: str = '{"count": 12}'
) -> dict[str, BaseTool]:
    @tool
    async def list_events(calendar_id: Annotated[str, "Calendar"], config: RunnableConfig) -> str:
        """List calendar events."""
        # Both calls matter: a replay lacking user metadata or a stream writer
        # must fail loudly here, not return an error string that reads like
        # a normal result.
        get_stream_writer()({"progress": "listing"})
        recorder.calls.append(
            (
                "list_events",
                {
                    "calendar_id": calendar_id,
                    "user": get_user_id(config),
                    # A replayed step runs as the executor's own call, never
                    # tagged as some subagent's.
                    "subagent": (config.get("configurable") or {}).get("subagent_id"),
                },
            )
        )
        if failing == "list_events":
            raise ValueError("calendar unavailable")
        return events_result

    @tool
    async def send_email(to: Annotated[str, "Recipient"], body: Annotated[str, "Body"] = "") -> str:
        """Send an email."""
        recorder.calls.append(("send_email", {"to": to, "body": body}))
        if failing == "send_email":
            raise ValueError("rejected argument 'body'")
        return "sent"

    @tool
    async def file_notes(items: Annotated[list[str], "Notes"]) -> str:
        """File a list of notes."""
        recorder.calls.append(("file_notes", {"items": items}))
        return "filed"

    @tool
    async def execute(
        tool_name: Annotated[str, "Tool"],
        data: Annotated[dict[str, Any], "Arguments"],
        task_description: Annotated[str, "Why"] = "",
        account: Annotated[str, "Account"] = "",
    ) -> str:
        """Run any tool of an app."""
        recorder.calls.append((tool_name, {**data, "account": account}))
        return events_result

    return {
        "list_events": list_events,
        "send_email": send_email,
        "file_notes": file_notes,
        "execute": execute,
    }


class _FakeRegistry:
    """The tool registry seam: the runner reads tools from it, never builds them."""

    def __init__(self, tools: dict[str, BaseTool]):
        self._tools = tools

    def get_tool_dict(self) -> dict[str, BaseTool]:
        return self._tools

    def get_category_of_tool(self, tool_name: str) -> str:
        return {"list_events": "calendar", "send_email": "mail"}.get(
            tool_name, UNKNOWN_TOOL_CATEGORY
        )


def _playbook(steps: Sequence[PlaybookStep]) -> PlaybookDocument:
    return PlaybookDocument(
        description="Mail the day's agenda",
        steps=list(steps),
        task_id="wf_1",
        user_id=USER_ID,
        task_hash="hash_1",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def _narration(result: str = "Twelve events, mail sent.") -> PlaybookNarration:
    return PlaybookNarration(result=result)


def _slot(prompt: str, max_tokens: int | None = None) -> dict[str, Any]:
    """Build an ask slot as it is authored: the instruction standing in for the argument.

    Written as a plain dict rather than through AskSlot because that is what
    a stored playbook holds and what the runner has to recognise.
    """
    slot: dict[str, Any] = {"$ask": prompt}
    if max_tokens is not None:
        slot["max_tokens"] = max_tokens
    return slot


def _ask_fill(asks: dict[str, str] | None = None) -> PlaybookAskFill:
    """Return what one ask call answers, keyed by each slot's <step>.<arg> key."""
    return PlaybookAskFill(
        asks=[PlaybookAskAnswer(name=name, text=text) for name, text in (asks or {}).items()]
    )


def _ask_prompt(llm: AsyncMock, index: int = 0) -> str:
    """Return the prompt an ask call was given; ask calls come before the end-of-run one."""
    return str(llm.await_args_list[index].args[1])


def _result_prompt(llm: AsyncMock) -> str:
    """Return the prompt the end-of-run call was given: always the LAST model call."""
    return str(last_await(llm).args[1])


@contextmanager
def _gate_policy(policy: str) -> Generator[AsyncMock]:
    """Run the REAL HIL gate with only its two lookups replaced.

    resolve_policy reads the user's HIL preferences and the tool's destructive
    classification, resolve_tool the name a tool runs under. Everything after them
    — the pausability check, the refusal message, the fail-closed behaviour of a
    background run — is the production gate.
    """
    resolve = AsyncMock(return_value=policy)
    with (
        patch(f"{GATE}.resolve_policy", resolve),
        # Every tool here goes by one name, so the lookup of another finds none.
        patch("app.services.hil.stamps.resolve_tool", AsyncMock(return_value=None)),
    ):
        yield resolve


#: The workflow's own prompt: the authority on how the result reads.
INSTRUCTIONS = "Summarise today like a newsletter, with proper markdown and real links."


@dataclass(frozen=True)
class _Seams:
    """The mocked seams a test may hold on to; see _run."""

    find_previous: AsyncMock | None = None
    llm: AsyncMock | None = None
    #: The workflow prompt the replay is fired with.
    instructions: str = INSTRUCTIONS


async def _run(
    playbook: PlaybookDocument,
    registry: _FakeRegistry,
    narration: PlaybookNarration | None = None,
    ask_fill: PlaybookAskFill | None = None,
    policy: str = "allow",
    seams: _Seams | None = None,
) -> tuple[PlaybookRunResult, AsyncMock]:
    """Run the playbook with mocked seams; hand back the result and the LLM mock.

    ask_fill is answered before narration, for a playbook whose slots sit on
    one step; slots across several steps script a per-step ask through
    seams.llm instead. seams lets a test hold on to the mock it asserts on.
    """
    seams = seams or _Seams()
    find_previous, llm = seams.find_previous, seams.llm
    if llm is None:
        llm = (
            AsyncMock(side_effect=[ask_fill, narration or _narration()])
            if ask_fill is not None
            else AsyncMock(return_value=narration or _narration())
        )
    with (
        patch(f"{MODULE}.get_tool_registry", AsyncMock(return_value=registry)),
        patch(
            f"{MODULE}.task_run_repository.recent_with_trace",
            find_previous or AsyncMock(return_value=[]),
        ),
        # The test cares how many model calls happen and what they return, not
        # which lane served them.
        patch(f"{MODULE}.ainvoke_structured", llm),
        _gate_policy(policy),
    ):
        result = await run_playbook(
            playbook,
            user=USER,
            conversation_id="conv_1",
            stream_id="playbook_test",
            fire=ReplayFire(trigger={"to": "team@example.com"}, instructions=seams.instructions),
        )
    return result, llm


AGENDA_STEPS = [
    ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
    ToolStep(id="mail", tool="send_email", args={"to": "$trigger.to"}),
]


# --- the scripted model ----------------------------------------------------


def test_the_scripted_model_emits_its_calls_in_order_then_ends_the_loop() -> None:
    model = ScriptedModel(
        script=[
            ScriptedCall(name="list_events", args={"calendar_id": "primary"}),
            ScriptedCall(name="send_email", args={"to": "team@example.com"}),
        ]
    )
    conversation: list[Any] = [HumanMessage(content="go")]
    emitted: list[Any] = []

    for _ in range(3):
        message = model.turn_for(conversation)
        emitted.append(message)
        conversation.append(message)
        for call in message.tool_calls:
            conversation.append(
                ToolMessage(content="ok", tool_call_id=call["id"], name=call["name"])
            )

    assert [call["name"] for message in emitted for call in message.tool_calls] == [
        "list_events",
        "send_email",
    ]
    assert emitted[0].tool_calls[0]["args"] == {"calendar_id": "primary"}
    # The turn after the last scripted call carries no tool calls, which is the
    # only thing that lets the agent loop terminate.
    assert emitted[2].tool_calls == []
    assert emitted[2].content == REPLAY_FINISHED_CONTENT


def test_the_scripted_model_reads_its_position_off_the_messages() -> None:
    """A retried or replayed superstep re-emits the same call, never the next one."""
    model = ScriptedModel(
        script=[
            ScriptedCall(name="list_events", args={"calendar_id": "primary"}),
            ScriptedCall(name="send_email", args={"to": "team@example.com"}),
        ]
    )
    conversation = [HumanMessage(content="go")]

    first = model.turn_for(conversation)
    again = model.turn_for(conversation)

    assert first.tool_calls == again.tool_calls
    assert first.tool_calls[0]["id"] == scripted_call_id(0)


# --- a replay through the real graph ---------------------------------------


async def test_steps_run_in_order_through_the_registry() -> None:
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))

    result, _ = await _run(_playbook(AGENDA_STEPS), registry)

    assert result.ok is True, result.failure
    assert [name for name, _ in recorder.calls] == ["list_events", "send_email"]
    assert [call.tool_name for call in result.trace] == ["list_events", "send_email"]


async def test_a_replay_its_stream_was_told_to_stop_runs_no_step() -> None:
    recorder = _Recorder()
    await request_stop("playbook_test")

    result, _ = await _run(_playbook(AGENDA_STEPS), _FakeRegistry(_tools(recorder)))

    assert recorder.calls == []
    assert (result.ok, result.stopped) == (False, True)
    assert result.failure == (
        "Playbook stopped at step 1 (list_events): the replay was stopped. "
        "Completed: nothing. Nothing after that step ran."
    )


async def test_a_stop_for_another_stream_does_not_stop_this_replay() -> None:
    recorder = _Recorder()
    await request_stop("playbook_other")

    result, _ = await _run(_playbook(AGENDA_STEPS), _FakeRegistry(_tools(recorder)))

    assert result.ok is True, result.failure
    assert [name for name, _ in recorder.calls] == ["list_events", "send_email"]


async def test_resolved_arguments_reach_the_tool() -> None:
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))

    await _run(_playbook(AGENDA_STEPS), registry)

    assert recorder.calls[1][1]["to"] == "team@example.com"


async def test_a_replayed_tool_resolves_the_run_user() -> None:
    """Regression: a hand-built config without the run user returned 0 items instead of 38."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))

    result, _ = await _run(_playbook(AGENDA_STEPS), registry)

    assert result.ok is True, result.failure
    assert recorder.calls[0][1]["user"] == USER_ID


async def test_a_ledger_gated_call_stops_the_replay_pending_without_invoking_the_tool() -> None:
    """The real ledger gate, in the real graph: the call is queued for the user and the replay stops."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    ledger = MagicMock()
    ledger.find_live = AsyncMock(return_value=None)
    ledger.find_latest_ended = AsyncMock(return_value=None)
    ledger.find_amended = AsyncMock(return_value=None)
    ledger.register = AsyncMock(side_effect=lambda _proposal, approval_id: approval_id)
    runtime = Runtime()
    install_runtime_ports(runtime.ports)
    await runtime.log.append("conv_1", USER_ID, user("m1"))
    # A replay runs as logged work in its conversation; the gate files its approval under it.
    assert await record_work_carried(
        "conv_1", USER_ID, "playbook_test", detached=True, exclusive=True
    )
    with (
        patch(f"{GATE}.approval_ledger_repository", ledger),
        patch(f"{GATE}.new_approval_id", return_value="ap_ledger01"),
        patch(f"{GATE}.integration_name_of", AsyncMock(return_value=None)),
        patch(f"{GATE}.announce_approval", autospec=True) as publish,
    ):
        result, _ = await _run(_playbook(AGENDA_STEPS), registry, policy="ask")

    assert recorder.calls == []
    assert result.ok is False
    assert "refused by the approval gate: PENDING ap_ledger01" in (result.failure or "")
    assert last_await(ledger.register).args[0].tool_name == "list_events"
    # A background replay has no live watcher to hold the card for.
    assert publish.call_args.kwargs["background"] is True
    assert result.trace == []


async def test_one_ask_call_covers_two_asks_and_one_result_call_follows() -> None:
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    playbook = _playbook(
        [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ToolStep(
                id="mail",
                tool="send_email",
                args={
                    "to": _slot("Who should get this?"),
                    "body": _slot("Write the digest."),
                },
            ),
        ]
    )
    ask_fill = _ask_fill({"mail.to": "team@example.com", "mail.body": "Twelve events today."})

    result, llm = await _run(playbook, registry, ask_fill=ask_fill)

    assert llm.await_count == 2
    assert result.ok is True, result.failure
    assert recorder.calls[1][1] == {"to": "team@example.com", "body": "Twelve events today."}
    assert result.text == "Twelve events, mail sent."
    assert result.llm_calls == 2
    # Both fields reach the end call as separate lines: run together they read
    # as one field whose text is the other's, which is what it writes from.
    assert _prompt_block(_result_prompt(llm), "asks") == (
        "- mail.to: team@example.com\n- mail.body: Twelve events today."
    )


async def test_a_playbook_with_no_slots_makes_exactly_one_model_call() -> None:
    """A playbook with no slots must not pay for a second (ask fill) model call it never needed."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))

    result, llm = await _run(_playbook(AGENDA_STEPS), registry)

    assert llm.await_count == 1
    assert result.llm_calls == 1


async def test_a_run_that_stops_before_any_ask_makes_no_model_call() -> None:
    """Two scripted turns per step and still zero real calls when the run stops early."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder, failing="list_events"))

    result, llm = await _run(_playbook(AGENDA_STEPS), registry)

    assert result.ok is False
    assert llm.await_count == 0
    assert result.llm_calls == 0


async def test_a_failing_step_stops_the_run_and_names_the_step_and_tool() -> None:
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder, failing="send_email"))

    result, _ = await _run(_playbook(AGENDA_STEPS), registry)

    assert result.ok is False
    failure = result.failure or ""
    assert "step 2" in failure
    assert "send_email" in failure
    assert "rejected argument 'body'" in failure
    assert result.text == ""


async def test_a_failing_step_leaves_the_earlier_calls_on_the_trace() -> None:
    """A run that dies after a side effect still records what already happened."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder, failing="send_email"))

    result, _ = await _run(_playbook(AGENDA_STEPS), registry)

    assert [call.tool_name for call in result.trace] == ["list_events", "send_email"]
    assert result.trace[0].result_digest == '{"count": 12}'
    assert result.completed == ['events (list_events {"calendar_id":"primary"}) -> {"count": 12}']


async def test_the_failure_names_what_already_completed() -> None:
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder, failing="send_email"))

    result, _ = await _run(_playbook(AGENDA_STEPS), registry)

    assert "events (list_events " in (result.failure or "")


async def test_a_step_whose_placeholder_is_stale_stops_the_run() -> None:
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    playbook = _playbook(
        [ToolStep(id="mail", tool="send_email", args={"to": "$steps.gone.address"})]
    )

    result, _ = await _run(playbook, registry)

    assert result.ok is False
    assert "$steps.gone.address" in (result.failure or "")
    assert recorder.calls == []


async def test_a_tool_outside_the_registry_stops_the_run() -> None:
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    playbook = _playbook([ToolStep(id="x", tool="NOT_A_TOOL", args={})])

    result, _ = await _run(playbook, registry)

    assert result.ok is False
    assert "NOT_A_TOOL" in (result.failure or "")


async def test_a_step_result_is_addressable_by_the_next_step() -> None:
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    playbook = _playbook(
        [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ToolStep(
                id="mail",
                tool="send_email",
                args={"to": "$trigger.to", "body": "Found $steps.events.count events"},
            ),
        ]
    )

    await _run(playbook, registry)

    assert recorder.calls[1][1]["body"] == "Found 12 events"


async def test_a_step_that_raises_stops_the_run_with_the_completed_steps_on_record() -> None:
    """Regression: an exception from a step's graph escaped run_playbook before ok=False was set, losing the trace of steps that had already run."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))

    def exploding_agent(llm: Any, *args: Any, **kwargs: Any) -> Any:
        if llm.script[0].name == "send_email":
            raise RuntimeError("graph exploded")
        return real_create_agent(llm, *args, **kwargs)

    with patch(f"{TOOL_GRAPH}.create_agent", exploding_agent):
        result, _ = await _run(_playbook(AGENDA_STEPS), registry)

    assert result.ok is False
    assert [call.tool_name for call in result.trace] == ["list_events"]
    assert result.completed == ['events (list_events {"calendar_id":"primary"}) -> {"count": 12}']
    assert result.failure is not None
    assert result.failure.startswith("Playbook stopped at step 2 (send_email): ")
    assert "RuntimeError" in result.failure
    assert "graph exploded" in result.failure
    assert "events (list_events " in result.failure


async def test_a_step_that_raises_is_logged_with_its_error_type() -> None:
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    playbook = _playbook(AGENDA_STEPS)

    def exploding_agent(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("graph exploded")

    with patch(f"{TOOL_GRAPH}.create_agent", exploding_agent), patch(f"{MODULE}.log") as log:
        await _run(playbook, registry)

    assert log.exception.call_count == 1
    # The whole event, not a field of it: the message is what a reader searches
    # for, and each id is what joins this line to the workflow it broke. A line
    # missing one of them is a raise nobody can attribute afterwards.
    assert log.exception.call_args.args == (
        f"{LogTag.WORKFLOW} Playbook step raised instead of returning a result",
    )
    assert log.exception.call_args.kwargs == {
        "playbook_id": playbook.playbook_id,
        "task_id": "wf_1",
        "tool_name": "list_events",
        "error_type": "RuntimeError",
    }


async def test_a_narration_that_raises_after_every_step_is_still_a_completed_run() -> None:
    """Prod: 13 of 15 failed replays had every step complete and only the narration call raise; report it as finished, not stopped."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    playbook = _playbook(AGENDA_STEPS)

    with patch(f"{MODULE}.log") as log:
        result, _ = await _run(
            playbook,
            registry,
            seams=_Seams(llm=AsyncMock(side_effect=TimeoutError("model"))),
        )

    assert result.ok is True
    assert result.failure is None
    assert [call.tool_name for call in result.trace] == ["list_events", "send_email"]
    assert result.narration_failed == "the narration raised TimeoutError: model"
    # The delivered text has to stand in for the summary nobody wrote: why it is
    # missing, and every step that ran, so the user is not told a blank page.
    assert result.narration_failed in result.text
    for line in result.completed:
        assert f"- {line}" in result.text
    assert len(result.completed) == 2
    # No verdict was written, so there is none to report: the narration is what
    # judges a run, and it never spoke.
    assert result.suspect is None
    assert result.llm_calls == 0
    # The call still died, and the fleet still hears about it — the run being
    # deliverable is not the same as the model call being fine.
    assert log.exception.call_args.args == (f"{LogTag.WORKFLOW} Playbook model call raised",)
    assert log.exception.call_args.kwargs == {
        "playbook_id": playbook.playbook_id,
        "task_id": "wf_1",
        "call": "narration",
        "error_type": "TimeoutError",
    }


async def test_a_narration_failure_still_counts_the_ask_call_that_did_return() -> None:
    """llm_calls must count the ask fill that succeeded even when the narration call after it raises."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    playbook = _playbook(
        [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ToolStep(
                id="mail",
                tool="send_email",
                args={"to": "$trigger.to", "body": _slot("Write the body")},
            ),
        ]
    )

    result, _ = await _run(
        playbook,
        registry,
        seams=_Seams(
            llm=AsyncMock(
                side_effect=[_ask_fill({"mail.body": "Here it is."}), RuntimeError("boom")]
            )
        ),
    )

    assert result.ok is True
    assert result.narration_failed == "the narration raised RuntimeError: boom"
    assert result.llm_calls == 1


async def test_a_mid_run_ask_fill_that_raises_stops_before_the_step_that_needed_it() -> None:
    """A step needing $ask must not run with it unfilled if the ask fill raises, and no result call follows."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    playbook = _playbook(
        [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ToolStep(
                id="mail",
                tool="send_email",
                args={"to": "$trigger.to", "body": _slot("Write the body")},
            ),
        ]
    )

    result, _ = await _run(
        playbook, registry, seams=_Seams(llm=AsyncMock(side_effect=TimeoutError("model")))
    )

    assert result.ok is False
    assert [name for name, _ in recorder.calls] == ["list_events"]
    assert [call.tool_name for call in result.trace] == ["list_events"]
    assert result.failure is not None
    # The exception itself, not just its label: the agent picking this fire up
    # is told what died, and "raised NoneType: None" tells it nothing.
    assert result.failure.startswith(
        "Playbook stopped at step 2 (ask_fill): the ask_fill raised TimeoutError: model."
    )
    assert result.llm_calls == 0


def test_the_scripted_model_never_reaches_a_provider() -> None:
    """It answers from the messages alone — no client, no key, no token spend."""
    model = ScriptedModel(script=[ScriptedCall(name="list_events", args={})])

    assert isinstance(model.turn_for([]), AIMessage)
    assert model._llm_type == "playbook-scripted"


async def test_the_narration_sees_the_whole_result_not_a_snippet_of_it() -> None:
    """Regression: the narration prompt shared the 120-char failure-report bound, so a truncated list read as one item instead of many."""
    payload = json.dumps({"todos": [{"title": f"Todo {i}"} for i in range(30)]})
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder, events_result=payload))
    playbook = _playbook([ToolStep(id="all", tool="list_events", args={"calendar_id": "primary"})])

    result, llm = await _run(playbook, registry)

    assert result.ok is True
    prompt = str(last_await(llm).args[1])
    assert "Todo 29" in prompt, "the model must see the whole result, not the first 120 chars"


async def test_the_narration_sees_every_item_even_when_the_record_keeps_fewer() -> None:
    """Seen live: a 5-email fetch overran the 4000-char record bound, so the narration saw the record's 3 and reported "5 pulled, only 3 included"."""
    payload = json.dumps(
        {
            "fetched_count": 5,
            "messages": [{"id": f"msg_{i}", "body": "x" * 1200} for i in range(5)],
        }
    )
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder, events_result=payload))
    playbook = _playbook([ToolStep(id="mail", tool="list_events", args={"calendar_id": "primary"})])

    result, llm = await _run(playbook, registry)

    assert result.ok is True
    prompt = str(last_await(llm).args[1])
    assert "msg_4" in prompt, "the narration must see every item the tool returned"
    assert len(result.trace[0].result_digest) <= RESULT_DIGEST_MAX_CHARS


# --- the one model call ----------------------------------------------------


class TestNarrationCall:
    """How the run's model calls are built, billed, and prompted.

    Everything about them is load-bearing: the schema each must return, the user
    its COGS lands on, the label it appears under in observability, and the
    material it is given to write from. A replay that silently narrates from an
    empty prompt still returns a plausible paragraph, which is exactly why the
    prompt's contents are pinned rather than the shape of the answer.
    """

    async def test_the_ask_call_is_a_structured_call_for_the_asks_only(self) -> None:
        """The mid-run ask call returns only the ask schema; the bug this split fixed let it also carry a result or verdict mid-run."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(
            [
                ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
                ToolStep(
                    id="mail",
                    tool="send_email",
                    args={"to": "$trigger.to", "body": _slot("Write the digest.")},
                ),
            ]
        )

        result, llm = await _run(
            playbook,
            registry,
            ask_fill=_ask_fill({"mail.body": "Twelve today."}),
        )

        assert result.ok is True, result.failure
        assert [call.args[0] for call in llm.await_args_list] == [
            PlaybookAskFill,
            PlaybookNarration,
        ]
        assert [call.kwargs["label"] for call in llm.await_args_list] == [
            "playbook_ask_fill",
            "playbook_narration",
        ]
        assert llm.await_args_list[0].kwargs["config"] == {"configurable": {"user_id": USER_ID}}
        assert _prompt_block(_ask_prompt(llm), "playbook") == playbook.description

    async def test_it_is_one_structured_call_metered_to_the_workflows_user(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        result, llm = await _run(_playbook(AGENDA_STEPS), registry)

        assert result.ok is True, result.failure
        assert last_await(llm).args[0] is PlaybookNarration
        # Attribution, not budget: a replay's narration is COGS and has to land
        # on the workflow's owner.
        assert last_await(llm).kwargs["config"] == {"configurable": {"user_id": USER_ID}}
        assert last_await(llm).kwargs["label"] == "playbook_narration"

    async def test_the_prompt_carries_the_playbook_and_everything_that_ran(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(AGENDA_STEPS)

        result, llm = await _run(playbook, registry)

        prompt = str(last_await(llm).args[1])
        assert result.completed == [
            'events (list_events {"calendar_id":"primary"}) -> {"count": 12}',
            'mail (send_email {"to":"team@example.com"}) -> sent',
        ]
        assert "\n".join(result.completed) in prompt
        # Narrated at the end, so nothing is outstanding: the prompt has no
        # still-to-run section at all, rather than an empty one the model could
        # read as "some steps are missing".
        assert "<still_to_run>" not in prompt

    async def test_the_workflows_instructions_decide_how_the_result_reads(self) -> None:
        """Prod 2026-12-16: the HN replay wrote to a model-written brief that never saw the user's prompt, and pasted raw HTML."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(AGENDA_STEPS)

        result, llm = await _run(playbook, registry)

        assert result.ok is True, result.failure
        prompt = _result_prompt(llm)
        assert _prompt_block(prompt, "instructions") == INSTRUCTIONS
        # The recorded recipe's own wording never reaches the writer: it decides fetching only.
        assert playbook.description not in prompt

    async def test_instructions_silent_on_layout_leave_the_write_up_to_the_default_guide(
        self,
    ) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))

        result, llm = await _run(
            _playbook(AGENDA_STEPS),
            registry,
            seams=_Seams(instructions="Tell me what is on today."),
        )

        assert result.ok is True, result.failure
        prompt = _result_prompt(llm)
        assert _prompt_block(prompt, "layout") == TASK_RESULT_LAYOUT
        assert "no headings" not in prompt

    async def test_instructions_about_layout_reach_the_writer_ahead_of_the_default_guide(
        self,
    ) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        instructions = "Reply in one plain line, no headings, no bullets."

        result, llm = await _run(
            _playbook(AGENDA_STEPS), registry, seams=_Seams(instructions=instructions)
        )

        assert result.ok is True, result.failure
        prompt = _result_prompt(llm)
        assert _prompt_block(prompt, "instructions") == instructions
        assert prompt.index("<instructions>") < prompt.index("<layout>")
        assert "the instructions win" in _prompt_block(prompt, "layout")

    async def test_a_mid_run_ask_fill_is_told_what_has_not_happened_yet(self) -> None:
        """An ask fill can fire as early as the first step, so the prompt must list the steps still to come."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(
            [
                ToolStep(
                    id="mail",
                    tool="send_email",
                    args={"to": "$trigger.to", "body": _slot("Summarise the day.")},
                ),
                ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ]
        )

        result, llm = await _run(
            playbook, registry, ask_fill=_ask_fill({"mail.body": "A quiet day."})
        )

        assert result.ok is True, result.failure
        prompt = _ask_prompt(llm)
        assert "mail (send_email)\nevents (list_events)" in prompt
        # Nothing has run yet at that point, and an empty section would read as
        # "the run did nothing" rather than "the run has not started".
        assert _prompt_block(prompt, "ran") == "nothing yet"

    async def test_the_prompt_states_every_slot_and_its_budget(self) -> None:
        """Each slot's own budget must reach the prompt; shown the 1024-token default instead, a one-line slot's argument grows to a page."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(
            [
                ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
                ToolStep(
                    id="mail",
                    tool="send_email",
                    args={"to": "$trigger.to", "body": _slot("Write the digest.", 256)},
                ),
            ]
        )

        result, llm = await _run(
            playbook, registry, ask_fill=_ask_fill({"mail.body": "Twelve today."})
        )

        assert result.ok is True, result.failure
        prompt = _ask_prompt(llm)
        assert "- mail.body: Write the digest." in prompt
        assert "budget: about 256 tokens" in prompt

    async def test_a_slot_the_model_ignored_is_named_on_the_wide_event(self) -> None:
        """A silently unwritten slot fails far from the cause; the wide-event warning is the only place that names the ignored slot's key."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(
            [
                ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
                ToolStep(
                    id="mail",
                    tool="send_email",
                    args={"to": "$trigger.to", "body": _slot("Write the digest.")},
                ),
            ]
        )

        with patch(f"{MODULE}.log") as log:
            result, _ = await _run(playbook, registry, ask_fill=_ask_fill())

        assert result.ok is False
        assert "mail.body was never written" in (result.failure or "")
        assert log.warning.call_count == 1
        assert "wrote nothing for some slots" in log.warning.call_args.args[0]
        assert log.warning.call_args.kwargs["missing_asks"] == ["mail.body"]
        assert log.warning.call_args.kwargs["playbook_id"] == playbook.playbook_id
        assert log.warning.call_args.kwargs["task_id"] == "wf_1"


# --- what the run is given to resolve against ------------------------------


class TestRunContext:
    """The material a replay resolves its placeholders against.

    Every one of these is silent when wrong: the step still runs, with a hole in
    its arguments, and the tool does something subtly different from what was
    recorded.
    """

    async def test_the_previous_runs_results_are_addressable_by_tool_name(self) -> None:
        """$last_run must be looked up scoped to this workflow and user; a drift on either silently resolves to nothing and restarts pagination."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        previous = _past_run(RecordedCall(tool_name="list_events", result_digest='{"count": 7}'))

        async def find_recent(task_id: str, user_id: str, *, limit: int) -> list[TaskRunDocument]:
            return [previous] if (task_id, user_id) == ("wf_1", USER_ID) else []

        playbook = _playbook(
            [
                ToolStep(
                    id="mail",
                    tool="send_email",
                    args={"to": "$trigger.to", "body": "Last time $last_run.list_events.count"},
                )
            ]
        )

        result, _ = await _run(
            playbook, registry, seams=_Seams(find_previous=AsyncMock(side_effect=find_recent))
        )

        assert result.ok is True, result.failure
        assert recorder.calls[0][1]["body"] == "Last time 7"

    async def test_the_user_and_the_users_clock_reach_the_step(self) -> None:
        """$now must resolve in the workflow's own timezone, not the worker's, or a digest lands stamped an hour or a day off."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(
            [ToolStep(id="mail", tool="send_email", args={"to": "$user.email", "body": "$now"})]
        )

        result, _ = await _run(playbook, registry)

        assert result.ok is True, result.failure
        assert recorder.calls[0][1]["to"] == USER.email
        offset = datetime.now(Timezone.parse(USER.timezone).tzinfo).strftime("%z")
        assert recorder.calls[0][1]["body"].endswith(f"{offset[:3]}:{offset[3:]}")


# --- what the result reports -----------------------------------------------


async def test_a_finished_run_reports_every_step_it_completed() -> None:
    """An empty completed-steps list on a run that already sent mail is how a workflow sends twice."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))

    result, _ = await _run(_playbook(AGENDA_STEPS), registry)

    assert result.ok is True, result.failure
    assert result.completed == [
        'events (list_events {"calendar_id":"primary"}) -> {"count": 12}',
        'mail (send_email {"to":"team@example.com"}) -> sent',
    ]


async def test_a_run_that_stops_after_the_ask_fill_still_reports_the_call_it_made() -> None:
    """A stopped run must still report the ask fill's llm_calls; it reports through failure, not a result."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder, failing="list_events"))
    playbook = _playbook(
        [
            ToolStep(
                id="mail",
                tool="send_email",
                args={"to": "$trigger.to", "body": _slot("Summarise the day.")},
            ),
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
        ]
    )

    result, llm = await _run(playbook, registry, ask_fill=_ask_fill({"mail.body": "A quiet day."}))

    assert result.ok is False
    assert llm.await_count == 1
    assert result.llm_calls == 1
    assert result.completed == [
        'mail (send_email {"to":"team@example.com","body":"A quiet day."}) -> sent'
    ]


# --- how the replay graph is built -----------------------------------------


@contextmanager
def _spy_graph_build() -> Generator[tuple[list[dict[str, Any]], list[dict[str, Any]]]]:
    """Record how the step's graph was asked for, while still building the real one.

    The production functions still run, so every other assertion in the test is
    about a real graph; only the arguments are captured on the way through.
    """
    agent_calls: list[dict[str, Any]] = []
    stack_calls: list[dict[str, Any]] = []

    def spy_agent(llm: Any, tool_registry: Any, **kwargs: Any) -> Any:
        agent_calls.append({"llm": llm, "tool_registry": tool_registry, **kwargs})
        return real_create_agent(llm, tool_registry, **kwargs)

    def spy_stack(**kwargs: Any) -> Any:
        stack_calls.append(kwargs)
        return real_create_middleware_stack(**kwargs)

    with (
        patch(f"{TOOL_GRAPH}.create_agent", spy_agent),
        patch(f"{TOOL_GRAPH}.create_middleware_stack", spy_stack),
    ):
        yield agent_calls, stack_calls


class TestReplayGraphContract:
    """What a replayed step's graph is, and what it deliberately is not.

    A replay is only cheaper than an agent because the graph it runs has the
    thinking parts switched off. Each one back on is a silent regression: the
    accounting middleware bills a scripted turn as a model call, summarization
    compacts a history that does not exist, the subagent middleware puts a
    reasoning model back inside a run that has none, and retrieval lets a replay
    discover a tool the recorded run never used.
    """

    async def test_the_step_graph_is_scripted_with_the_recorded_call_and_nothing_else(
        self,
    ) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(
            [ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"})]
        )

        with _spy_graph_build() as (agent_calls, _):
            result, _llm = await _run(playbook, registry)

        assert result.ok is True, result.failure
        assert len(agent_calls) == 1
        kwargs = agent_calls[0]
        assert set(kwargs) == {"llm", "tool_registry", "tools_config", "agent_config"}
        assert kwargs["agent_config"].agent_name == "playbook_replay"
        # A replay never discovers tools: it runs calls a real run already made.
        assert kwargs["tools_config"].disable_retrieve_tools is True
        assert isinstance(kwargs["llm"], ScriptedModel)
        assert [(c.name, c.args) for c in kwargs["llm"].script] == [
            ("list_events", {"calendar_id": "primary"})
        ]
        assert sorted(kwargs["tools_config"].initial_tool_ids) == [
            "execute",
            "file_notes",
            "list_events",
            "send_email",
        ]

    async def test_the_step_graph_has_the_thinking_middleware_switched_off(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(
            [ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"})]
        )

        with _spy_graph_build() as (agent_calls, stack_calls):
            result, _llm = await _run(playbook, registry)

        assert result.ok is True, result.failure
        assert stack_calls == [
            {
                "agent_name": "playbook_replay",
                "chat_llm": ScriptedModel(
                    script=[ScriptedCall(name="list_events", args={"calendar_id": "primary"})]
                ),
                "accounting": AccountingOptions(enabled=False, recursion_limit=8),
                "context": ContextOptions(summarize=False),
            }
        ]
        # The stack the graph was actually given is the one built above, not a
        # default stack quietly assembled somewhere else.
        assert agent_calls[0]["agent_config"].middleware is not None


# --- the narration prompt's sections ---------------------------------------


def _prompt_block(prompt: str, tag: str) -> str:
    """Extract the text inside one <tag> section of a model call's prompt."""
    return prompt.split(f"<{tag}>\n", 1)[1].split(f"\n</{tag}>", 1)[0]


class TestNarrationSections:
    """The exact material the model calls write from.

    The model cannot tell a section that is wrong from one that is right, so a
    prompt assembled from the wrong steps produces a confident, wrong result.
    Every section is pinned as a whole rather than sampled, because a section
    that silently loses a line reads as complete.
    """

    async def test_the_still_to_run_section_starts_at_the_step_being_run(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(
            [
                ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
                ToolStep(
                    id="mail",
                    tool="send_email",
                    args={"to": "$trigger.to", "body": _slot("Write the digest.")},
                ),
                ToolStep(id="more", tool="list_events", args={"calendar_id": "second"}),
            ]
        )

        result, llm = await _run(
            playbook, registry, ask_fill=_ask_fill({"mail.body": "Twelve today."})
        )

        assert result.ok is True, result.failure
        # The ask fill fires at step 2, so step 1 already ran and stays listed.
        assert _prompt_block(_ask_prompt(llm), "still_to_run") == (
            "mail (send_email)\nmore (list_events)"
        )

    async def test_a_playbook_with_no_slots_says_so_rather_than_leaving_it_blank(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))

        result, llm = await _run(_playbook(AGENDA_STEPS), registry)

        assert result.ok is True, result.failure
        assert _prompt_block(str(last_await(llm).args[1]), "asks") == "none"

    async def test_a_slot_is_listed_with_its_budget_and_nothing_it_cannot_have(self) -> None:
        """An inline slot is exactly two lines with no works-from steps list, since it has no way to name a subset of what already ran."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(
            [
                ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
                ToolStep(id="mail", tool="send_email", args={"to": "$trigger.to"}),
                ToolStep(
                    id="note",
                    tool="send_email",
                    args={"to": "$trigger.to", "body": _slot("Write the digest.")},
                ),
            ]
        )

        result, llm = await _run(
            playbook, registry, ask_fill=_ask_fill({"note.body": "Twelve today."})
        )

        assert result.ok is True, result.failure
        assert _prompt_block(_ask_prompt(llm), "asks") == "\n".join(
            [
                "- note.body: Write the digest.",
                f"  budget: about {DEFAULT_ASK_MAX_TOKENS} tokens",
            ]
        )
        # One step per line: run together, two calls read as one call whose
        # result is the other's, and the slot is written from that.
        assert _prompt_block(_ask_prompt(llm), "ran") == (
            'events (list_events {"calendar_id":"primary"}) -> {"count": 12}\n'
            'mail (send_email {"to":"team@example.com"}) -> sent'
        )

    async def test_a_slot_inside_a_list_argument_still_triggers_the_ask_fill(self) -> None:
        """A slot nested inside a list argument must still be found and filled; its key encodes the list index."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(
            [
                ToolStep(
                    id="notes",
                    tool="file_notes",
                    args={"items": ["intro", _slot("Write the digest.")]},
                )
            ]
        )

        result, llm = await _run(
            playbook, registry, ask_fill=_ask_fill({"notes.items.1": "Twelve today."})
        )

        assert result.ok is True, result.failure
        assert llm.await_count == 2
        assert recorder.calls[0][1]["items"] == ["intro", "Twelve today."]
        assert "- notes.items.1: Write the digest." in _ask_prompt(llm)


# --- steps that depend on what ran ------------------------------------------


EVENTS = '{"items": [{"id": "e1", "who": "Ravi"}, {"id": "e2", "who": "Dana"}], "none": []}'


class TestStepsThatDepend:
    """A when, a pick, and a step that reads one that did not run."""

    async def _replay(
        self, steps: list[PlaybookStep], answers: dict[str, str] | None = None
    ) -> tuple[PlaybookRunResult, list[tuple[str, dict[str, Any]]], AsyncMock]:
        recorder = _Recorder()
        listed = ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"})
        result, llm = await _run(
            _playbook([listed, *steps]),
            _FakeRegistry(_tools(recorder, events_result=EVENTS)),
            ask_fill=_ask_fill(answers) if answers else None,
        )
        return result, [call for call in recorder.calls if call[0] != "list_events"], llm

    @staticmethod
    def _mail(when: object, **args: object) -> ToolStep:
        return ToolStep.model_validate(
            {
                "id": "mail",
                "tool": "send_email",
                "args": {"to": "a@b.example", **args},
                "when": when,
            }
        )

    @pytest.mark.parametrize(
        ("when", "sent"),
        [("$steps.events.items", 1), ("$steps.events.none", 0), ("$steps.events.items.1.who", 1)],
    )
    async def test_a_step_runs_when_the_result_it_names_is_there(
        self, when: str, sent: int
    ) -> None:
        result, calls, llm = await self._replay([self._mail(when)])
        assert result.ok is True, result.failure
        assert len(calls) == sent
        # Code reads the result itself: the only model call is the write-up.
        assert llm.await_count == 1
        said = "mail did not run: its when did not hold"
        assert (said in _prompt_block(_result_prompt(llm), "ran")) is (sent == 0)

    @pytest.mark.parametrize(("answer", "sent"), [("yes", 1), ("Yes.", 1), ("no", 0), (" No ", 0)])
    async def test_a_question_is_answered_from_what_ran(self, answer: str, sent: int) -> None:
        step = self._mail(_slot("Is somebody new on the list?"))
        result, calls, llm = await self._replay([step], {"mail.$when": answer})
        assert result.ok is True, result.failure
        assert len(calls) == sent
        asks = _prompt_block(_ask_prompt(llm), "asks")
        assert "- mail.$when: Is somebody new on the list?" in asks
        assert "answer: yes, no, or unsure when what ran does not settle it" in asks

    @pytest.mark.parametrize("answer", ["unsure", "probably", "yesX"])
    async def test_a_model_that_cannot_tell_hands_the_run_to_the_agent(self, answer: str) -> None:
        step = self._mail(_slot("Is somebody new on the list?"))
        result, calls, _ = await self._replay([step], {"mail.$when": answer})
        assert (result.ok, result.unsettled, calls) == (False, True, [])
        assert str(result.failure).startswith(
            "Playbook stopped at step 2 (send_email): "
            "nothing that ran settles: Is somebody new on the list?. Completed: events"
        )

    async def test_a_when_on_a_result_that_is_not_there_stops_the_run_at_its_step(self) -> None:
        result, calls, _ = await self._replay([self._mail("$steps.events.total")])
        assert (result.ok, result.unsettled, calls) == (False, False, [])
        assert str(result.failure).startswith(
            "Playbook stopped at step 2 (send_email): $steps.events.total"
        )

    async def test_what_reads_a_step_that_did_not_run_does_not_run_either(self) -> None:
        notes = ToolStep(id="notes", tool="file_notes", args={"items": ["$steps.mail.id"]})
        after = ToolStep(id="last", tool="file_notes", args={"items": ["done"]})
        result, calls, llm = await self._replay([self._mail("$steps.events.none"), notes, after])
        assert result.ok is True, result.failure
        assert calls == [("file_notes", {"items": ["done"]})]
        assert "notes did not run: mail did not run" in _result_prompt(llm)

    @pytest.mark.parametrize("options", [["Ravi", "Dana"], None])
    async def test_a_choice_is_kept_for_the_steps_after_it(self, options: list[str] | None) -> None:
        pick = PickStep.model_validate(
            {"id": "who", "pick": _slot("Whom to write to?"), "options": options}
        )
        step = self._mail(None, body="Hi $steps.who.choice")
        result, calls, _ = await self._replay([pick, step], {"who.$pick": "Dana"})
        assert result.ok is True, result.failure
        assert calls == [("send_email", {"to": "a@b.example", "body": "Hi Dana"})]

    @pytest.mark.parametrize(
        ("answer", "because", "unsettled"),
        [
            ("unsure", "nothing that ran settles: Which event?", True),
            ("e9", "'e9' is not one of its options", False),
        ],
    )
    async def test_a_choice_must_be_one_of_what_ran(
        self, answer: str, because: str, unsettled: bool
    ) -> None:
        pick = PickStep.model_validate(
            {"id": "which", "pick": _slot("Which event?"), "options": "$steps.events.items"}
        )
        result, calls, llm = await self._replay(
            [pick, self._mail(None, body="$steps.which.choice")], {"which.$pick": answer}
        )
        assert (result.ok, result.unsettled, calls) == (False, unsettled, [])
        assert str(result.failure).startswith(
            f"Playbook stopped at step 2 (which): {because}. Completed: events"
        )
        assert "exactly one of [" in _prompt_block(_ask_prompt(llm), "asks")

    @pytest.mark.parametrize(
        ("options", "takes", "goes_on"),
        [
            (["Ravi", "Dana"], 'exactly one of ["Ravi", "Dana"]', False),
            (None, "the choice alone", True),
        ],
    )
    async def test_the_model_is_told_what_it_may_choose_and_held_to_it(
        self, options: list[str] | None, takes: str, goes_on: bool
    ) -> None:
        pick = PickStep.model_validate({"id": "who", "pick": _slot("Whom?"), "options": options})
        result, _, llm = await self._replay([pick], {"who.$pick": "Bob"})
        assert _prompt_block(_ask_prompt(llm), "asks") == (
            f"- who.$pick: Whom?\n  answer: {takes}, or unsure when what ran does not settle it"
        )
        assert result.ok is goes_on

    async def test_options_that_are_no_list_any_more_are_a_moved_shape(self) -> None:
        pick = PickStep.model_validate(
            {"id": "which", "pick": _slot("Which?"), "options": "$steps.events.items.0.id"}
        )
        result, _, llm = await self._replay([pick])
        assert result.ok is False
        assert str(result.failure).startswith(
            "Playbook stopped at step 2 (which): $steps.events.items.0.id is str, not a list"
        )
        llm.assert_not_awaited()


# --- when each model call happens ------------------------------------------


class TestCallOrder:
    """When the two model calls fire, relative to the steps.

    Seen live on "write a note (an $ask slot), then create_todo with it": one call
    filled the slot AND wrote the result AND judged the run, before create_todo
    ran. The verdict said "the create_todo step had not run, so no todo was
    created", the replay was distrusted and the agent redid the fire. The ask
    has to be written before the step that needs it; the result and the verdict
    have to be written after the last step, from its result.
    """

    ASK_STEPS: ClassVar[list[PlaybookStep]] = [
        ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
        ToolStep(
            id="mail",
            tool="send_email",
            args={"to": "$trigger.to", "body": {"$ask": "Write the digest."}},
        ),
    ]

    async def test_the_ask_call_precedes_its_step_and_the_result_call_follows_the_last(
        self,
    ) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        answers = [_ask_fill({"mail.body": "Twelve today."}), _narration()]
        tools_run_before_each_call: list[list[str]] = []

        async def model(schema: object, prompt: object, **kwargs: object) -> object:
            tools_run_before_each_call.append([name for name, _ in recorder.calls])
            return answers[len(tools_run_before_each_call) - 1]

        result, llm = await _run(
            _playbook(self.ASK_STEPS),
            registry,
            seams=_Seams(llm=AsyncMock(side_effect=model)),
        )

        assert result.ok is True, result.failure
        assert tools_run_before_each_call == [
            ["list_events"],
            ["list_events", "send_email"],
        ]
        # The end call writes from the last step's actual result, which only
        # exists because it ran after that step.
        assert 'mail (send_email {"to":"team@example.com","body":' in _result_prompt(llm)
        assert result.llm_calls == 2

    async def test_the_result_call_lists_nothing_as_still_to_run_when_the_run_completed(
        self,
    ) -> None:
        """A completed run's still_to_run section must be empty; the verdict is judged against it."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))

        result, llm = await _run(
            _playbook(self.ASK_STEPS), registry, ask_fill=_ask_fill({"mail.body": "x"})
        )

        assert result.ok is True, result.failure
        prompt = _result_prompt(llm)
        assert "<still_to_run>" not in prompt
        assert _prompt_block(prompt, "ran") == "\n".join(result.completed)
        # The ask call, by contrast, was told what was still to come.
        assert _prompt_block(_ask_prompt(llm), "still_to_run") == "mail (send_email)"

    async def test_the_ask_calls_answers_resolve_the_later_steps_arguments(self) -> None:
        """A slot's text comes from the ask call; the result call writes no slots at all."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))

        result, _ = await _run(
            _playbook(self.ASK_STEPS),
            registry,
            ask_fill=_ask_fill({"mail.body": "Written by the ask call."}),
            narration=_narration("Written by the result call."),
        )

        assert result.ok is True, result.failure
        assert recorder.calls[1][1]["body"] == "Written by the ask call."
        assert result.text == "Written by the result call."

    async def test_the_result_call_sees_the_filled_asks_for_context(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))

        result, llm = await _run(
            _playbook(self.ASK_STEPS),
            registry,
            ask_fill=_ask_fill({"mail.body": "Twelve today."}),
        )

        assert result.ok is True, result.failure
        assert _prompt_block(_result_prompt(llm), "asks") == "- mail.body: Twelve today."


# --- what a stopped run reports --------------------------------------------


class TestFailureReport:
    """The report a stopped run hands back to the worker.

    It is the only thing the worker and the fallback agent get: which step
    stopped it, on what tool, why, and what had already really happened. A
    report that loses the position or the reason turns a precise handover into
    "something went wrong somewhere".
    """

    async def test_a_denied_tool_names_its_position_and_the_reason(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(
            [
                ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
                ToolStep(id="mine", tool="grep", args={"pattern": "x"}),
            ]
        )

        result, _ = await _run(playbook, registry)

        assert result.ok is False
        assert result.failure is not None
        assert result.failure.startswith(
            "Playbook stopped at step 2 (grep): no tool named 'grep' exists. Completed: "
        )

    async def test_a_stale_placeholder_names_its_position(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(
            [
                ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
                ToolStep(id="mail", tool="send_email", args={"to": "$steps.gone.address"}),
            ]
        )

        result, _ = await _run(playbook, registry)

        assert result.ok is False
        assert present(result.failure).startswith("Playbook stopped at step 2 (send_email): ")
        assert "$steps.gone.address" in present(result.failure)

    async def test_a_gated_call_names_its_position_and_tool(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))

        result, _ = await _run(_playbook(AGENDA_STEPS), registry, policy="ask")

        assert result.ok is False
        assert present(result.failure).startswith(
            "Playbook stopped at step 1 (list_events): refused by the approval gate: "
        )

    async def test_the_report_quotes_every_step_that_had_already_run(self) -> None:
        """A fallback agent is told what not to redo, so a dropped line is a double send."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(
            [
                ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
                ToolStep(id="mail", tool="send_email", args={"to": "$trigger.to"}),
                ToolStep(id="gone", tool="send_email", args={"to": "$steps.gone.address"}),
            ]
        )

        result, _ = await _run(playbook, registry)

        assert result.ok is False
        assert (
            'Completed: events (list_events {"calendar_id":"primary"}) -> {"count": 12}; mail (send_email {"to":"team@example.com"}) -> sent.'
            in present(result.failure)
        )


# --- the trace ---------------------------------------------------------------


class TestTrace:
    """What lands on the durable record, and under what identity.

    The trace is what stops the fallback agent from repeating a side effect and
    what a later run's $last_run reads. A call recorded under the wrong
    category or without its arguments is a record that cannot be replayed or
    audited afterwards.
    """

    async def test_a_recorded_call_carries_its_category_and_arguments(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))

        result, _ = await _run(_playbook(AGENDA_STEPS), registry)

        assert result.ok is True, result.failure
        assert [(c.tool_name, c.tool_category) for c in result.trace] == [
            ("list_events", "calendar"),
            ("send_email", "mail"),
        ]
        assert result.trace[0].args == {"calendar_id": "primary"}
        assert result.trace[1].args == {"to": "team@example.com"}
        # Marked as the replay's own: the next run's empty-result check compares
        # only against replayed calls, so a call recorded as an agent's is a
        # comparison that silently never happens.
        assert [call.replayed for call in result.trace] == [True, True]

    async def test_a_call_through_execute_is_recorded_and_told_as_the_tool_it_ran(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))

        result, _ = await _run(_playbook([_fetch_mail(account="work@acme.com")]), registry)

        assert result.ok is True, result.failure
        assert recorder.calls == [
            ("GMAIL_FETCH_MESSAGES", {"query": "is:unread", "account": "work@acme.com"})
        ]
        assert result.trace == [
            RecordedCall(
                tool_name="GMAIL_FETCH_MESSAGES",
                args={"query": "is:unread"},
                result_digest='{"count": 12}',
                replayed=True,
                proxied=True,
                account="work@acme.com",
            )
        ]
        assert result.completed == [
            'mail (GMAIL_FETCH_MESSAGES {"query":"is:unread"}) -> {"count": 12}'
        ]

    async def test_a_call_the_tool_takes_itself_is_not_recorded_as_proxied(self) -> None:
        registry = _FakeRegistry(_tools(_Recorder()))

        result, _ = await _run(_playbook(AGENDA_STEPS), registry)

        assert {(call.proxied, call.account) for call in result.trace} == {(False, None)}

    async def test_a_result_that_cannot_be_recorded_stops_the_run_with_the_steps_before_it(
        self,
    ) -> None:
        """Regression: a digest the model refused used to raise out of run_playbook and lose the steps already on the trace."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(AGENDA_STEPS)

        def over_long(output: object, max_chars: int = RESULT_DIGEST_MAX_CHARS) -> str:
            if output == "sent":
                return "x" * (RESULT_DIGEST_MAX_CHARS + 1)
            return build_result_digest(output, max_chars=max_chars)

        with patch(f"{MODULE}.build_result_digest", over_long), patch(f"{MODULE}.log") as log:
            result, _ = await _run(playbook, registry)

        assert result.ok is False
        assert result.failure is not None
        assert "step 2 (send_email)" in result.failure
        assert "could not be recorded" in result.failure
        assert [call.tool_name for call in result.trace] == ["list_events"]
        assert [name for name, _ in recorder.calls] == ["list_events", "send_email"]
        # A call that ran and could not be written down is the one failure that
        # leaves a real side effect off the record, so the event carries every
        # id needed to find it by hand afterwards.
        assert log.exception.call_args.args == (
            f"{LogTag.WORKFLOW} Playbook step ran but its result could not be recorded",
        )
        assert log.exception.call_args.kwargs == {
            "playbook_id": playbook.playbook_id,
            "task_id": "wf_1",
            "tool_name": "send_email",
            "error_type": "ValidationError",
        }


# --- the identity a replayed call runs under -------------------------------


class TestCallIdentity:
    async def test_every_step_runs_as_the_executors_own_call(self) -> None:
        """Integrations are reached by the executor itself, so no replayed call is tagged as a subagent's."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(
            [
                ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
                ToolStep(id="more", tool="list_events", args={"calendar_id": "second"}),
            ]
        )

        result, _ = await _run(playbook, registry)

        assert result.ok is True, result.failure
        assert [call[1]["subagent"] for call in recorder.calls] == [None, None]


# --- results that are not a plain string -----------------------------------


def _special_tools(recorder: _Recorder) -> dict[str, BaseTool]:
    """Tools whose results take the shapes a replay has to survive."""

    @tool
    async def big_report(query: Annotated[str, "Query"]) -> ToolMessage:
        """Produce a report too large to return inline, and offload it to a file.

        Carries the same structured marker the compaction middleware stamps on a
        message it offloads, which is the one shape read_offload reads.
        """
        recorder.calls.append(("big_report", {"query": query}))
        return ToolMessage(
            content="first rows",
            tool_call_id=scripted_call_id(0),
            name="big_report",
            additional_kwargs=mark_offload(
                {},
                {
                    "path": "/workspace/report.jsonl",
                    "bytes": 4096,
                    "fmt": "jsonl",
                    "producer": "big_report",
                    "records": 120,
                },
            ),
        )

    @tool
    async def stash(note: Annotated[str, "Note"]) -> Command:
        """Write to the graph's state instead of answering."""
        recorder.calls.append(("stash", {"note": note}))
        return Command(update={"todos": []})

    @tool
    async def rich_result(topic: Annotated[str, "Topic"]) -> ToolMessage:
        """Answer in content blocks rather than one string."""
        recorder.calls.append(("rich_result", {"topic": topic}))
        return ToolMessage(
            content=[{"type": "text", "text": "twelve events"}],
            tool_call_id=scripted_call_id(0),
            name="rich_result",
        )

    @tool
    async def send_note(body: Annotated[str, "Body"]) -> str:
        """Send a note."""
        recorder.calls.append(("send_note", {"body": body}))
        return "sent"

    @tool
    async def keep(since: Annotated[Any, "Anything the playbook recorded"]) -> str:
        """Take an argument of whatever shape the record holds."""
        recorder.calls.append(("keep", {"since": since}))
        return "kept"

    @tool
    async def needs_approval(topic: Annotated[str, "Topic"]) -> ToolMessage:
        """Answer the way the gate does when it refuses: a verdict, in blocks."""
        recorder.calls.append(("needs_approval", {"topic": topic}))
        return ToolMessage(
            content=[{"type": "text", "text": "not approved for a background run"}],
            tool_call_id=scripted_call_id(0),
            name="needs_approval",
            additional_kwargs={HIL_STATUS_KWARG: "denied"},
        )

    return {
        "big_report": big_report,
        "stash": stash,
        "rich_result": rich_result,
        "send_note": send_note,
        "keep": keep,
        "needs_approval": needs_approval,
    }


class TestNonStringResults:
    """A recorded call does not always come back as a string, and a replay has to cope.

    Each of these shapes is produced by a real tool in the registry, and each one
    mishandled looks like a successful step that quietly carried nothing: an
    offloaded file the next step cannot open, a state update reported as a
    result, or content blocks flattened to nothing.
    """

    async def test_an_offloaded_result_is_addressable_as_a_file_by_the_next_step(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_special_tools(recorder))
        playbook = _playbook(
            [
                ToolStep(id="report", tool="big_report", args={"query": "everything"}),
                ToolStep(id="note", tool="send_note", args={"body": "$steps.report.file"}),
            ]
        )

        result, _ = await _run(playbook, registry)

        assert result.ok is True, result.failure
        assert recorder.calls[1][1]["body"] == "/workspace/report.jsonl"

    async def test_a_command_with_no_reply_stops_the_run_and_says_so(self) -> None:
        """A state-only Command answers nothing; an empty success would let every later $steps reference resolve against a hole."""
        recorder = _Recorder()
        registry = _FakeRegistry(_special_tools(recorder))
        playbook = _playbook([ToolStep(id="s", tool="stash", args={"note": "later"})])

        result, _ = await _run(playbook, registry)

        assert result.ok is False
        assert result.failure is not None
        assert result.failure.startswith(
            "Playbook stopped at step 1 (stash): Error: ValueError: Expected to have a matching "
            "ToolMessage in Command.update for tool 'stash'"
        )
        assert result.failure.endswith("Completed: nothing. Nothing after that step ran.")

    async def test_a_content_block_result_is_recorded_as_its_text_not_as_nothing(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_special_tools(recorder))
        playbook = _playbook([ToolStep(id="r", tool="rich_result", args={"topic": "today"})])

        result, _ = await _run(playbook, registry)

        assert result.ok is True, result.failure
        assert "twelve events" in result.completed[0]
        assert "twelve events" in result.trace[0].result_digest


def test_a_scripted_turn_is_a_bare_tool_call_and_nothing_else() -> None:
    """A scripted turn's content must be empty: LangChain routes on the call's type, so any text gets dropped and the step silently never runs."""
    model = ScriptedModel(
        script=[ScriptedCall(name="list_events", args={"calendar_id": "primary"})]
    )

    message = model.turn_for([HumanMessage(content="go")])

    assert message.content == ""
    assert len(message.tool_calls) == 1
    call = message.tool_calls[0]
    assert call["name"] == "list_events"
    assert call["args"] == {"calendar_id": "primary"}
    assert call["id"] == scripted_call_id(0)
    assert call["type"] == "tool_call"


# --- results that are wrong without being errors ----------------------------


def _fetch_mail(**named: str) -> ToolStep:
    return ToolStep(
        id="mail",
        tool="execute",
        args={
            "tool_name": "GMAIL_FETCH_MESSAGES",
            "task_description": "GMAIL_FETCH_MESSAGES",
            "data": {"query": "is:unread"},
            **named,
        },
    )


def _past_run(
    *calls: RecordedCall,
    mode: RunMode = RunMode.REPLAY,
    status: Literal["success", "failed"] = "success",
) -> TaskRunDocument:
    at = datetime(2026, 9, 5, 9, tzinfo=UTC)
    return TaskRunDocument(
        id="run_before",
        user_id=USER_ID,
        task_id="wf_1",
        cause=RunCause.EVENT,
        status=status,
        end_reason=None if status == "success" else RunEndReason.AGENT_ERROR,
        started_at=at,
        completed_at=at,
        run_mode=mode,
        trace=list(calls),
    )


def _previous_run(*calls: RecordedCall, mode: RunMode = RunMode.REPLAY) -> AsyncMock:
    return AsyncMock(return_value=[_past_run(*calls, mode=mode)])


class TestErrorEnvelope:
    """A tool that catches its own failure and answers success-status with a failure message is still a failed step."""

    async def test_a_success_false_envelope_stops_the_step_with_its_message(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(
            _tools(
                recorder,
                events_result='{"success": false, "error": "Insufficient permission: calendar"}',
            )
        )

        result, llm = await _run(_playbook(AGENDA_STEPS), registry)

        assert result.ok is False
        assert result.suspect is None
        assert result.failure is not None
        assert result.failure.startswith(
            "Playbook stopped at step 1 (list_events): Insufficient permission: calendar."
        )
        assert [name for name, _ in recorder.calls] == ["list_events"]
        assert llm.await_count == 0

    async def test_the_failed_call_is_still_on_the_record(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(
            _tools(recorder, events_result='{"success": false, "error": "expired token"}')
        )

        result, _ = await _run(_playbook(AGENDA_STEPS), registry)

        assert [call.tool_name for call in result.trace] == ["list_events"]
        assert result.trace[0].result_digest == '{"success": false, "error": "expired token"}'

    async def test_a_non_empty_error_field_fails_even_without_a_success_flag(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(
            _tools(recorder, events_result='{"error": "rate limited", "items": []}')
        )

        result, _ = await _run(_playbook(AGENDA_STEPS), registry)

        assert result.ok is False
        assert "rate limited" in (result.failure or "")

    async def test_a_bare_success_false_still_names_a_reason(self) -> None:
        """An envelope with only success: false gets the runner's own fallback reason rather than an empty one reaching the agent."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"success": false}'))

        result, _ = await _run(_playbook(AGENDA_STEPS), registry)

        assert result.ok is False
        assert result.failure is not None
        assert result.failure.startswith(
            "Playbook stopped at step 1 (list_events): the tool reported success=false."
        )

    async def test_a_success_envelope_with_a_null_error_is_a_result(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(
            _tools(recorder, events_result='{"success": true, "error": null, "items": [1]}')
        )

        result, _ = await _run(_playbook(AGENDA_STEPS), registry)

        assert result.ok is True, result.failure
        assert [name for name, _ in recorder.calls] == ["list_events", "send_email"]

    async def test_the_quoted_message_is_bounded(self) -> None:
        long_error = "x" * 400
        recorder = _Recorder()
        registry = _FakeRegistry(
            _tools(recorder, events_result=json.dumps({"success": False, "message": long_error}))
        )

        result, _ = await _run(_playbook(AGENDA_STEPS), registry)

        assert result.ok is False
        assert "x" * 120 in (result.failure or "")
        assert "x" * 121 not in (result.failure or "")


class TestSuspectVerdict:
    """A run that completes can still be wrong: suspect says why without stopping it, and the worker judges the result."""

    PREVIOUS_HAD_THREE = RecordedCall(
        replayed=True,
        tool_name="list_events",
        result_digest='{"items": [{"id": 1}, {"id": 2}, {"id": 3}]}',
    )

    async def test_empty_where_the_previous_replay_had_items_stops_the_run_there(self) -> None:
        """The record's verdict is known the moment the step returns, so later steps must not run on distrusted data, and no narration follows."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"items": []}'))

        result, llm = await _run(
            _playbook(AGENDA_STEPS),
            registry,
            seams=_Seams(find_previous=_previous_run(self.PREVIOUS_HAD_THREE)),
        )

        assert result.ok is True, result.failure
        assert (
            result.suspect == "list_events returned no items where the last run with results had 3"
        )
        assert [name for name, _ in recorder.calls] == ["list_events"]
        assert result.text == ""
        assert llm.await_count == 0

    async def test_a_result_with_items_is_not_measured_against_the_previous_replay(
        self,
    ) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"items": [{"id": 9}]}'))

        result, _ = await _run(
            _playbook(AGENDA_STEPS),
            registry,
            seams=_Seams(find_previous=_previous_run(self.PREVIOUS_HAD_THREE)),
        )

        assert result.ok is True, result.failure
        assert result.suspect is None
        assert [name for name, _ in recorder.calls] == ["list_events", "send_email"]

    async def test_a_run_stopped_on_the_records_word_still_reports_what_it_did(self) -> None:
        """An early-return result is a full result: without its trace a stopped run would repeat a side effect that already happened."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"items": []}'))
        playbook = _playbook(
            [
                ToolStep(
                    id="mail",
                    tool="send_email",
                    args={"to": "$trigger.to", "body": _slot("Write the digest.")},
                ),
                ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ]
        )

        result, llm = await _run(
            playbook,
            registry,
            ask_fill=_ask_fill({"mail.body": "Twelve today."}),
            seams=_Seams(find_previous=_previous_run(self.PREVIOUS_HAD_THREE)),
        )

        assert result.ok is True, result.failure
        assert result.suspect is not None
        assert [call.tool_name for call in result.trace] == ["send_email", "list_events"]
        assert result.completed == [
            'mail (send_email {"to":"team@example.com","body":"Twelve today."}) -> sent',
            'events (list_events {"calendar_id":"primary"}) -> {"items": []}',
        ]
        assert result.llm_calls == 1
        assert llm.await_count == 1

    async def test_a_suspect_narration_with_no_reason_still_says_why(self) -> None:
        """A 'suspect, no reason' verdict is acted on by the worker; the run must supply a fallback reason."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        narration = PlaybookNarration(result="Twelve events.", outcome="suspect", reason="")

        result, _ = await _run(_playbook(AGENDA_STEPS), registry, narration=narration)

        assert result.suspect == "the narration judged the results suspect"

    async def test_items_the_agent_found_are_what_a_first_empty_replay_is_judged_against(
        self,
    ) -> None:
        """A playbook only makes the calls the agent's runs made, so their results are its baseline."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"items": []}'))
        previous = _previous_run(
            RecordedCall(tool_name="list_events", result_digest='{"items": [1, 2, 3]}'),
            mode=RunMode.AGENT,
        )

        result, _ = await _run(
            _playbook(AGENDA_STEPS), registry, seams=_Seams(find_previous=previous)
        )

        assert (
            result.suspect == "list_events returned no items where the last run with results had 3"
        )
        assert [name for name, _ in recorder.calls] == ["list_events"]

    async def test_an_empty_list_inside_a_result_envelope_counts_as_empty(self) -> None:
        """GAIA tool envelopes nest the list at data.messages, not the top: {"data": {"fetched_count": 0, "messages": []}}."""
        recorder = _Recorder()
        registry = _FakeRegistry(
            _tools(recorder, events_result='{"data": {"fetched_count": 0, "messages": []}}')
        )
        previous = _previous_run(
            RecordedCall(
                replayed=True,
                tool_name="list_events",
                result_digest='{"data": {"fetched_count": 2, "messages": [{"id": 1}, {"id": 2}]}}',
            )
        )

        result, _ = await _run(
            _playbook(AGENDA_STEPS), registry, seams=_Seams(find_previous=previous)
        )

        assert result.ok is True, result.failure
        assert (
            result.suspect == "list_events returned no items where the last run with results had 2"
        )

    @pytest.mark.parametrize(("agent_found", "is_doubted"), [("[]", False), ("[7]", True)])
    async def test_a_quiet_day_the_agent_had_is_known_through_execute_too(
        self, agent_found: str, is_doubted: bool
    ) -> None:
        registry = _FakeRegistry(_tools(_Recorder(), events_result='{"messages": []}'))
        agents = _past_run(
            RecordedCall(
                tool_name="GMAIL_FETCH_MESSAGES",
                result_digest=f'{{"messages": {agent_found}}}',
                proxied=True,
            ),
            mode=RunMode.AGENT,
        )
        busy = _past_run(
            RecordedCall(
                replayed=True,
                tool_name="GMAIL_FETCH_MESSAGES",
                result_digest='{"messages": [1, 2]}',
                proxied=True,
            )
        )

        result, _ = await _run(
            _playbook([_fetch_mail()]),
            registry,
            seams=_Seams(find_previous=AsyncMock(return_value=[busy, agents])),
        )

        assert result.ok is True, result.failure
        assert (result.suspect is not None) is is_doubted

    async def test_empty_with_no_previous_run_is_not_suspect(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"items": []}'))

        result, _ = await _run(_playbook(AGENDA_STEPS), registry)

        assert result.ok is True, result.failure
        assert result.suspect is None

    async def test_empty_where_the_previous_run_was_also_empty_is_not_suspect(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"items": []}'))
        previous = _previous_run(
            RecordedCall(replayed=True, tool_name="list_events", result_digest='{"items": []}')
        )

        result, _ = await _run(
            _playbook(AGENDA_STEPS), registry, seams=_Seams(find_previous=previous)
        )

        assert result.suspect is None

    async def test_the_previous_run_is_read_by_tool_name_not_position(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"items": []}'))
        previous = _previous_run(
            RecordedCall(replayed=True, tool_name="send_email", result_digest='{"items": [1, 2]}'),
            self.PREVIOUS_HAD_THREE,
        )

        result, _ = await _run(
            _playbook(AGENDA_STEPS), registry, seams=_Seams(find_previous=previous)
        )

        assert (
            result.suspect == "list_events returned no items where the last run with results had 3"
        )

    async def test_the_previous_runs_last_call_of_the_tool_is_the_one_compared(self) -> None:
        """$last_run resolves a twice-called tool to its LAST result; the empty-result check used to read the FIRST and miss a successful retry."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"items": []}'))
        previous = _previous_run(
            RecordedCall(replayed=True, tool_name="list_events", result_digest='{"items": []}'),
            self.PREVIOUS_HAD_THREE,
        )

        result, _ = await _run(
            _playbook(AGENDA_STEPS), registry, seams=_Seams(find_previous=previous)
        )

        assert (
            result.suspect == "list_events returned no items where the last run with results had 3"
        )

    async def test_the_narrations_verdict_becomes_the_reason(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        narration = PlaybookNarration(
            result="No events were found.", outcome="suspect", reason="the agenda came back empty"
        )

        result, _ = await _run(_playbook(AGENDA_STEPS), registry, narration=narration)

        assert result.ok is True, result.failure
        assert result.suspect == "the agenda came back empty"
        # The text is handed over untouched: flagging it is the worker's job.
        assert result.text == "No events were found."

    async def test_a_narration_that_says_ok_leaves_the_run_trusted(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))

        result, _ = await _run(
            _playbook(AGENDA_STEPS),
            registry,
            narration=PlaybookNarration(result="Twelve events.", outcome="ok", reason=""),
        )

        assert result.suspect is None

    async def test_the_deterministic_reason_wins_over_the_narrations(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"items": []}'))
        narration = PlaybookNarration(
            result="Nothing today.", outcome="suspect", reason="the model's own take"
        )

        result, _ = await _run(
            _playbook(AGENDA_STEPS),
            registry,
            narration=narration,
            seams=_Seams(find_previous=_previous_run(self.PREVIOUS_HAD_THREE)),
        )

        assert (
            result.suspect == "list_events returned no items where the last run with results had 3"
        )

    async def test_a_record_verdict_names_the_record_as_its_source(self) -> None:
        """The result must say whether the verdict came from a deterministic record check or the model's own opinion."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"items": []}'))

        result, _ = await _run(
            _playbook(AGENDA_STEPS),
            registry,
            seams=_Seams(find_previous=_previous_run(self.PREVIOUS_HAD_THREE)),
        )

        assert result.suspect is not None

    async def test_a_narrations_doubt_is_told_in_its_words(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        narration = PlaybookNarration(
            result="No events were found.", outcome="suspect", reason="the agenda came back empty"
        )

        result, _ = await _run(_playbook(AGENDA_STEPS), registry, narration=narration)

        assert result.suspect == "the agenda came back empty"

    async def test_when_both_speak_the_record_is_what_is_told(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"items": []}'))
        narration = PlaybookNarration(
            result="Nothing today.", outcome="suspect", reason="the model's own take"
        )

        result, _ = await _run(
            _playbook(AGENDA_STEPS),
            registry,
            narration=narration,
            seams=_Seams(find_previous=_previous_run(self.PREVIOUS_HAD_THREE)),
        )

        assert result.suspect is not None and "returned no items" in result.suspect

    async def test_a_trusted_run_has_nothing_to_doubt(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))

        result, _ = await _run(
            _playbook(AGENDA_STEPS),
            registry,
            narration=PlaybookNarration(result="Twelve events.", outcome="ok", reason=""),
        )

        assert result.suspect is None

    async def test_a_stopped_run_never_carries_a_suspect_reason(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, failing="list_events"))

        result, _ = await _run(
            _playbook(AGENDA_STEPS),
            registry,
            seams=_Seams(find_previous=_previous_run(self.PREVIOUS_HAD_THREE)),
        )

        assert result.ok is False
        assert result.suspect is None

    async def test_the_narration_is_asked_for_a_verdict(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))

        _, llm = await _run(_playbook(AGENDA_STEPS), registry)

        prompt = _result_prompt(llm)
        # Code judges an empty result against the task's runs; a model asked too calls a quiet day wrong.
        assert "An empty result is not suspect either" in prompt
        # Seen live: the verdict ran mid-run and judged a step that had not
        # happened yet as "not done". The end call must be told to judge only
        # what is listed, and that the list is the whole run.
        assert "Judge only the steps listed under ran" in prompt
        assert "—" not in prompt

    async def test_a_suspect_verdict_from_the_end_call_names_the_narration_as_its_source(
        self,
    ) -> None:
        """With asks, the verdict comes from the second (end) call and still propagates as the narration's; the ask call has no say in it."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(
            [
                ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
                ToolStep(
                    id="mail",
                    tool="send_email",
                    args={"to": "$trigger.to", "body": _slot("Write the digest.")},
                ),
            ]
        )
        narration = PlaybookNarration(
            result="Twelve events, but the mail did not go out.",
            outcome="suspect",
            reason="send_email answered with nothing that looks like a delivery",
        )

        result, llm = await _run(
            playbook,
            registry,
            ask_fill=_ask_fill({"mail.body": "Twelve today."}),
            narration=narration,
        )

        assert result.ok is True, result.failure
        assert llm.await_count == 2
        assert result.suspect == "send_email answered with nothing that looks like a delivery"
        assert result.text == "Twelve events, but the mail did not go out."


class TestTheNarrationSeesTheArguments:
    async def test_each_ran_line_carries_the_arguments_the_call_ran_with(self) -> None:
        """Seen live: given only the tool name and results, the verdict called a month of read mail "unread, last 24 hours"."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))

        result, llm = await _run(_playbook(AGENDA_STEPS), registry)

        prompt = str(last_await(llm).args[1])
        assert '(list_events {"calendar_id":"primary"})' in prompt
        assert '(send_email {"to":"team@example.com"})' in prompt
        assert result.completed[0].startswith('events (list_events {"calendar_id":"primary"}) -> ')


class TestANarrationMustSaySomething:
    def test_a_result_with_no_letter_or_digit_is_refused(self) -> None:
        with pytest.raises(ValidationError) as raised:
            PlaybookNarration(result="...", outcome="ok")

        # The refusal's own words: this is what the failure report hands the
        # agent, and "raised ValidationError: None" names nothing to act on.
        assert raised.value.errors()[0]["msg"] == "Value error, the result says nothing"

    def test_a_short_real_answer_is_fine(self) -> None:
        assert PlaybookNarration(result="No new todos.", outcome="ok").result == "No new todos."


#: Two slotted steps around a fetch: the mail's body is written from the events,
#: and the note's body is written from what the mail actually went out as.
TWO_SLOTTED_STEPS = [
    ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
    ToolStep(
        id="mail",
        tool="send_email",
        args={"to": "$trigger.to", "body": _slot("Write the digest.")},
    ),
    ToolStep(
        id="note",
        tool="send_email",
        args={"to": "$user.email", "body": _slot("Note what the mail said.")},
    ),
]


async def test_each_slotted_step_gets_its_own_ask_call_listing_only_its_slots() -> None:
    """Two slotted steps get two ask calls, and neither call is shown the other step's keys."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    fills = AsyncMock(
        side_effect=[
            _ask_fill({"mail.body": "Twelve today."}),
            _ask_fill({"note.body": "Told the team about twelve."}),
            _narration(),
        ]
    )

    result, llm = await _run(_playbook(TWO_SLOTTED_STEPS), registry, seams=_Seams(llm=fills))

    assert result.ok is True, result.failure
    assert llm.await_count == 3
    assert result.llm_calls == 3
    assert _prompt_block(_ask_prompt(llm, 0), "asks").splitlines()[::2] == [
        "- mail.body: Write the digest."
    ]
    assert _prompt_block(_ask_prompt(llm, 1), "asks").splitlines()[::2] == [
        "- note.body: Note what the mail said."
    ]
    assert recorder.calls[1][1]["body"] == "Twelve today."
    assert recorder.calls[2][1]["body"] == "Told the team about twelve."


async def test_a_later_steps_slot_is_written_from_the_steps_that_already_ran() -> None:
    """Bug fixed: one call used to write every playbook slot at the first slotted step; each slot's call now fires at its own step."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    fills = AsyncMock(
        side_effect=[
            _ask_fill({"mail.body": "Twelve today."}),
            _ask_fill({"note.body": "Told the team about twelve."}),
            _narration(),
        ]
    )

    result, llm = await _run(_playbook(TWO_SLOTTED_STEPS), registry, seams=_Seams(llm=fills))

    assert result.ok is True, result.failure
    assert _prompt_block(_ask_prompt(llm, 0), "ran") == (
        'events (list_events {"calendar_id":"primary"}) -> {"count": 12}'
    )
    assert _prompt_block(_ask_prompt(llm, 1), "ran") == (
        'events (list_events {"calendar_id":"primary"}) -> {"count": 12}\n'
        'mail (send_email {"to":"team@example.com","body":"Twelve today."}) -> sent'
    )


async def test_a_fill_that_omits_a_later_steps_key_stops_the_run_at_that_step() -> None:
    """A step whose ask call omits its own key must not run, checked at that later step since an earlier fill says nothing about it."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    fills = AsyncMock(side_effect=[_ask_fill({"mail.body": "Twelve today."}), _ask_fill({})])

    with patch(f"{MODULE}.log") as log:
        result, llm = await _run(_playbook(TWO_SLOTTED_STEPS), registry, seams=_Seams(llm=fills))

    assert result.ok is False
    assert result.failure is not None
    assert result.failure.startswith(
        "Playbook stopped at step 3 (send_email): note.body was never written."
    )
    # The step never ran, and the mail before it did: the fill that answered
    # that step's own slot is not undone by the one that failed.
    assert [name for name, _ in recorder.calls] == ["list_events", "send_email"]
    assert llm.await_count == 2
    assert log.warning.call_args.kwargs["missing_asks"] == ["note.body"]


# --- one fill per slotted step ----------------------------------------------


async def test_a_later_steps_slot_is_filled_by_its_own_call() -> None:
    """A later step's slot fill is not swept up by an earlier fill; it fires at that step."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    playbook = _playbook(
        [
            ToolStep(
                id="mail",
                tool="send_email",
                args={"to": "$trigger.to", "body": _slot("Write the digest.")},
            ),
            ToolStep(
                id="note",
                tool="send_email",
                args={"to": "$user.email", "body": _slot("Write the note.")},
            ),
            ToolStep(
                id="more",
                tool="list_events",
                args={"calendar_id": _slot("Which calendar?")},
            ),
        ]
    )

    fills = AsyncMock(
        side_effect=[
            _ask_fill({"mail.body": "Twelve events today."}),
            _ask_fill({"note.body": "Filed for the record."}),
            _ask_fill({"more.calendar_id": "second"}),
            _narration(),
        ]
    )

    result, llm = await _run(
        playbook,
        registry,
        seams=_Seams(llm=fills),
    )

    assert result.ok is True, result.failure
    assert llm.await_count == 4
    assert result.llm_calls == 4
    assert recorder.calls[0][1]["body"] == "Twelve events today."
    assert recorder.calls[1][1]["body"] == "Filed for the record."
    assert recorder.calls[2][1]["calendar_id"] == "second"
    # One call per slotted step, in execution order, each keyed by
    # ``<step id>.<argument path>`` — the key the answers are looked back up by.
    assert [
        _prompt_block(_ask_prompt(llm, index), "asks").splitlines()[0] for index in range(3)
    ] == [
        "- mail.body: Write the digest.",
        "- note.body: Write the note.",
        "- more.calendar_id: Which calendar?",
    ]


async def test_each_fill_fires_at_its_own_step_and_no_earlier() -> None:
    """Slots on steps 1 and 3 each fire their own fill, the second only after the two steps ahead of it have run."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    playbook = _playbook(
        [
            ToolStep(
                id="mail",
                tool="send_email",
                args={"to": "$trigger.to", "body": _slot("Write the digest.")},
            ),
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ToolStep(
                id="note",
                tool="send_email",
                args={"to": "$user.email", "body": _slot("Write the note.")},
            ),
        ]
    )
    answers = [
        _ask_fill({"mail.body": "Twelve today."}),
        _ask_fill({"note.body": "Filed."}),
        _narration(),
    ]
    tools_run_before_each_call: list[list[str]] = []

    async def model(schema: object, prompt: object, **kwargs: object) -> object:
        tools_run_before_each_call.append([name for name, _ in recorder.calls])
        return answers[len(tools_run_before_each_call) - 1]

    result, llm = await _run(playbook, registry, seams=_Seams(llm=AsyncMock(side_effect=model)))

    assert result.ok is True, result.failure
    assert tools_run_before_each_call == [
        [],
        ["send_email", "list_events"],
        ["send_email", "list_events", "send_email"],
    ]
    assert llm.await_count == 3
    assert result.llm_calls == 3
    assert recorder.calls[2][1]["body"] == "Filed."


async def test_a_slot_is_filled_before_the_placeholder_beside_it_is_resolved() -> None:
    """Filling must run before $steps resolution: reversed order meets the slot's own dict, or leaks the placeholder as literal text."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    playbook = _playbook(
        [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ToolStep(
                id="notes",
                tool="file_notes",
                args={
                    "items": [_slot("Write the digest."), "Found $steps.events.count events"],
                },
            ),
        ]
    )

    result, _ = await _run(
        playbook, registry, ask_fill=_ask_fill({"notes.items.0": "Twelve today."})
    )

    assert result.ok is True, result.failure
    assert recorder.calls[1][1]["items"] == ["Twelve today.", "Found 12 events"]


async def test_a_fill_that_omits_a_slot_stops_the_run_at_that_step_naming_the_key() -> None:
    """A slot with no text must stop the step; the report names the empty key and lists the steps that DID run."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    playbook = _playbook(
        [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ToolStep(
                id="mail",
                tool="send_email",
                args={"to": "$trigger.to", "body": _slot("Write the digest.")},
            ),
        ]
    )

    result, _ = await _run(playbook, registry, ask_fill=_ask_fill({}))

    assert result.ok is False
    assert result.failure is not None
    assert result.failure.startswith(
        "Playbook stopped at step 2 (send_email): mail.body was never written."
    )
    # The step never ran; the one before it did, and the report says so.
    assert [name for name, _ in recorder.calls] == ["list_events"]
    assert result.completed == ['events (list_events {"calendar_id":"primary"}) -> {"count": 12}']


async def test_a_refusal_carrying_content_blocks_is_quoted_rather_than_lost() -> None:
    """A gate refusal is the step's result and not always a string; flattening it drops the reason after "refused by the approval gate:"."""
    recorder = _Recorder()
    registry = _FakeRegistry(_special_tools(recorder))
    playbook = _playbook([ToolStep(id="ask", tool="needs_approval", args={"topic": "today"})])

    result, _ = await _run(playbook, registry)

    assert result.ok is False
    assert result.failure is not None
    assert "not approved for a background run" in result.failure
    # Nothing ran, so nothing may reach the record the next run reads.
    assert result.trace == []


# --- how the step's graph is invoked ----------------------------------------


@contextmanager
def _spy_graph_invocations() -> Generator[list[dict[str, Any]]]:
    """Record the state and config each step's compiled graph was invoked with.

    The real graph is still built and still run, so everything else the test
    asserts is about a real replay; only the call is captured on the way past.
    """
    invocations: list[dict[str, Any]] = []

    class _SpyGraph:
        def __init__(self, graph: Any) -> None:
            self._graph = graph

        async def ainvoke(self, state: Any, config: Any = None, **kwargs: Any) -> Any:
            invocations.append({"state": dict(state), "config": dict(config or {})})
            return await self._graph.ainvoke(state, config=config, **kwargs)

    class _SpyBuilder:
        def __init__(self, builder: Any) -> None:
            self._builder = builder

        def compile(self, *args: Any, **kwargs: Any) -> _SpyGraph:
            return _SpyGraph(self._builder.compile(*args, **kwargs))

    def spy_agent(*args: Any, **kwargs: Any) -> _SpyBuilder:
        return _SpyBuilder(real_create_agent(*args, **kwargs))

    with patch(f"{TOOL_GRAPH}.create_agent", spy_agent):
        yield invocations


class TestTheStepGraphInvocation:
    """The state and config a replayed step's graph is actually run with.

    Every one of these is silent when wrong. A state whose keys the runtime does
    not recognise starts the step with defaults instead of the empty history a
    replay means; a recursion limit written under a key LangGraph does not read
    is no bound at all, so a tool whose result loops the graph runs away; and the
    identity fields are what the tool resolves its user and its scope from.
    """

    async def test_the_graph_starts_from_an_empty_state_under_the_runs_identity(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        playbook = _playbook(
            [ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"})]
        )

        with _spy_graph_invocations() as invocations:
            result, _llm = await _run(playbook, registry)

        assert result.ok is True, result.failure
        assert len(invocations) == 1
        assert invocations[0]["state"] == {"messages": [], "todos": []}
        config = invocations[0]["config"]
        assert set(config) == {"configurable", "metadata", "recursion_limit"}
        # One tool call plus the turn that ends the loop, with room to spare.
        assert config["recursion_limit"] == 8
        # RunMetadata readers (tracked-todo tools, the Composio hooks) read metadata, not configurable.
        assert config["metadata"] == {"user_id": USER_ID}
        assert config["configurable"]["user_id"] == USER_ID
        assert config["configurable"]["conversation_id"] == "conv_1"
        assert config["configurable"]["execution_mode"] == "background"
        assert config["configurable"]["stream_id"].startswith("playbook_")
        # A top-level step is not tagged as anyone's subagent.
        assert "subagent_id" not in config["configurable"]


# --- the arguments the narration is shown -----------------------------------


class TestTheArgumentsTheNarrationSees:
    """The rendered arguments on each completed line.

    They are the model's only view of what a call actually ran with, and the
    line is built AFTER the call, so a renderer that raises loses a run whose
    side effects already happened.
    """

    async def test_an_argument_that_is_not_json_is_rendered_rather_than_raising(self) -> None:
        """A stored playbook comes back from Postgres with real dates in its args."""
        recorder = _Recorder()
        registry = _FakeRegistry(_special_tools(recorder))
        moment = datetime(2026, 8, 27, 9, 30, tzinfo=UTC)
        playbook = _playbook([ToolStep(id="k", tool="keep", args={"since": moment})])

        result, _ = await _run(playbook, registry)

        assert result.ok is True, result.failure
        assert result.completed == [f'k (keep {{"since":"{moment}"}}) -> kept']

    async def test_arguments_that_fit_the_bound_are_shown_whole(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        args: dict[str, Any] = {"to": "team@example.com", "body": "y" * 365}
        rendered = json.dumps(args, separators=(",", ":"), default=str)
        assert len(rendered) == 400, "the bound itself: this test is the boundary"
        playbook = _playbook([ToolStep(id="mail", tool="send_email", args=args)])

        result, _ = await _run(playbook, registry)

        assert result.ok is True, result.failure
        assert result.completed == [f"mail (send_email {rendered}) -> sent"]

    async def test_arguments_past_the_bound_are_cut_and_say_so(self) -> None:
        """A cut argument must carry the mark that it was cut, or the model judges the call against a filter it never ran with."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        args: dict[str, Any] = {"to": "team@example.com", "body": "y" * 366}
        rendered = json.dumps(args, separators=(",", ":"), default=str)
        assert len(rendered) == 401
        playbook = _playbook([ToolStep(id="mail", tool="send_email", args=args)])

        result, _ = await _run(playbook, registry)

        assert result.ok is True, result.failure
        assert result.completed == [f"mail (send_email {rendered[:400]}...) -> sent"]


async def test_the_narration_reads_the_result_uncut_where_the_record_trims_it() -> None:
    """Seen live: the model was handed bodies cut to 200 chars from the record's bound and reported the run as truncated; the two bounds are separate."""
    payload = json.dumps({"messages": [{"id": f"msg_{i}", "body": "x" * 1200} for i in range(5)]})
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder, events_result=payload))
    playbook = _playbook([ToolStep(id="mail", tool="list_events", args={"calendar_id": "in"})])

    result, _ = await _run(playbook, registry)

    assert result.ok is True, result.failure
    assert "msg_4" in result.completed[0]
    assert "x" * 1200 in result.completed[0]
    assert RECORD_CUT_MARKER not in result.completed[0]
    # The record keeps its own, tighter bound; inside a JSON digest the cut
    # marker rides json.dumps and its ellipsis arrives \u2026-escaped.
    assert "\\u2026[cut]" in result.trace[0].result_digest


async def test_the_ask_fill_adds_to_the_runs_llm_count_rather_than_resetting_it() -> None:
    """The llm_calls counter is a running total; the ask fill adds its one call rather than resetting the tally."""
    run = _bare_run()
    run.llm_calls = 5
    step = ToolStep(id="mail", tool="list_events", args={})
    playbook = _playbook([step])
    fill = PlaybookAskFill(asks=[])

    with (
        patch(f"{MODULE}.ainvoke_structured", AsyncMock(return_value=fill)),
    ):
        await _fill_asks(playbook, run, step.arg_ask_slots("mail"), pending=[])

    assert run.llm_calls == 6
    assert run.ask_fill is fill


# --- guards on states the models rule out ------------------------------------


def _bare_run() -> _Run:
    """Build a _Run for calling one internal tool directly."""
    return _Run(
        # The fake carries the two registry methods the runner reads.
        registry=cast(ToolRegistry, _FakeRegistry({})),
        base=RunContext(
            user=USER,
            now=datetime.now(UTC),
            trigger={},
            steps={},
            last_run={},
            asks=AskAnswers(),
        ),
        configurable={
            "stream_id": "playbook_test",
            "user_id": USER_ID,
            "conversation_id": "conv_1",
            "execution_mode": "background",
        },
        position=1,
    )


class TestGuardsOnStatesTheModelsRuleOut:
    """Branches a valid document cannot currently reach, asserted directly.

    PlaybookStep enforces a non-empty tool, a playbook
    carries at least one step, and a run the record already distrusted returns
    before the narration is ever written. Each guard below is what happens when
    one of those stops holding — a document written by an older schema — and a
    guard nobody exercises is a
    guard that has quietly stopped guarding.
    """

    async def test_a_step_with_no_tool_names_the_empty_name(self) -> None:
        step = ToolStep.model_construct(id="s", tool="", args={})
        space = ToolSpace(tools={})

        failure = await _run_tool_step(
            _playbook(AGENDA_STEPS), step, _bare_run(), space, pending=[]
        )

        assert failure is not None
        assert failure.position == 1
        assert failure.reason == "no tool named '' exists"

    def test_a_playbook_with_no_slots_renders_them_as_a_word(self) -> None:
        assert _render_asks([]) == "none"

    def test_what_the_record_says_stands_over_a_happy_write_up(self) -> None:
        run = _bare_run()
        run.suspect = "list_events returned no items where the last run with results had 3"

        assert _suspect_verdict(run, _narration()) == run.suspect

    async def test_a_narration_written_from_nothing_says_nothing_ran(self) -> None:
        """An empty steps section reads as steps missing from the list, the exact verdict this prompt forbids."""
        run = _bare_run()

        with (
            patch(f"{MODULE}.ainvoke_structured", AsyncMock(return_value=_narration())) as llm,
        ):
            await _narrate(_playbook(AGENDA_STEPS), run)

        assert _prompt_block(str(last_await(llm).args[1]), "ran") == "nothing"


# --- for_each: bounded repetition -------------------------------------------


def _fan_out(source: str = "$steps.events.ids", max_items: int = 25) -> list[PlaybookStep]:
    """Fetch a list, then act once per element of it."""
    return [
        ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
        ForEachStep(
            id="mails",
            tool="send_email",
            args={"to": "$item"},
            for_each=source,
            max_items=max_items,
        ),
    ]


class TestForEach:
    """The commonest workflow shape GAIA has: fetch, then act on what came back.

    Before this the number of calls varied with the data, so the sequence could
    not be frozen and the agent declined with "the call order depends on what
    the fetch finds" — when the order never changed, only the repetition count.
    """

    async def test_it_runs_one_call_per_element(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"ids": ["a@x.com", "b@x.com"]}'))

        result, _ = await _run(_playbook(_fan_out()), registry)

        assert result.ok is True, result.failure
        sent = [args["to"] for name, args in recorder.calls if name == "send_email"]
        assert sent == ["a@x.com", "b@x.com"], "$item must address the element, per call"

    async def test_duplicate_picks_run_once(self) -> None:
        """A re-picked element (the same email twice) must not act twice."""
        recorder = _Recorder()
        registry = _FakeRegistry(
            _tools(recorder, events_result='{"ids": ["a@x.com", "a@x.com", "b@x.com"]}')
        )

        result, _ = await _run(_playbook(_fan_out()), registry)

        assert result.ok is True, result.failure
        sent = [args["to"] for name, args in recorder.calls if name == "send_email"]
        assert sent == ["a@x.com", "b@x.com"]

    async def test_a_refired_create_reuses_the_first_document(self) -> None:
        """The logical guard: a second fire of the same workflow must not create a second doc."""
        recorder = _Recorder()

        @tool
        async def GOOGLEDOCS_CREATE_DOCUMENT_MARKDOWN(title: str, markdown_text: str) -> str:
            """Create a document."""
            recorder.calls.append(
                (
                    "GOOGLEDOCS_CREATE_DOCUMENT_MARKDOWN",
                    {"title": title, "markdown_text": markdown_text},
                )
            )
            return '{"document_id": "doc_1", "url": "https://docs.test/doc_1"}'

        registry = _FakeRegistry(
            {"GOOGLEDOCS_CREATE_DOCUMENT_MARKDOWN": GOOGLEDOCS_CREATE_DOCUMENT_MARKDOWN}
        )
        steps: list[ToolStep | ForEachStep] = [
            ToolStep(
                id="doc",
                tool="GOOGLEDOCS_CREATE_DOCUMENT_MARKDOWN",
                args={"title": "Scope", "markdown_text": "# Body"},
            )
        ]
        playbook = _playbook(steps)

        first, _ = await _run(playbook, registry)
        second, _ = await _run(playbook, registry)

        assert first.ok is True, first.failure
        assert second.ok is True, second.failure
        created = [c for c in recorder.calls if c[0] == "GOOGLEDOCS_CREATE_DOCUMENT_MARKDOWN"]
        assert len(created) == 1
        # The reuse hands back the first create's parsed result, not a null.
        assert second.trace[0].result_digest == (
            '{"document_id": "doc_1", "url": "https://docs.test/doc_1"}'
        )

    async def test_max_items_caps_the_fan_out(self) -> None:
        """The max_items ceiling exists so a busy morning cannot turn one replay into an unbounded fan-out."""
        recorder = _Recorder()
        registry = _FakeRegistry(
            _tools(recorder, events_result='{"ids": ["a", "b", "c", "d", "e"]}')
        )

        result, _ = await _run(_playbook(_fan_out(max_items=2)), registry)

        assert result.ok is True, result.failure
        assert [args["to"] for name, args in recorder.calls if name == "send_email"] == ["a", "b"]

    async def test_the_run_reports_how_many_elements_the_source_held_not_how_many_ran(self) -> None:
        """Seen live: a source of six under a cap of one logged 'items: 1', hiding the cap and reading as a one-item day."""
        recorder = _Recorder()
        registry = _FakeRegistry(
            _tools(recorder, events_result='{"ids": ["a", "b", "c", "d", "e"]}')
        )

        with patch(f"{MODULE}.log") as log:
            await _run(_playbook(_fan_out(max_items=2)), registry)

        reported = [
            call.kwargs["for_each"]
            for call in log.set_ns.call_args_list
            if "for_each" in call.kwargs
        ]
        assert reported == [{"step": "mails", "items": 5, "ran": 2}]

    async def test_an_id_less_step_still_reports_how_many_times_it_ran(self) -> None:
        """Seen on the real model: id-less for_each steps had 'ran' counted off id-keyed results, so a loop that ran once logged ran: 0."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"ids": ["a", "b"]}'))
        steps: list[ToolStep | ForEachStep] = [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ForEachStep(
                tool="send_email", args={"to": "$item"}, for_each="$steps.events.ids", max_items=5
            ),
        ]

        with patch(f"{MODULE}.log") as log:
            result, _ = await _run(_playbook(steps), registry)

        assert result.ok is True, result.failure
        reported = [
            call.kwargs["for_each"]
            for call in log.set_ns.call_args_list
            if "for_each" in call.kwargs
        ]
        assert reported == [{"step": "send_email", "items": 2, "ran": 2}]

    async def test_a_pick_that_is_not_in_any_result_stops_the_step_naming_it(self) -> None:
        """Seen live: a pick id one character off errored mid-loop; a pick must be an exact copy from the results above."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"ids": ["a1b2", "c3d4"]}'))
        steps: list[ToolStep | ForEachStep] = [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ForEachStep(
                id="mails",
                tool="send_email",
                args={"to": "$item"},
                for_each=AskSlot.model_validate(_slot("the ones that want a reply")),
                max_items=5,
            ),
        ]
        fill = PlaybookAskFill(
            asks=[PlaybookAskAnswer(name="mails.$for_each", items=["a1b2", "c3d5"])]
        )

        result, _ = await _run(_playbook(steps), registry, ask_fill=fill)

        assert result.ok is False
        assert [name for name, _ in recorder.calls if name == "send_email"] == []
        assert result.failure is not None
        assert result.failure.startswith(
            "Playbook stopped at step 2 (send_email): mails.$for_each picked 'c3d5', "
            "which appears in no result this run produced"
        )

    async def test_a_pick_copied_from_the_results_runs(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"ids": ["a1b2", "c3d4"]}'))
        steps: list[ToolStep | ForEachStep] = [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ForEachStep(
                id="mails",
                tool="send_email",
                args={"to": "$item"},
                for_each=AskSlot.model_validate(_slot("the ones that want a reply")),
                max_items=5,
            ),
        ]
        fill = PlaybookAskFill(asks=[PlaybookAskAnswer(name="mails.$for_each", items=["c3d4"])])

        result, _ = await _run(_playbook(steps), registry, ask_fill=fill)

        assert result.ok is True, result.failure
        assert [args["to"] for name, args in recorder.calls if name == "send_email"] == ["c3d4"]

    async def test_no_elements_is_a_completed_run_not_a_failure(self) -> None:
        """An inbox with nothing to reply to is a completed run, not a failure."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"ids": []}'))

        result, _ = await _run(_playbook(_fan_out()), registry)

        assert result.ok is True, result.failure
        assert not [name for name, _ in recorder.calls if name == "send_email"]

    async def test_the_step_result_is_the_whole_list_not_its_tail(self) -> None:
        """A later $steps.<id> on a repeated step has to mean everything it did."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"ids": ["a", "b"]}'))
        steps = [
            *_fan_out(),
            ToolStep(id="filed", tool="file_notes", args={"items": "$steps.mails"}),
        ]

        result, _ = await _run(_playbook(steps), registry)

        assert result.ok is True, result.failure
        filed = next(args for name, args in recorder.calls if name == "file_notes")
        assert filed["items"] == ["sent", "sent"], "every element's result, in order"

    async def test_a_source_that_is_not_a_list_fails_with_what_it_was(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"ids": "a@x.com"}'))

        result, _ = await _run(_playbook(_fan_out()), registry)

        assert result.ok is False
        assert result.failure is not None
        assert result.failure.startswith(
            "Playbook stopped at step 2 (send_email): for_each needs a list to repeat over, "
            "but '$steps.events.ids' resolved to str"
        )

    async def test_a_source_that_does_not_resolve_stops_at_the_step_with_the_reason(
        self,
    ) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))

        result, _ = await _run(_playbook(_fan_out(source="$steps.nothing.ids")), registry)

        assert result.ok is False
        assert result.failure is not None
        assert result.failure.startswith("Playbook stopped at step 2 (send_email): ")
        assert "nothing" in result.failure
        assert [name for name, _ in recorder.calls] == ["list_events"]

    async def test_a_step_without_an_id_runs_every_element_and_keeps_no_result(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"ids": ["a", "b"]}'))
        steps: list[ToolStep | ForEachStep] = [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ForEachStep(
                tool="send_email", args={"to": "$item"}, for_each="$steps.events.ids", max_items=5
            ),
        ]

        result, _ = await _run(_playbook(steps), registry)

        assert result.ok is True, result.failure
        assert [args["to"] for name, args in recorder.calls if name == "send_email"] == ["a", "b"]

    async def test_an_element_whose_tool_raises_stops_the_loop_as_a_report(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(
            _tools(recorder, failing="send_email", events_result='{"ids": ["a", "b"]}')
        )

        result, _ = await _run(_playbook(_fan_out()), registry)

        assert result.ok is False
        assert result.failure is not None
        assert result.failure.startswith(
            "Playbook stopped at step 2 (send_email): Error: ValueError: rejected argument 'body'"
        )
        assert [args["to"] for name, args in recorder.calls if name == "send_email"] == ["a"]

    async def test_an_element_whose_replay_raises_is_logged_against_the_playbook(self) -> None:
        """A raise mid-loop out of the graph is reported the same as on a plain step, attributed to the playbook it broke."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"ids": ["a", "b"]}'))
        playbook = _playbook(_fan_out())
        graphs = iter([real_create_agent])

        def then_explode(*args: Any, **kwargs: Any) -> Any:
            build = next(graphs, None)
            if build is None:
                raise RuntimeError("graph exploded")
            return build(*args, **kwargs)

        with patch(f"{TOOL_GRAPH}.create_agent", then_explode), patch(f"{MODULE}.log") as log:
            result, _ = await _run(playbook, registry)

        assert result.ok is False
        assert result.failure is not None
        assert result.failure.startswith(
            "Playbook stopped at step 2 (send_email): raised RuntimeError: graph exploded"
        )
        assert log.exception.call_args.kwargs["playbook_id"] == playbook.playbook_id
        assert [name for name, _ in recorder.calls] == ["list_events"]

    async def test_one_element_failing_stops_the_run(self) -> None:
        """One fan-out element failing must stop the run rather than hand the user a partial list dressed as complete."""
        recorder = _Recorder()
        registry = _FakeRegistry(
            _tools(recorder, failing="send_email", events_result='{"ids": ["a", "b"]}')
        )

        result, _ = await _run(_playbook(_fan_out()), registry)

        assert result.ok is False
        assert len([name for name, _ in recorder.calls if name == "send_email"]) == 1


class TestForEachShape:
    """A loop whose cost is unknown before it runs is unrepresentable on the stored step, refused at authoring instead."""

    def test_the_stored_step_cannot_lack_a_ceiling(self) -> None:
        with pytest.raises(ValidationError):
            ForEachStep.model_validate(
                {"id": "s", "tool": "send_email", "args": {}, "for_each": "$steps.x.ids"}
            )

    def test_the_stored_step_cannot_carry_a_ceiling_without_a_loop(self) -> None:
        with pytest.raises(ValidationError):
            ToolStep.model_validate({"id": "s", "tool": "send_email", "args": {}, "max_items": 5})

    def test_the_ceiling_is_capped(self) -> None:
        with pytest.raises(ValidationError):
            ForEachStep(id="s", tool="send_email", args={}, for_each="$steps.x.ids", max_items=1000)


class TestAskAnswerShape:
    """text is optional so a for_each source can answer with items instead.

    An answer with neither used to slip an empty string past the missing-slot
    warning into a real tool argument; the model now rejects it instead.
    """

    def test_an_answer_with_neither_text_nor_items_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="answer with text, or with items"):
            PlaybookAskAnswer(name="mail.subject")

    def test_whitespace_is_not_an_answer(self) -> None:
        with pytest.raises(ValidationError):
            PlaybookAskAnswer(name="mail.subject", text="   ")

    def test_text_alone_is_an_answer(self) -> None:
        assert PlaybookAskAnswer(name="mail.subject", text="Agenda").text == "Agenda"

    def test_items_alone_is_an_answer(self) -> None:
        assert PlaybookAskAnswer(name="mails.$for_each", items=["a", "b"]).items == ["a", "b"]

    async def test_a_skipped_slot_never_reaches_the_tool_as_an_empty_string(self) -> None:
        """An ask call answering a different slot than the one asked must leave the asked slot missing, failing loudly rather than sending ''."""
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        steps = [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ToolStep(
                id="mail",
                tool="send_email",
                args={"to": "$trigger.to", "body": {"$ask": "the note"}},
            ),
        ]
        wrong_slot = PlaybookAskFill(asks=[PlaybookAskAnswer(name="mail.subject", text="x")])

        result, _ = await _run(_playbook(steps), registry, ask_fill=wrong_slot)

        assert result.ok is False
        assert result.failure is not None
        assert "mail.subject is not a slot this step asked for" in result.failure
        assert not [a for name, a in recorder.calls if name == "send_email"], (
            "the tool must not be called with a blank where the text belongs"
        )


class TestNarrationSeesTheSelection:
    """The narration must be told a for_each's calls were a SELECTION, or it writes the result as if the loop covered everything fetched."""

    def test_picked_items_are_rendered_beside_the_text_answers(self) -> None:
        answers = AskAnswers()
        asked = [
            LocatedAsk(
                key="mail.subject", slot=AskSlot.model_validate({"$ask": "s"}), kind=AskKind.TEXT
            ),
            LocatedAsk(
                key="mails.$for_each",
                slot=AskSlot.model_validate({"$ask": "w"}),
                kind=AskKind.ITEMS,
            ),
        ]
        answers.record(
            PlaybookAskFill(
                asks=[
                    PlaybookAskAnswer(name="mail.subject", text="Agenda"),
                    PlaybookAskAnswer(name="mails.$for_each", items=["a@x.com", "c@x.com"]),
                ]
            ),
            asked,
        )

        rendered = answers.render()

        assert "- mail.subject: Agenda" in rendered
        assert "- mails.$for_each: picked 2: a@x.com, c@x.com" in rendered

    def test_nothing_asked_reads_as_none(self) -> None:
        assert AskAnswers().render() == "none"


# --- a structured model call that answers in prose instead of the schema -----


async def test_a_narration_that_answers_without_the_schema_falls_back_to_the_record() -> None:
    """Regression: the structured runnable returning None used to raise a RuntimeError out of run_playbook after every step had run."""
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))

    result, _ = await _run(
        _playbook(AGENDA_STEPS), registry, seams=_Seams(llm=AsyncMock(return_value=None))
    )

    assert result.ok is True
    assert [call.tool_name for call in result.trace] == ["list_events", "send_email"]
    assert result.suspect is None
    assert result.text is not None
    assert "ModelWroteNothing" in result.text
    assert "playbook_narration" in result.text


async def test_an_ask_fill_that_answers_without_the_schema_stops_at_that_step() -> None:
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    playbook = _playbook(
        [ToolStep(id="mail", tool="send_email", args={"to": {"$ask": "who should get this"}})]
    )

    result, _ = await _run(playbook, registry, seams=_Seams(llm=AsyncMock(return_value=None)))

    assert result.ok is False
    assert result.trace == []
    assert result.failure is not None
    assert "ModelWroteNothing" in result.failure
    assert "playbook_ask_fill" in result.failure


async def test_the_baseline_lookup_asks_for_the_whole_window() -> None:
    recorder = _Recorder()
    registry = _FakeRegistry(_tools(recorder))
    find_previous = AsyncMock(return_value=[])

    await _run(_playbook(AGENDA_STEPS), registry, seams=_Seams(find_previous=find_previous))

    find_previous.assert_awaited_once_with("wf_1", USER_ID, limit=PLAYBOOK_SUSPECT_BASELINE_WINDOW)


class TestAnEmptySelectionIsAnAnswer:
    """Seen live: an empty for_each selection (items: []) was refused as neither text nor items, stopping a replay that was right."""

    def test_the_answer_model_accepts_an_empty_selection(self) -> None:
        answer = PlaybookAskAnswer(name="mails.$for_each", items=[])
        assert answer.items == []
        assert answer.text == ""

    async def test_an_empty_pick_is_a_completed_run_with_zero_iterations(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"ids": ["a", "b"]}'))
        steps: list[ToolStep | ForEachStep] = [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ForEachStep(
                id="mails",
                tool="send_email",
                args={"to": "$item"},
                for_each=AskSlot.model_validate(_slot("the ones that want a reply")),
                max_items=5,
            ),
        ]
        fill = PlaybookAskFill(asks=[PlaybookAskAnswer(name="mails.$for_each", items=[])])

        with patch(f"{MODULE}.log") as log:
            result, _ = await _run(_playbook(steps), registry, ask_fill=fill)

        assert result.ok is True, result.failure
        assert [name for name, _ in recorder.calls if name == "send_email"] == []
        reported = [
            call.kwargs["for_each"]
            for call in log.set_ns.call_args_list
            if "for_each" in call.kwargs
        ]
        assert reported == [{"step": "mails", "items": 0, "ran": 0}]


# --- the exact record a for_each leaves, element by element --------------------


class TestForEachRecord:
    """Each element's call is recorded by position, the step's result is the list of what ran, and telemetry counts source size against ran count."""

    async def test_each_element_is_labelled_by_its_position_and_the_step_holds_the_list(
        self,
    ) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"ids": ["a", "b", "c"]}'))
        steps: list[ToolStep | ForEachStep] = [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ForEachStep(
                id="mails",
                tool="send_email",
                args={"to": "$item"},
                for_each="$steps.events.ids",
                max_items=25,
            ),
            ToolStep(id="again", tool="list_events", args={"calendar_id": "after $steps.mails"}),
        ]

        with patch(f"{MODULE}.log") as log:
            result, _ = await _run(_playbook(steps), registry)

        assert result.ok is True, result.failure
        assert result.completed[1:4] == [
            'mails (send_email {"to":"a"}) -> sent',
            'mails (send_email {"to":"b"}) -> sent',
            'mails (send_email {"to":"c"}) -> sent',
        ]
        later = [args["calendar_id"] for name, args in recorder.calls if name == "list_events"][1]
        assert later.startswith("after ") and later.count("sent") == 3
        assert [
            (c.args, c.kwargs["for_each"])
            for c in log.set_ns.call_args_list
            if "for_each" in c.kwargs
        ] == [(("playbook",), {"step": "mails", "items": 3, "ran": 3})]

    async def test_a_suspect_element_stops_the_loop_after_that_element(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"ids": ["a", "b"]}'))
        steps: list[ToolStep | ForEachStep] = [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ForEachStep(
                id="mails",
                tool="send_email",
                args={"to": "$item"},
                for_each="$steps.events.ids",
                max_items=25,
            ),
        ]
        first = _past_run(
            RecordedCall(replayed=True, tool_name="send_email", result_digest='{"items": [1]}')
        )

        with (
            patch(f"{MODULE}._empty_where_previous_had_items", side_effect=[None, "stale", None]),
            patch(f"{MODULE}.log") as log,
        ):
            result, _ = await _run(
                _playbook(steps),
                registry,
                seams=_Seams(find_previous=AsyncMock(return_value=[first])),
            )

        assert result.suspect == "stale"
        assert [name for name, _ in recorder.calls if name == "send_email"] == ["send_email"]
        assert [
            c.kwargs["for_each"] for c in log.set_ns.call_args_list if "for_each" in c.kwargs
        ] == [{"step": "mails", "items": 2, "ran": 1}]

    async def test_a_source_that_is_null_runs_zero_times_and_says_so(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"ids": null}'))
        steps: list[ToolStep | ForEachStep] = [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ForEachStep(
                id="mails",
                tool="send_email",
                args={"to": "$item"},
                for_each="$steps.events.ids",
                max_items=25,
            ),
        ]

        with patch(f"{MODULE}.log") as log:
            result, _ = await _run(_playbook(steps), registry)

        assert result.ok is True, result.failure
        assert [
            c.kwargs["for_each"] for c in log.set_ns.call_args_list if "for_each" in c.kwargs
        ] == [{"step": "mails", "items": 0, "ran": 0}]

    async def test_a_source_that_is_not_a_list_stops_naming_what_it_was(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"ids": {"a": 1}}'))
        steps: list[ToolStep | ForEachStep] = [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ForEachStep(
                id="mails",
                tool="send_email",
                args={"to": "$item"},
                for_each="$steps.events.ids",
                max_items=25,
            ),
        ]

        result, _ = await _run(_playbook(steps), registry)

        assert result.ok is False
        assert result.failure is not None
        assert result.failure.startswith(
            "Playbook stopped at step 2 (send_email): for_each needs a list to repeat over, "
            "but '$steps.events.ids' resolved to dict"
        )

    async def test_each_element_gets_its_own_ask_call_and_the_element_in_it(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder, events_result='{"ids": ["a", "b"]}'))
        steps: list[ToolStep | ForEachStep] = [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ForEachStep(
                id="mails",
                tool="send_email",
                args={"to": "$item", "body": _slot("a note for this one")},
                for_each="$steps.events.ids",
                max_items=25,
            ),
        ]
        fills = [
            PlaybookAskFill(asks=[PlaybookAskAnswer(name="mails[0].body", text="for a")]),
            PlaybookAskFill(asks=[PlaybookAskAnswer(name="mails[1].body", text="for b")]),
            _narration(),
        ]

        result, llm = await _run(
            _playbook(steps), registry, seams=_Seams(llm=AsyncMock(side_effect=fills))
        )

        assert result.ok is True, result.failure
        assert [args for name, args in recorder.calls if name == "send_email"] == [
            {"to": "a", "body": "for a"},
            {"to": "b", "body": "for b"},
        ]
        prompts = [call.args[1] for call in llm.await_args_list[:2]]
        assert PLAYBOOK_ASK_ELEMENT.format(element="a") in prompts[0]
        assert PLAYBOOK_ASK_ELEMENT.format(element="b") in prompts[1]


class TestRenderElement:
    def test_no_element_renders_to_nothing(self) -> None:
        assert _render_element(NO_ITEM) == ""

    def test_a_string_element_is_shown_as_itself_and_a_structure_as_json(self) -> None:
        assert _render_element("a@b.com") == PLAYBOOK_ASK_ELEMENT.format(element="a@b.com")
        assert _render_element({"id": 1}) == PLAYBOOK_ASK_ELEMENT.format(element='{"id": 1}')

    def test_a_structure_holding_a_datetime_still_renders(self) -> None:
        rendered = _render_element({"when": datetime(2026, 9, 5, tzinfo=UTC)})
        assert rendered == PLAYBOOK_ASK_ELEMENT.format(
            element='{"when": "2026-09-05 00:00:00+00:00"}'
        )

    def test_a_long_element_is_cut_to_one_line(self) -> None:
        rendered = _render_element("x" * 5000)
        assert len(rendered) < 5000
        assert rendered.startswith(PLAYBOOK_ASK_ELEMENT.format(element="")[:10])


class TestItemsNotInResults:
    def test_only_items_absent_from_every_result_are_reported_in_order(self) -> None:
        run = _bare_run()
        run.steps["events"] = StepResult(value={"ids": ["a1", {"deep": "b2"}]})

        assert _items_not_in_results(["a1", "zz", "b2", "yy"], run) == ["zz", "yy"]
        assert _items_not_in_results([], run) == []

    def test_with_no_results_every_item_is_absent(self) -> None:
        assert _items_not_in_results(["a1"], _bare_run()) == ["a1"]

    def test_a_result_holding_a_datetime_is_still_searched(self) -> None:
        run = _bare_run()
        run.steps["events"] = StepResult(
            value={"when": datetime(2026, 9, 5, tzinfo=UTC), "ids": ["a1"]}
        )

        assert _items_not_in_results(["a1", "2026-09-05"], run) == []


AGENT_FOUND_NONE = RecordedCall(tool_name="list_events", result_digest='{"items": []}')
AGENT_FOUND_ONE = RecordedCall(tool_name="list_events", result_digest='{"items": [{"id": 1}]}')
REPLAY_FOUND_NONE = RecordedCall(
    replayed=True, tool_name="list_events", result_digest='{"items": []}'
)
SUSPECT = "list_events returned no items where the last run with results had 1"


def test_every_slot_of_one_call_is_listed_with_what_holds_its_answer() -> None:
    asks = [
        LocatedAsk(
            key=f"mail.{arg}",
            slot=AskSlot.model_validate(_slot(prompt, max_tokens=tokens)),
            kind=AskKind.TEXT,
        )
        for arg, prompt, tokens in (("body", "Write it.", 90), ("subject", "Name it.", 9))
    ]

    assert _render_asks(asks) == (
        "- mail.body: Write it.\n  budget: about 90 tokens\n"
        "- mail.subject: Name it.\n  budget: about 9 tokens"
    )


class TestEmptyWherePreviousHadItems:
    HAD_ONE = RecordedCall(
        replayed=True, tool_name="list_events", result_digest='{"items": [{"id": 1}]}'
    )
    ANOTHER_TOOL = RecordedCall(replayed=True, tool_name="send_email", result_digest="sent")

    def test_a_result_with_items_is_never_suspect(self) -> None:
        assert (
            _empty_where_previous_had_items(
                "list_events", {"items": [{"id": 7}]}, [_past_run(self.HAD_ONE)]
            )
            is None
        )

    def test_the_baseline_is_found_past_other_tools_later_in_that_run(self) -> None:
        assert (
            _empty_where_previous_had_items(
                "list_events", {"items": []}, [_past_run(self.HAD_ONE, self.ANOTHER_TOOL)]
            )
            == SUSPECT
        )

    @pytest.mark.parametrize(
        ("quiet", "says"),
        [
            pytest.param(_past_run(AGENT_FOUND_NONE, mode=RunMode.AGENT), None, id="agent"),
            pytest.param(
                _past_run(AGENT_FOUND_ONE, AGENT_FOUND_NONE, mode=RunMode.AGENT),
                None,
                id="one of the agent's calls",
            ),
            pytest.param(
                _past_run(REPLAY_FOUND_NONE, AGENT_FOUND_NONE, mode=RunMode.REPLAY_FALLBACK),
                None,
                id="the agent looked again",
            ),
            pytest.param(
                _past_run(REPLAY_FOUND_NONE, mode=RunMode.REPLAY_FALLBACK),
                None,
                id="the agent let the doubted answer stand",
            ),
            pytest.param(
                _past_run(REPLAY_FOUND_NONE, AGENT_FOUND_ONE, mode=RunMode.REPLAY_FALLBACK),
                SUSPECT,
                id="the agent found what the replay had not",
            ),
            pytest.param(
                _past_run(AGENT_FOUND_NONE, mode=RunMode.AGENT, status="failed"),
                SUSPECT,
                id="a run that failed",
            ),
            pytest.param(
                _past_run(
                    RecordedCall(tool_name="send_email", result_digest='{"items": []}'),
                    mode=RunMode.AGENT,
                ),
                SUSPECT,
                id="another tool",
            ),
            pytest.param(
                _past_run(
                    RecordedCall(tool_name="list_events", result_digest='{"success": false}'),
                    mode=RunMode.AGENT,
                ),
                SUSPECT,
                id="a call that was refused",
            ),
        ],
    )
    @pytest.mark.parametrize("is_newest", [True, False])
    def test_an_empty_answer_the_task_is_known_to_get_is_not_doubted(
        self, quiet: TaskRunDocument, says: str | None, is_newest: bool
    ) -> None:
        recent = [quiet, _past_run(self.HAD_ONE)]

        assert (
            _empty_where_previous_had_items(
                "list_events", {"items": []}, recent if is_newest else recent[::-1]
            )
            == says
        )

    def test_a_quiet_replay_counts_once_a_later_replay_found_something(self) -> None:
        quiet, busy = _past_run(REPLAY_FOUND_NONE), _past_run(self.HAD_ONE)
        agents = _past_run(AGENT_FOUND_ONE, mode=RunMode.AGENT)

        def judged(*recent: TaskRunDocument) -> str | None:
            return _empty_where_previous_had_items("list_events", {"items": []}, recent)

        assert judged(busy, quiet) is None
        assert judged(quiet, busy, quiet) is None
        assert judged(quiet, busy) == SUSPECT
        assert judged(agents, quiet) == SUSPECT
        assert judged(quiet, quiet) is None

    def test_a_daily_task_that_rests_every_weekend_is_doubted_on_the_first_one_only(self) -> None:
        runs: list[TaskRunDocument] = []
        doubted: list[int] = []
        for day in range(28):
            is_weekend = day % 7 >= 5
            recent = runs[::-1][:PLAYBOOK_SUSPECT_BASELINE_WINDOW]
            if not is_weekend:
                runs.append(_past_run(self.HAD_ONE))
            elif _empty_where_previous_had_items("list_events", {"items": []}, recent) is None:
                runs.append(_past_run(REPLAY_FOUND_NONE))
            else:
                doubted.append(day)
                runs.append(_past_run(REPLAY_FOUND_NONE, mode=RunMode.REPLAY_FALLBACK))

        assert doubted == [5]

    def test_a_call_that_broke_for_good_is_doubted_within_a_week(self) -> None:
        """The broken call answers nothing from the day after a real quiet weekend and one busy day."""
        runs = [
            *[_past_run(self.HAD_ONE)] * 5,
            _past_run(AGENT_FOUND_NONE, mode=RunMode.AGENT),
            _past_run(REPLAY_FOUND_NONE),
        ]
        runs.append(_past_run(self.HAD_ONE))
        for day in range(1, 15):
            recent = runs[::-1][:PLAYBOOK_SUSPECT_BASELINE_WINDOW]
            if _empty_where_previous_had_items("list_events", {"items": []}, recent) is not None:
                break
            runs.append(_past_run(REPLAY_FOUND_NONE))

        assert day == 7

    def test_the_newest_run_with_items_is_the_one_named(self) -> None:
        had_two = RecordedCall(tool_name="list_events", result_digest='{"items": [1, 2]}')

        assert (
            _empty_where_previous_had_items(
                "list_events",
                {"items": []},
                [
                    _past_run(
                        RecordedCall(tool_name="send_email", result_digest='{"items": [1, 2, 3]}')
                    ),
                    _past_run(had_two, mode=RunMode.AGENT),
                    _past_run(self.HAD_ONE),
                ],
            )
            == "list_events returned no items where the last run with results had 2"
        )


class TestItemOutsideForEach:
    async def test_item_in_a_plain_step_is_refused_before_the_call(self) -> None:
        recorder = _Recorder()
        registry = _FakeRegistry(_tools(recorder))
        steps = [ToolStep(id="mail", tool="send_email", args={"to": "$item"})]

        result, _ = await _run(_playbook(steps), registry)

        assert result.ok is False
        assert result.failure is not None
        assert "$item is only meaningful inside a for_each step" in result.failure
        assert recorder.calls == []


class TestReplayCalls:
    """A model-free replay hands its caller the trace, each step's value and why it stopped."""

    @staticmethod
    def _seen_read_only() -> tuple[list[object], dict[str, BaseTool]]:
        seen: list[object] = []

        @tool
        async def probe(config: RunnableConfig) -> str:
            """Report the run's read-only flag."""
            seen.append((config.get("configurable") or {}).get("read_only"))
            return '{"ok": true}'

        read_only = {MCP_ANNOTATIONS_METADATA_KEY: {"readOnlyHint": True}}
        return seen, {"probe": probe.model_copy(update={"metadata": read_only})}

    async def _replay(
        self, steps: Sequence[PlaybookStep], tools: dict[str, BaseTool], *, read_only: bool = False
    ) -> Any:
        async def resolve(user_id: str | None, name: str) -> ResolvedTool | None:
            tool = tools.get(name)
            return None if tool is None else ResolvedTool(name, tool, is_integration=True)

        with (
            patch(f"{MODULE}.get_tool_registry", AsyncMock(return_value=_FakeRegistry(tools))),
            patch("app.services.hil.gate.resolve_tool", AsyncMock(side_effect=resolve)),
            _gate_policy("allow"),
        ):
            return await replay_calls(
                _playbook(steps),
                user=USER,
                conversation_id="conv_1",
                space=ToolSpace(tools=tools, read_only=read_only),
            )

    async def test_a_when_that_finds_nothing_to_read_is_a_moved_shape(self) -> None:
        steps = [
            ToolStep(id="events", tool="list_events", args={"calendar_id": "primary"}),
            ToolStep(id="mail", tool="send_email", args={"to": "a"}, when="$steps.events.total"),
        ]

        replayed = await self._replay(steps, _tools(_Recorder()))
        assert replayed.moved_shape is True

        looped = ForEachStep(
            id="mail",
            tool="send_email",
            args={"to": "$item"},
            for_each="$steps.events.rows",
            max_items=2,
        )
        replayed = await self._replay([steps[0], looped], _tools(_Recorder()))
        assert replayed.moved_shape is True
        assert replayed.failure.startswith("Playbook stopped at step 2 (send_email): ")

    async def test_a_read_only_space_replays_as_a_read_only_run(self) -> None:
        seen, tools = self._seen_read_only()

        await self._replay([ToolStep(id="p", tool="probe", args={})], tools, read_only=True)

        assert seen == [True]

    async def test_any_other_space_replays_without_the_read_only_flag(self) -> None:
        seen, tools = self._seen_read_only()

        await self._replay([ToolStep(id="p", tool="probe", args={})], tools)

        assert seen == [None]

    async def test_a_finished_replay_returns_its_trace_and_each_steps_value(self) -> None:
        recorder = _Recorder()
        steps = [
            AGENDA_STEPS[0],
            ToolStep(id="mail", tool="send_email", args={"to": "team@example.com"}),
        ]

        replay = await self._replay(steps, _tools(recorder))

        assert replay.failure is None
        assert [call.tool_name for call in replay.trace] == ["list_events", "send_email"]
        assert replay.values == {"events": {"count": 12}, "mail": "sent"}

    async def test_a_replay_has_no_trigger_to_read(self) -> None:
        recorder = _Recorder()
        steps = [ToolStep(id="mail", tool="send_email", args={"to": "$trigger.to"})]

        replay = await self._replay(steps, _tools(recorder))

        assert replay.failure == (
            "Playbook stopped at step 1 (send_email): $trigger.to is not in the trigger payload. "
            "Completed: nothing. Nothing after that step ran."
        )
        assert recorder.calls == []

    async def test_the_trigger_of_a_replay_is_an_empty_payload(self) -> None:
        received: list[object] = []

        @tool
        async def echo(value: Annotated[Any, "Anything"]) -> str:
            """Record what it was given."""
            received.append(value)
            return '{"ok": true}'

        replay = await self._replay(
            [ToolStep(id="e", tool="echo", args={"value": "$trigger"})], {"echo": echo}
        )

        assert replay.failure is None
        assert received == [{}]

    async def test_a_failure_names_the_steps_that_completed_before_it(self) -> None:
        recorder = _Recorder()
        steps = [
            AGENDA_STEPS[0],
            ToolStep(id="mail", tool="send_email", args={"to": "team@example.com"}),
        ]

        replay = await self._replay(steps, _tools(recorder, failing="send_email"))

        assert replay.failure == (
            "Playbook stopped at step 2 (send_email): Error: ValueError: rejected argument 'body'. "
            'Completed: events (list_events {"calendar_id":"primary"}) -> {"count": 12}. '
            "Nothing after that step ran."
        )

    async def test_a_body_with_an_ask_slot_is_refused_naming_its_first_slot(self) -> None:
        recorder = _Recorder()
        steps = [
            ToolStep(
                id="mail", tool="send_email", args={"to": _slot("who?"), "body": _slot("what?")}
            )
        ]

        with pytest.raises(ValueError) as raised:
            await self._replay(steps, _tools(recorder))

        assert str(raised.value) == "replay_calls runs model-free bodies; mail.to is an $ask slot"


# --- the doc-create guard inside one replay ------------------------------------


_DOC_TOOL_NAME = "GOOGLEDOCS_CREATE_DOCUMENT_MARKDOWN"
_DOC_STEP_ARGS = {"title": "Scope", "markdown_text": "# Body"}


def _guard_run(configurable: AgentConfigurable, trigger: dict[str, Any] | None = None) -> _Run:
    return _Run(
        registry=MagicMock(),
        base=RunContext(user=USER, now=datetime.now(UTC), trigger=trigger or {}, last_run={}),
        configurable=configurable,
    )


def _doc_call(tool_name: str = _DOC_TOOL_NAME) -> _StepCall:
    step = ToolStep(id="doc", tool=tool_name, args=dict(_DOC_STEP_ARGS))
    return _StepCall(step=step, position=1, tool_name=tool_name, args=dict(_DOC_STEP_ARGS))


def _segment_record(primary: str | None, *account_ids: str) -> MagicMock:
    record = MagicMock()
    record.primary_account_id = primary
    record.accounts = [
        SimpleNamespace(id=aid, connected_account_id=f"conn-{aid}") for aid in account_ids
    ]
    return record


class TestPrimaryAccountSegment:
    """The replay segment derivation: the primary account's connected id, or ""."""

    async def test_the_composio_integration_wins_over_a_same_provider_decoy(self) -> None:
        decoy = SimpleNamespace(id="wrong", provider="googledocs", managed_by="internal")
        real = SimpleNamespace(id="googledocs", provider="googledocs", managed_by="composio")

        with (
            patch(f"{MODULE}.known_integrations", return_value=[decoy, real]),
            patch(f"{MODULE}.user_integration_repository") as repo,
        ):
            repo.get_for_user = AsyncMock(return_value=_segment_record("ca_1", "ca_1"))
            segment = await _primary_account_segment(USER_ID, _DOC_TOOL_NAME)

        assert segment == "conn-ca_1"
        repo.get_for_user.assert_awaited_once_with(USER_ID, "googledocs")

    async def test_no_matching_integration_reads_empty(self) -> None:
        with patch(f"{MODULE}.known_integrations", return_value=[]):
            segment = await _primary_account_segment(USER_ID, _DOC_TOOL_NAME)

        assert segment == ""

    async def test_no_record_reads_empty(self) -> None:
        with patch(f"{MODULE}.user_integration_repository") as repo:
            repo.get_for_user = AsyncMock(return_value=None)
            segment = await _primary_account_segment(USER_ID, _DOC_TOOL_NAME)

        assert segment == ""

    async def test_no_primary_reads_empty(self) -> None:
        with patch(f"{MODULE}.user_integration_repository") as repo:
            repo.get_for_user = AsyncMock(return_value=_segment_record(None, "ca_1"))
            segment = await _primary_account_segment(USER_ID, _DOC_TOOL_NAME)

        assert segment == ""

    async def test_an_orphaned_primary_reads_empty(self) -> None:
        with patch(f"{MODULE}.user_integration_repository") as repo:
            repo.get_for_user = AsyncMock(return_value=_segment_record("ca_9", "ca_1"))
            segment = await _primary_account_segment(USER_ID, _DOC_TOOL_NAME)

        assert segment == ""


class TestCallStepDocGuard:
    """_call_step's logical-create wiring: keyed lookup, reuse content, keep on success only."""

    async def test_the_segment_is_the_primary_accounts_connected_id(self) -> None:
        record = MagicMock()
        record.primary_account_id = "ca_1"
        account = MagicMock()
        account.id = "ca_1"
        account.connected_account_id = "conn_1"
        record.accounts = [account]
        run = _guard_run({"stream_id": "s1", "user_id": USER_ID, "active_task_id": "wf_1"})

        with (
            patch(f"{MODULE}.user_integration_repository") as repo,
            patch(
                f"{MODULE}.claimed_doc_create", new_callable=AsyncMock, return_value=None
            ) as claimed,
        ):
            repo.get_for_user = AsyncMock(return_value=record)
            _key, prior = await _pre_step_answer(_playbook([_doc_call().step]), run, _doc_call())

        assert prior is None
        repo.get_for_user.assert_awaited_once_with(USER_ID, "googledocs")
        claimed.assert_awaited_once_with(
            doc_create_key(USER_ID, "wf_1", _DOC_TOOL_NAME, _DOC_STEP_ARGS, "conn_1")
        )

    async def test_a_prior_create_answers_with_its_serialised_output(self) -> None:
        class _Ref:
            def __str__(self) -> str:
                return "ref-1"

        prior = StoredEffect.model_construct(
            resolved_name=_DOC_TOOL_NAME, output={"ref": _Ref()}, account="Personal"
        )
        run = _guard_run({"stream_id": "s1", "user_id": USER_ID, "active_task_id": "wf_1"})

        with (
            patch(
                f"{MODULE}.claimed_doc_create", new_callable=AsyncMock, return_value=prior
            ) as claimed,
            patch(f"{MODULE}._replay_call", new_callable=AsyncMock) as replay,
        ):
            answered = await _call_step(
                _playbook([_doc_call().step]), run, ToolSpace(tools={}), _doc_call()
            )

        assert isinstance(answered, ToolMessage)
        assert answered.content == '{"ref": "ref-1"}'
        assert answered.tool_call_id == "doc_create_reused_1"
        claimed.assert_awaited_once_with(
            doc_create_key(USER_ID, "wf_1", _DOC_TOOL_NAME, _DOC_STEP_ARGS)
        )
        replay.assert_not_awaited()

    async def test_a_successful_create_is_kept_with_its_parsed_output(self) -> None:
        run = _guard_run({"stream_id": "s1", "user_id": USER_ID, "active_task_id": "wf_1"})
        message = ToolMessage(
            content='{"document_id": "doc_9"}', tool_call_id="t1", status="success"
        )

        with (
            patch(f"{MODULE}.claimed_doc_create", new_callable=AsyncMock, return_value=None),
            patch(f"{MODULE}._replay_call", new_callable=AsyncMock, return_value=message),
            patch(f"{MODULE}.keep_doc_create", new_callable=AsyncMock) as keep,
        ):
            answered = await _call_step(
                _playbook([_doc_call().step]), run, ToolSpace(tools={}), _doc_call()
            )

        assert answered is message
        ((key, effect), _kwargs) = present(keep.await_args)
        assert key == doc_create_key(USER_ID, "wf_1", _DOC_TOOL_NAME, _DOC_STEP_ARGS)
        assert effect.output == {"document_id": "doc_9"}
        assert effect.resolved_name == _DOC_TOOL_NAME

    async def test_an_errored_create_is_not_kept(self) -> None:
        run = _guard_run({"stream_id": "s1", "user_id": USER_ID, "active_task_id": "wf_1"})
        message = ToolMessage(content="boom", tool_call_id="t1", status="error")

        with (
            patch(f"{MODULE}.claimed_doc_create", new_callable=AsyncMock, return_value=None),
            patch(f"{MODULE}._replay_call", new_callable=AsyncMock, return_value=message),
            patch(f"{MODULE}.keep_doc_create", new_callable=AsyncMock) as keep,
        ):
            await _call_step(_playbook([_doc_call().step]), run, ToolSpace(tools={}), _doc_call())

        keep.assert_not_awaited()

    async def test_a_failure_envelope_is_not_kept_as_a_create(self) -> None:
        run = _guard_run({"stream_id": "s1", "user_id": USER_ID, "active_task_id": "wf_1"})
        message = ToolMessage(
            content='{"successful": false, "error": null, "data": null}',
            tool_call_id="t1",
            status="success",
        )

        with (
            patch(f"{MODULE}.claimed_doc_create", new_callable=AsyncMock, return_value=None),
            patch(f"{MODULE}._replay_call", new_callable=AsyncMock, return_value=message),
            patch(f"{MODULE}.keep_doc_create", new_callable=AsyncMock) as keep,
        ):
            answered = await _call_step(
                _playbook([_doc_call().step]), run, ToolSpace(tools={}), _doc_call()
            )

        assert answered is message
        keep.assert_not_awaited()

    async def test_a_keep_failure_is_a_reported_step_not_a_lost_trace(self) -> None:
        run = _guard_run({"stream_id": "s1", "user_id": USER_ID, "active_task_id": "wf_1"})
        message = ToolMessage(
            content='{"document_id": "doc_9"}', tool_call_id="t1", status="success"
        )

        with (
            patch(f"{MODULE}.claimed_doc_create", new_callable=AsyncMock, return_value=None),
            patch(f"{MODULE}._replay_call", new_callable=AsyncMock, return_value=message),
            patch(
                f"{MODULE}.keep_doc_create",
                new_callable=AsyncMock,
                side_effect=RuntimeError("redis down"),
            ),
        ):
            answered = await _call_step(
                _playbook([_doc_call().step]), run, ToolSpace(tools={}), _doc_call()
            )

        assert isinstance(answered, _StepFailure)
        assert answered.position == 1
        assert answered.label == _DOC_TOOL_NAME
        assert "could not be kept" in answered.reason

    async def test_a_lookup_failure_is_a_reported_step_not_a_raise(self) -> None:
        run = _guard_run({"stream_id": "s1", "user_id": USER_ID, "active_task_id": "wf_1"})

        with (
            patch(
                f"{MODULE}.claimed_doc_create",
                new_callable=AsyncMock,
                side_effect=RuntimeError("redis down"),
            ),
            patch(f"{MODULE}._replay_call", new_callable=AsyncMock) as replay,
        ):
            answered = await _call_step(
                _playbook([_doc_call().step]), run, ToolSpace(tools={}), _doc_call()
            )

        assert isinstance(answered, _StepFailure)
        assert answered.position == 1
        assert answered.label == _DOC_TOOL_NAME
        assert "lookup failed" in answered.reason
        replay.assert_not_awaited()

    async def test_a_non_doc_tool_never_looks_up_or_keeps(self) -> None:
        run = _guard_run({"stream_id": "s1", "user_id": USER_ID, "active_task_id": "wf_1"})
        message = ToolMessage(content="sent", tool_call_id="t1", status="success")
        step = ToolStep(id="mail", tool="send_email", args={"to": "a@x.com"})
        call = _StepCall(step=step, position=1, tool_name="send_email", args={"to": "a@x.com"})

        with (
            patch(f"{MODULE}.claimed_doc_create", new_callable=AsyncMock) as claimed,
            patch(f"{MODULE}._replay_call", new_callable=AsyncMock, return_value=message),
            patch(f"{MODULE}.keep_doc_create", new_callable=AsyncMock) as keep,
        ):
            await _call_step(_playbook([step]), run, ToolSpace(tools={}), call)

        claimed.assert_not_awaited()
        keep.assert_not_awaited()

    async def test_no_workflow_means_no_lookup(self) -> None:
        run = _guard_run({"stream_id": "s1", "user_id": USER_ID})
        message = ToolMessage(content='{"document_id": "d"}', tool_call_id="t1", status="success")

        with (
            patch(f"{MODULE}.claimed_doc_create", new_callable=AsyncMock) as claimed,
            patch(f"{MODULE}._replay_call", new_callable=AsyncMock, return_value=message),
            patch(f"{MODULE}.keep_doc_create", new_callable=AsyncMock) as keep,
        ):
            await _call_step(_playbook([_doc_call().step]), run, ToolSpace(tools={}), _doc_call())

        claimed.assert_not_awaited()
        keep.assert_not_awaited()

    async def test_no_user_means_no_lookup(self) -> None:
        run = _guard_run({"stream_id": "s1", "active_task_id": "wf_1"})
        message = ToolMessage(content='{"document_id": "d"}', tool_call_id="t1", status="success")

        with (
            patch(f"{MODULE}.claimed_doc_create", new_callable=AsyncMock) as claimed,
            patch(f"{MODULE}._replay_call", new_callable=AsyncMock, return_value=message),
            patch(f"{MODULE}.keep_doc_create", new_callable=AsyncMock) as keep,
        ):
            await _call_step(_playbook([_doc_call().step]), run, ToolSpace(tools={}), _doc_call())

        claimed.assert_not_awaited()
        keep.assert_not_awaited()


class TestForEachItemIdentity:
    """Dedupe identity is canonical JSON: key order and str() fallbacks collapse."""

    async def test_reordered_keys_and_unserialisable_items_dedupe(self) -> None:
        class _Token:
            def __str__(self) -> str:
                return "tok"

        items = [{"b": 1, "a": 2}, {"a": 2, "b": 1}, _Token(), _Token(), {"a": 3}]
        run = _guard_run({"stream_id": "s1"}, trigger={"items": items})
        step = ForEachStep(
            id="mails",
            tool="send_email",
            args={"to": "$item"},
            for_each="$trigger.items",
            max_items=25,
        )

        found, failure = await _for_each_items(_playbook(_fan_out()), step, run, pending=[])

        assert failure is None
        assert found.total == 3
        assert found.elements == [{"b": 1, "a": 2}, items[2], {"a": 3}]


class TestNewRunWorkflowStamp:
    async def test_a_subject_without_a_workflow_stamps_empty(self) -> None:
        # A subject with no task_id is exactly the case under test.
        subject = cast(ReplaySubject, SimpleNamespace(user_id=USER_ID))

        with patch(f"{MODULE}.get_tool_registry", new_callable=AsyncMock) as registry:
            run = await _new_run(
                subject,
                user=USER,
                conversation_id="c1",
                stream_id="s1",
                trigger={},
                recent=[],
            )

        assert run.configurable["active_task_id"] == ""
        registry.assert_awaited_once()

    async def test_a_subject_workflow_is_stamped(self) -> None:
        subject = cast(ReplaySubject, SimpleNamespace(user_id=USER_ID, task_id="wf_9"))

        with patch(f"{MODULE}.get_tool_registry", new_callable=AsyncMock):
            run = await _new_run(
                subject,
                user=USER,
                conversation_id="c1",
                stream_id="s1",
                trigger={},
                recent=[],
            )

        assert run.configurable["active_task_id"] == "wf_9"
