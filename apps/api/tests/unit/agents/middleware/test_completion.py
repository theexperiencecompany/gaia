"""The harness-owned stop predicates, tested directly: the finish gate and the playbook decision.

tests/integration/agents/test_harness_completion.py proves the graph wiring
— that should_continue routes a refused stop back to work. It never exercises
the predicates' own boundaries, so this file does: where the delegation
boundary falls, what counts as a promise, and what work backs an ending.

The delegation scoping is the load-bearing part. The executor keeps ONE thread
per conversation, so counting the whole thread let delegation two inherit
delegation one's tool calls — the gate passed once per conversation and was
dead for the rest of it.
"""

from __future__ import annotations

import json
import re
from typing import cast

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langchain_core.messages.tool import tool_call
import pytest

from app.agents.context.slots import BACKGROUND_EXECUTOR_NAME, PRESENCE_NOTE_MARKER
from app.agents.core.delegation_window import current_delegation, looks_back
from app.agents.core.outcome_review import WorkRecord, finish_gate
from app.agents.middleware.completion import (
    playbook_decision_pending,
    playbook_nudges_spent,
)
from app.agents.tools.finish_task_tool import finish_task
from app.agents.tools.todo_tools import Todo
from app.constants.agents import (
    OUTCOME_MEANS,
    PLAYBOOK_CHECK_TAG,
    PLAYBOOK_DECISION_NUDGE_MESSAGE,
    PLAYBOOK_DECISION_TOOL_NAMES,
    AgentTag,
    OutcomeState,
    leading_agent_tag,
    wrap_agent_payload,
)
from app.constants.general import FINISH_TASK_NAME
from app.constants.llm import COMPLETION_PROMISE_MARKERS, FINISH_GATE_REFUSAL
from app.override.langgraph_bigtool.utils import State
from tests.helpers import present

pytestmark = pytest.mark.unit


def _task(text: str = "do the thing") -> HumanMessage:
    """Return the per-delegation task turn build_initial_messages appends."""
    return HumanMessage(content=text)


def _clock() -> HumanMessage:
    """Return the injected time-context turn, a HumanMessage that is not a task."""
    return HumanMessage(
        content="Current time: 2026-01-01", additional_kwargs={"time_context": True}
    )


def _nudge() -> HumanMessage:
    """Return the finish gate's refusal of a plain-text stop, as the gate node writes it."""
    return HumanMessage(
        content=wrap_agent_payload(
            AgentTag.FINISH_GATE, FINISH_GATE_REFUSAL.format(problem="no work call succeeded")
        )
    )


def _partial_todos(*items: dict[str, str]) -> list[Todo]:
    """Return work-list items carrying only the keys the gate reads."""
    return cast("list[Todo]", list(items))


def _tool_result(text: str = "result", call_id: str = "call_1") -> ToolMessage:
    return ToolMessage(content=text, tool_call_id=call_id)


def _result_narration() -> HumanMessage:
    """Return the retired narrator's comms turn, as a replayed checkpoint still carries it."""
    return HumanMessage(
        content=wrap_agent_payload(AgentTag.DELIVERY_INSTRUCTIONS, "follow these"),
        name=BACKGROUND_EXECUTOR_NAME,
    )


def _user_interjection(text: str = "actually, make it blue") -> HumanMessage:
    return HumanMessage(content=wrap_agent_payload(AgentTag.USER_INTERJECTION, text))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("<last_run>done</last_run>", AgentTag.LAST_RUN),
        ('<subagent_result agent="research">done</subagent_result>', AgentTag.SUBAGENT_RESULT),
        ("<USER_INTERJECTION>hi</USER_INTERJECTION>", AgentTag.USER_INTERJECTION),
        ("plain user text", None),
        ("I said <last_run> earlier", None),
        ("<not_a_tag>text</not_a_tag>", None),
    ],
)
def test_leading_agent_tag_reads_only_the_opening_tag(text: str, expected: AgentTag | None) -> None:
    assert leading_agent_tag(text) is expected


def _worked(count: int) -> list[AnyMessage]:
    """Count completed tool round-trips."""
    messages: list[AnyMessage] = []
    for i in range(count):
        call = tool_call(name="search", args={"page": i}, id=f"call_{i}")
        messages.extend(
            [AIMessage(content="", tool_calls=[call]), _tool_result(call_id=present(call["id"]))]
        )
    return messages


class TestCurrentDelegation:
    def test_scopes_to_the_newest_task_turn(self) -> None:
        second_task = _task("second task")
        state = State(
            messages=[_task("first task"), *_worked(2), second_task, AIMessage(content="on it")]
        )

        delegation = current_delegation(state)

        assert delegation[0] is second_task
        assert len(delegation) == 2

    def test_the_clock_turn_is_not_a_delegation_boundary(self) -> None:
        """Treating the clock's HumanMessage as the boundary would cut the delegation's own work out of the count."""
        task = _task()
        state = State(messages=[task, *_worked(2), _clock(), AIMessage(content="done")])

        delegation = current_delegation(state)

        assert delegation[0] is task

    def test_the_nudge_is_not_a_delegation_boundary(self) -> None:
        """If the nudge were the boundary, it would fall outside its own window and the guard could never stop."""
        task = _task()
        state = State(messages=[task, *_worked(1), _nudge(), AIMessage(content="done")])

        delegation = current_delegation(state)

        assert delegation[0] is task

    def test_a_result_narration_is_not_a_delegation_boundary(self) -> None:
        """The narration frames a result, not a request; as the boundary it hides what the turn was asked to do."""
        task = _task("create the todo")
        state = State(messages=[task, *_worked(1), _result_narration()])

        assert current_delegation(state)[0] is task

    def test_a_user_interjection_is_a_delegation_boundary(self) -> None:
        """An interjection is the user speaking into the run, so the new task starts there."""
        task = _task("create the todo")
        interjection = _user_interjection()
        state = State(messages=[task, *_worked(1), interjection])

        assert current_delegation(state)[0] is interjection

    def test_falls_back_to_the_whole_thread_when_no_task_turn_exists(self) -> None:
        messages: list[AnyMessage] = [AIMessage(content="orphan"), _tool_result()]
        state = State(messages=messages)

        assert current_delegation(state) == messages

    def test_finds_a_task_turn_that_is_the_last_message(self) -> None:
        """A delegation just handed over has the task turn as the newest message."""
        task = _task("newest task")
        state = State(messages=[AIMessage(content="earlier"), _tool_result(), task])

        assert current_delegation(state) == [task]

    def test_a_conversation_summary_is_not_a_delegation_boundary(self) -> None:
        """A summary rides the thread as a HumanMessage; as the boundary it reset the nudge count."""
        task = _task()
        summary = HumanMessage(
            content="Here is a summary of the conversation to date:\n\nearlier",
            additional_kwargs={"lc_source": "summarization"},
        )
        state = State(messages=[task, _nudge(), summary, *_worked(1)])

        assert current_delegation(state)[0] is task

    def test_a_presence_note_is_not_a_delegation_boundary(self) -> None:
        """The surface-change note rides the thread as a HumanMessage but is GAIA's, not a request."""
        task = _task()
        note = HumanMessage(
            content="[Surface change: now on Telegram.]",
            additional_kwargs={PRESENCE_NOTE_MARKER: True},
        )
        state = State(messages=[task, *_worked(1), note, AIMessage(content="done")])

        assert current_delegation(state)[0] is task

    def test_finds_a_task_turn_at_the_very_start_of_the_thread(self) -> None:
        """A thread can open with a non-task message (a restored summary, a system-style AI turn)."""
        task = _task()
        state = State(messages=[AIMessage(content="preamble"), task, AIMessage(content="ok")])

        delegation = current_delegation(state)

        assert delegation[0] is task
        assert len(delegation) == 2

    def test_a_skipped_turn_does_not_end_the_scan(self) -> None:
        """If the scan stopped at a skipped turn, the whole thread would return and the previous delegation's work would be recounted."""
        second_task = _task("second task")
        state = State(
            messages=[
                _task("first task"),
                AIMessage(content="finished one"),
                second_task,
                _clock(),
                AIMessage(content="working"),
            ]
        )

        delegation = current_delegation(state)

        assert delegation[0] is second_task
        assert len(delegation) == 3

    def test_empty_thread_yields_nothing(self) -> None:
        assert current_delegation(State(messages=[])) == []

    def test_a_state_without_a_messages_channel_yields_nothing(self) -> None:
        """An absent messages channel must read as empty, not raise, since predicates run against partially-built states."""
        empty = cast(State, {})  # a state with no channels written yet
        assert current_delegation(empty) == []

    def test_returns_a_copy_rather_than_a_live_view(self) -> None:
        messages: list[AnyMessage] = [_task(), AIMessage(content="hi")]
        state = State(messages=messages)

        current_delegation(state).append(AIMessage(content="mutated"))

        assert len(state["messages"]) == 2


class TestTheFinishGateOnAPlainStop:
    """A plain-text stop is the executor's undeclared ending: the gate holds it to its list, its words and its work."""

    @pytest.mark.parametrize("marker", COMPLETION_PROMISE_MARKERS)
    def test_every_declared_promise_marker_is_refused(self, marker: str) -> None:
        state = State(messages=[_task(), *_worked(1), AIMessage(content=f"Sure — {marker}!")])

        assert finish_gate(state) == "the reply promises work that will never run"

    def test_promise_matching_ignores_case_and_reads_text_blocks(self) -> None:
        for reply in (
            AIMessage(content="Hang Tight while I work"),
            AIMessage(content=[{"type": "text", "text": "hang tight"}]),
        ):
            state = State(messages=[_task(), *_worked(1), reply])

            assert finish_gate(state) == "the reply promises work that will never run"

    def test_only_the_final_reply_can_promise(self) -> None:
        """A promise mid-run is fine; only the final message the user is left with matters."""
        state = State(
            messages=[
                _task(),
                AIMessage(content="hang tight"),
                *_worked(2),
                AIMessage(content="Here is the answer: 42."),
            ]
        )

        assert finish_gate(state) is None

    @pytest.mark.parametrize("status", ["pending", "in_progress"])
    def test_an_open_work_list_item_is_refused_by_name(self, status: str) -> None:
        state = State(
            messages=[_task(), *_worked(2), AIMessage(content="all done")],
            todos=_partial_todos({"id": "t1", "content": "draft the reply", "status": status}),
        )

        assert finish_gate(state) == "work-list items are still open: draft the reply"

    @pytest.mark.parametrize("status", ["completed", "cancelled"])
    def test_a_closed_work_list_does_not_hold_the_stop(self, status: str) -> None:
        state = State(
            messages=[_task(), *_worked(2), AIMessage(content="all done")],
            todos=_partial_todos({"id": "t1", "content": "draft the reply", "status": status}),
        )

        assert finish_gate(state) is None

    def test_one_successful_real_call_is_finished_work(self) -> None:
        """A raw call-count floor risked telling the model a one-call send hadn't happened, goading a duplicate send."""
        state = State(messages=[_task(), *_worked(1), AIMessage(content="sent")])

        assert finish_gate(state) is None

    @pytest.mark.parametrize(
        "result",
        [
            pytest.param(
                ToolMessage(content="[tools]", tool_call_id="c1", name="retrieve_tools"),
                id="discovery",
            ),
            pytest.param(
                ToolMessage(content="boom", tool_call_id="c1", status="error"), id="errored"
            ),
        ],
    )
    def test_a_call_that_did_no_work_does_not_back_the_stop(self, result: ToolMessage) -> None:
        call = {"name": result.name or "search", "args": {}, "id": "c1"}
        state = State(
            messages=[
                _task(),
                AIMessage(content="", tool_calls=[call]),
                result,
                AIMessage(content="here is the answer"),
            ]
        )

        assert finish_gate(state) == "no work call succeeded"

    def test_a_new_delegation_does_not_inherit_the_previous_one_s_work(self) -> None:
        """The bug this scoping fixes: a thread-wide count let delegation two stop after answering from thin air."""
        state = State(
            messages=[
                _task("first task"),
                *_worked(5),
                AIMessage(content="finished one"),
                _task("second task"),
                AIMessage(content="I think it is 42."),
            ]
        )

        assert finish_gate(state) == "no work call succeeded"

    def test_work_a_fold_took_out_of_the_thread_still_backs_the_stop(self) -> None:
        task = _task()
        task.id = "request-1"
        folded = WorkRecord(
            request_id="request-1",
            call={"name": "search", "args": {}, "id": "c0", "type": "tool_call"},
            result="found it",
        )
        state = State(messages=[task, AIMessage(content="done")], work_log=[folded], todos=[])

        assert finish_gate(state) is None

    def test_another_requests_folded_work_does_not(self) -> None:
        task = _task()
        task.id = "request-2"
        folded = WorkRecord(
            request_id="request-1",
            call={"name": "search", "args": {}, "id": "c0", "type": "tool_call"},
            result="found it",
        )
        state = State(messages=[task, AIMessage(content="done")], work_log=[folded])

        assert finish_gate(state) == "no work call succeeded"


def _finishing(outcome: str | None) -> AIMessage:
    """Return the executor's turn that calls finish_task, before the finish node answers it."""
    args: dict[str, object] = {"result": "report"}
    if outcome is not None:
        args["outcome"] = outcome
    return AIMessage(content="", tool_calls=[{"name": FINISH_TASK_NAME, "args": args, "id": "f_1"}])


class TestTheFinishGateOnAFinish:
    """finish_task is held to its declared outcome; a refusal goes back as a tool error, never counted down."""

    def test_done_backed_by_work_with_a_closed_list_finishes(self) -> None:
        state = State(
            messages=[_task(), *_worked(1), _finishing("done")],
            todos=_partial_todos({"id": "t1", "content": "send it", "status": "completed"}),
        )

        assert finish_gate(state) is None

    def test_done_while_items_are_open_is_refused_by_name(self) -> None:
        state = State(
            messages=[_task(), *_worked(1), _finishing("done")],
            todos=_partial_todos(
                {"id": "t1", "content": "send it", "status": "completed"},
                {"id": "t2", "content": "file the receipt", "status": "pending"},
            ),
        )

        assert finish_gate(state) == (
            "done was declared with work-list items still open: file the receipt"
        )

    def test_done_without_work_is_refused(self) -> None:
        state = State(messages=[_task(), _finishing("done")])

        assert finish_gate(state) == "done was declared but no work call succeeded"

    @pytest.mark.parametrize("outcome", ["ask", "blocked"])
    def test_ask_and_blocked_are_no_way_to_finish(self, outcome: str) -> None:
        """A run finishes, or waits on its question through ask_user: these two ended it with neither."""
        state = State(
            messages=[_task(), _finishing(outcome)],
            todos=_partial_todos({"id": "t1", "content": "send it", "status": "pending"}),
        )

        assert finish_gate(state) == "finish_task declared no valid outcome"
        assert outcome not in re.findall(r"\w+", FINISH_GATE_REFUSAL)

    def test_a_refusal_offers_every_outcome_as_the_tool_explains_it(self) -> None:
        asked_for = finish_task.args["outcome"]["description"]

        for outcome in OutcomeState:
            explained = f"{outcome}: {OUTCOME_MEANS[outcome]}."
            assert explained in FINISH_GATE_REFUSAL
            assert explained in asked_for

    def test_a_finish_with_no_valid_outcome_is_refused(self) -> None:
        state = State(messages=[_task(), *_worked(1), _finishing(None)])

        assert finish_gate(state) == "finish_task declared no valid outcome"

    def test_several_finishes_in_one_turn_are_refused_whatever_they_declare(self) -> None:
        """Only one declaration is reviewed, so a second one would end the run unchecked."""
        turn = AIMessage(
            content="",
            tool_calls=[
                *_finishing("schedule").tool_calls,
                {**_finishing("done").tool_calls[0], "id": "f_2"},
            ],
        )

        assert finish_gate(State(messages=[_task(), *_worked(1), turn])) == (
            "finish_task was called more than once in one turn; call it once, with one outcome"
        )

    def test_done_backed_only_by_folded_work_finishes(self) -> None:
        task = _task()
        task.id = "request-1"
        folded = WorkRecord(
            request_id="request-1",
            call={"name": "search", "args": {}, "id": "c0", "type": "tool_call"},
            result="found it",
        )

        assert finish_gate(State(messages=[task, _finishing("done")], work_log=[folded])) is None

    def test_a_promise_quoted_by_a_tool_is_not_the_runs_own(self) -> None:
        state = State(messages=[_task(), *_worked(1), _tool_result("hang tight", "call_0")])

        assert finish_gate(state) is None


def _asked_task() -> HumanMessage:
    """Build a workflow delegation whose brief asks for a playbook decision."""
    return HumanMessage(content=f"triage the inbox\n\n{PLAYBOOK_CHECK_TAG}\n...\n</playbook_check>")


def _finished() -> list[AnyMessage]:
    """Build the executor ending through finish_task, as the finish node records it."""
    return [
        AIMessage(content="", tool_calls=[{"name": FINISH_TASK_NAME, "args": {}, "id": "f_1"}]),
        ToolMessage(content="Task completed.", tool_call_id="f_1", name=FINISH_TASK_NAME),
    ]


def _decision(name: str, *, ok: bool = True) -> list[AnyMessage]:
    """One round-trip on a playbook decision tool, as the tool node records it."""
    body = {"success": True, "data": {}} if ok else {"success": False, "error": "refused"}
    return [
        AIMessage(content="", tool_calls=[{"name": name, "args": {}, "id": "pb_1"}]),
        ToolMessage(content=json.dumps(body), tool_call_id="pb_1", name=name),
    ]


class TestPlaybookDecisionPending:
    """Seen live: 2 of 6 heal runs ended in plain text without calling a playbook decision tool, a lapse the graph must not let stand."""

    def test_a_run_that_was_not_asked_owes_nothing(self) -> None:
        state = State(messages=[_task(), *_worked(2), AIMessage(content="done")])

        assert playbook_decision_pending(state) is False

    def test_an_asked_run_that_decided_nothing_is_pending(self) -> None:
        state = State(messages=[_asked_task(), *_worked(2), AIMessage(content="done")])

        assert playbook_decision_pending(state) is True

    @pytest.mark.parametrize("name", sorted(PLAYBOOK_DECISION_TOOL_NAMES))
    def test_each_decision_tool_settles_it(self, name: str) -> None:
        state = State(
            messages=[_asked_task(), *_worked(1), *_decision(name), AIMessage(content="done")]
        )

        assert playbook_decision_pending(state) is False

    def test_an_empty_delegation_owes_nothing(self) -> None:
        assert playbook_decision_pending(State(messages=[])) is False

    def test_a_mid_run_tool_result_is_not_a_stop(self) -> None:
        """An ordinary tool result as the last message means the run is still going; only finish_task or plain text is a stop."""
        state = State(
            messages=[
                _asked_task(),
                *_worked(1),
                AIMessage(content="", tool_calls=[{"name": "x", "args": {}, "id": "c8"}]),
                ToolMessage(content="ok", tool_call_id="c8", name="x"),
            ]
        )

        assert playbook_decision_pending(state) is False

    def test_an_errored_decision_call_does_not_settle_it(self) -> None:
        """A decision call marked status="error" leaves the run exactly where it was."""
        state = State(
            messages=[
                _asked_task(),
                *_worked(1),
                AIMessage(
                    content="",
                    tool_calls=[{"name": "decline_playbook", "args": {}, "id": "pb9"}],
                ),
                ToolMessage(
                    content=json.dumps({"success": True, "data": {}}),
                    tool_call_id="pb9",
                    name="decline_playbook",
                    status="error",
                ),
                AIMessage(content="done"),
            ]
        )

        assert playbook_decision_pending(state) is True

    def test_a_finish_task_stop_without_a_decision_is_pending(self) -> None:
        """Seen live: a briefed run ended via finish_task instead of plain text and the gate let it go."""
        state = State(messages=[_asked_task(), *_worked(2), *_finished()])

        assert playbook_decision_pending(state) is True

    def test_a_finish_task_stop_after_a_decision_owes_nothing(self) -> None:
        state = State(
            messages=[_asked_task(), *_worked(1), *_decision("decline_playbook"), *_finished()]
        )

        assert playbook_decision_pending(state) is False

    def test_a_tool_calling_turn_is_not_a_stop(self) -> None:
        """Mid-run, with a tool call outstanding, nothing is owed yet."""
        state = State(
            messages=[
                _asked_task(),
                *_worked(1),
                AIMessage(content="", tool_calls=[{"name": "x", "args": {}, "id": "c9"}]),
            ]
        )

        assert playbook_decision_pending(state) is False

    def test_a_refused_write_is_not_a_decision(self) -> None:
        state = State(
            messages=[
                _asked_task(),
                *_worked(1),
                *_decision("write_playbook", ok=False),
                AIMessage(content="done"),
            ]
        )

        assert playbook_decision_pending(state) is True

    def test_reading_the_playbook_is_not_a_decision(self) -> None:
        state = State(
            messages=[_asked_task(), *_decision("read_playbook"), AIMessage(content="done")]
        )

        assert playbook_decision_pending(state) is True

    def test_a_previous_delegations_decision_does_not_carry_over(self) -> None:
        state = State(
            messages=[
                _asked_task(),
                *_decision("decline_playbook"),
                _asked_task(),
                *_worked(1),
                AIMessage(content="done"),
            ]
        )

        assert playbook_decision_pending(state) is True

    def test_a_tool_call_still_in_flight_is_not_a_plain_text_stop(self) -> None:
        """Only a plain-text stop is gated; the graph routes tool calls first."""
        state = State(messages=[_asked_task(), _decision("write_playbook")[0]])

        assert playbook_decision_pending(state) is False


class TestPlaybookNudgesSpent:
    def test_counts_only_the_current_delegations_decision_nudges(self) -> None:
        state = State(
            messages=[
                _asked_task(),
                HumanMessage(content=PLAYBOOK_DECISION_NUDGE_MESSAGE),
                _asked_task(),
                AIMessage(content="done"),
                HumanMessage(content=PLAYBOOK_DECISION_NUDGE_MESSAGE),
            ]
        )

        assert playbook_nudges_spent(state) == 1

    def test_the_decision_nudge_is_not_a_delegation_boundary(self) -> None:
        state = State(
            messages=[
                _asked_task(),
                *_worked(1),
                AIMessage(content="done"),
                HumanMessage(content=PLAYBOOK_DECISION_NUDGE_MESSAGE),
                AIMessage(content="still done"),
            ]
        )

        assert playbook_decision_pending(state) is True

    def test_the_tag_quoted_inside_a_users_own_request_is_not_a_brief(self) -> None:
        state = State(
            messages=[
                HumanMessage(content=f"what does {PLAYBOOK_CHECK_TAG} mean in the code?"),
                *_worked(1),
                AIMessage(content="It marks a briefed run."),
            ]
        )

        assert playbook_decision_pending(state) is False


@pytest.mark.parametrize(
    ("later", "unasked"),
    [
        ([], True),
        # What the user says or answers while it runs is a request it now owes a word on.
        ([wrap_agent_payload(AgentTag.USER_INTERJECTION, "any news?")], False),
        (["They answered your question: Friday"], False),
    ],
)
def test_only_a_run_still_on_its_own_look_back_was_asked_by_nobody(
    later: list[str], unasked: bool
) -> None:
    opening = wrap_agent_payload(AgentTag.LOOKING_BACK, "You never sent the deck.")
    messages: list[AnyMessage] = [HumanMessage("send the deck"), AIMessage("ok")]
    messages += [HumanMessage(opening), AIMessage("looking"), *map(HumanMessage, later)]

    assert looks_back(messages) is unasked
