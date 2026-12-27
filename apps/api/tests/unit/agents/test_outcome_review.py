"""The executor's declared outcome is believed only when this run's tool calls back it."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolCall, ToolMessage
import pytest

from app.agents.core.outcome_review import (
    NOT_REVIEWED,
    OutcomeReview,
    SavedResult,
    WorkRecord,
    earlier_result,
    finish_gate,
    record_folded_work,
    review_outcome,
    review_state,
    work_calls,
)
from app.agents.prompts.task_run_prompts import (
    TASK_REARM_BRIEF,
    TASK_STAYS_BRIEF,
    TASK_WAKES_AGAIN_BRIEF,
)
from app.agents.tools.finish_task_tool import finish_executor_run
from app.agents.tools.step_tools import Step
from app.constants.agents import AgentTag, OutcomeState, wrap_agent_payload
from app.constants.general import ASK_USER_TOOL_NAME, FINISH_TASK_NAME
from app.constants.hil import HIL_STATUS_KWARG
from app.constants.llm import LOOP_GUARD_POINTER_KWARG, OPENING_STEP_METADATA_KEY
from app.models.task_record_models import RunRecord
from app.override.langgraph_bigtool.utils import State
from tests.helpers import load_llm_stub_module

pytestmark = pytest.mark.unit


def _call(
    name: str, args: dict[str, Any], call_id: str, *, error: bool = False
) -> list[AnyMessage]:
    return [
        AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}]),
        ToolMessage(
            content="boom" if error else "ok",
            tool_call_id=call_id,
            name=name,
            status="error" if error else "success",
        ),
    ]


def _finish(outcome: str | None, record: object = None) -> list[AnyMessage]:
    args: dict[str, Any] = {"result": "report"}
    if outcome is not None:
        args["outcome"] = outcome
    if record is not None:
        args["record"] = record
    return _call(FINISH_TASK_NAME, args, "finish")


#: The problem a run that spent its task's check without setting another is fed back.
LEFT_ASLEEP = (
    "the record leaves the task open with no next check, so nothing will look at it again: "
    "say done, check_again or failed"
)
#: The least a run of a task leaves the next one.
RECORD: dict[str, Any] = {"log": "Looked", "now_true": "Still open."}
NO_RECORD = (
    "a run of a task ends with finish_task and its record: log, now_true, and done, check_again or "
    "failed when nothing else starts the task again"
)


def _task() -> HumanMessage:
    return HumanMessage(content="remind me friday about the visa documents")


def _answered(name: str, args: dict[str, Any], call_id: str, content: str) -> list[AnyMessage]:
    return [
        AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}]),
        ToolMessage(content=content, tool_call_id=call_id, name=name, status="success"),
    ]


class TestWorkCalls:
    """The calls that ran: a call the gate answered (waiting on the user, or refused) did not."""

    @staticmethod
    def _gated(status: str) -> list[AnyMessage]:
        return [
            AIMessage(
                content="",
                tool_calls=[{"name": "create_event", "args": {"title": "Dinner"}, "id": "g1"}],
            ),
            ToolMessage(
                content=f"{status.upper()} g1: the gate answered",
                tool_call_id="g1",
                name="create_event",
                status="success",
                additional_kwargs={HIL_STATUS_KWARG: status},
            ),
        ]

    def test_a_call_that_ran_is_listed_with_its_result(self) -> None:
        thread = [_task(), *_answered("create_event", {"title": "Dinner"}, "c1", '{"id": "e1"}')]

        [(call, result)] = work_calls(State(messages=thread))

        assert (call["name"], call["args"], result) == (
            "create_event",
            {"title": "Dinner"},
            '{"id": "e1"}',
        )

    @pytest.mark.parametrize("status", ["pending", "denied", "error"])
    def test_a_call_the_gate_answered_is_not_listed(self, status: str) -> None:
        thread = [_task(), *self._gated(status)]

        assert work_calls(State(messages=thread)) == []

    def test_only_the_call_that_ran_is_listed_beside_a_held_back_one(self) -> None:
        thread = [
            _task(),
            *self._gated("pending"),
            *_answered("create_event", {"title": "Lunch"}, "c2", "ok"),
        ]

        calls = work_calls(State(messages=thread))

        assert [call["id"] for call, _ in calls] == ["c2"]


class TestReviewOutcome:
    def test_no_declared_outcome_is_never_verified(self) -> None:
        review = review_outcome([_task(), *_call("create_tasks", {}, "c1"), *_finish(None)])

        assert review.declared is None
        assert not review.verified

    def test_done_backed_by_a_successful_call_is_verified(self) -> None:
        review = review_outcome([_task(), *_call("create_tasks", {}, "c1"), *_finish("done")])

        assert review.declared is OutcomeState.DONE
        assert review.verified

    def test_done_with_only_a_failed_call_is_not_verified(self) -> None:
        review = review_outcome(
            [_task(), *_call("create_tasks", {}, "c1", error=True), *_finish("done")]
        )

        assert review == OutcomeReview(
            OutcomeState.DONE, "done was declared but no work call succeeded"
        )

    def test_done_with_only_discovery_is_not_verified(self) -> None:
        review = review_outcome([_task(), *_call("retrieve_tools", {}, "c1"), *_finish("done")])

        assert review == OutcomeReview(
            OutcomeState.DONE, "done was declared but no work call succeeded"
        )

    def test_a_reminder_does_not_back_schedule(self) -> None:
        """A reminder pings the user and never wakes GAIA, so it cannot be GAIA's follow-up."""
        review = review_outcome(
            [_task(), *_call("create_reminder_tool", {"payload": {}}, "c1"), *_finish("schedule")]
        )

        assert review == OutcomeReview(
            OutcomeState.SCHEDULE,
            "schedule was declared but no task of yours was left to wake you",
        )

    def test_a_reminder_backs_done_for_a_plain_remind_me(self) -> None:
        review = review_outcome(
            [_task(), *_call("create_reminder_tool", {"payload": {}}, "c1"), *_finish("done")]
        )

        assert review.verified

    def test_schedule_backed_by_a_scheduled_task_is_verified(self) -> None:
        review = review_outcome(
            [
                _task(),
                *_call(
                    "create_tasks",
                    {"tasks": [{"title": "visa", "check_again": "2026-10-30"}]},
                    "c1",
                ),
                *_finish("schedule"),
            ]
        )

        assert review.verified

    def test_a_task_with_only_a_due_date_does_not_back_schedule(self) -> None:
        """Seen live: a due_date-only task for 'make sure I don't forget' never wakes."""
        review = review_outcome(
            [
                _task(),
                *_call("create_tasks", {"tasks": [{"title": "tax", "due": "2026-11-20"}]}, "c1"),
                *_finish("schedule"),
            ]
        )

        assert review.problem is not None

    def test_a_task_for_the_user_wakes_nobody(self) -> None:
        mine = {"tasks": [{"title": "visa", "who": "user", "starts": [{"every": "weekly"}]}]}
        review = review_outcome([_task(), *_call("create_tasks", mine, "c1"), *_finish("schedule")])

        assert review.problem is not None

    def test_one_task_of_a_call_that_wakes_gaia_backs_a_schedule(self) -> None:
        mine = {"title": "tax", "who": "user", "starts": [{"every": "weekly"}]}
        gaias = {"title": "visa", "who": "gaia", "check_again": "3d"}
        calls = _call("create_tasks", {"tasks": [mine, gaias]}, "c1")

        assert review_outcome([_task(), *calls, *_finish("schedule")]).verified

    def test_schedule_through_the_execute_proxy_is_seen(self) -> None:
        review = review_outcome(
            [
                _task(),
                *_call(
                    "execute",
                    {
                        "tool_name": "create_tasks",
                        "data": {"tasks": [{"starts": [{"every": "weekly"}]}]},
                    },
                    "c1",
                ),
                *_finish("schedule"),
            ]
        )

        assert review.verified

    def test_a_schedule_sent_as_json_text_through_the_execute_proxy_is_seen(self) -> None:
        """Execute's data can arrive JSON-encoded; reviewing it once raised and lost the result."""
        review = review_outcome(
            [
                _task(),
                *_call(
                    "execute",
                    {
                        "tool_name": "create_tasks",
                        "data": '{"tasks": [{"starts": [{"every": "weekly"}]}]}',
                    },
                    "c1",
                ),
                *_finish("schedule"),
            ]
        )

        assert review.verified

    def test_an_integration_the_run_was_handed_is_no_work_of_its_own(self) -> None:
        chosen = _call("activate_integration", {"integration_id": "gmail"}, "c1")
        step, result = chosen
        opening = [
            step.model_copy(update={"response_metadata": {OPENING_STEP_METADATA_KEY: True}}),
            result.model_copy(update={"artifact": {"activated_integration": "gmail"}}),
        ]

        assert review_outcome([_task(), *opening, *_finish("done")]) == OutcomeReview(
            OutcomeState.DONE, "done was declared but no work call succeeded"
        )
        assert review_outcome([_task(), *chosen, *_finish("done")]).verified

    def test_a_handed_app_that_asked_the_user_to_connect_it_is_the_whole_job(self) -> None:
        """Regression: "connect my Notion" showed its card, then no way of finishing was accepted."""
        step, prompt = _call("activate_integration", {"integration_id": "notion"}, "c1")
        assert isinstance(prompt, ToolMessage)
        opening = [
            step.model_copy(update={"response_metadata": {OPENING_STEP_METADATA_KEY: True}}),
            prompt.model_copy(update={"artifact": None}),
        ]

        assert review_outcome([_task(), *opening, *_finish("done")]).verified

    @pytest.mark.parametrize("first", ["unanswered", "handed"])
    def test_a_call_that_is_no_work_does_not_hide_the_one_beside_it(self, first: str) -> None:
        handed, connected = _call("activate_integration", {"integration_id": "gmail"}, "c1")
        asked, prompt = _call("activate_integration", {"integration_id": "notion"}, "c2")
        assert isinstance(handed, AIMessage)
        assert isinstance(asked, AIMessage)
        step = handed.model_copy(
            update={
                "tool_calls": [*handed.tool_calls, *asked.tool_calls],
                "response_metadata": {OPENING_STEP_METADATA_KEY: True},
            }
        )
        activated = connected.model_copy(update={"artifact": {"activated_integration": "gmail"}})
        results = [prompt] if first == "unanswered" else [activated, prompt]

        assert review_outcome([_task(), step, *results, *_finish("done")]).verified

    def test_a_finish_called_beside_other_work_declares_nothing(self) -> None:
        """It was refused unread; a run cut short right after it must not be reported as done."""
        [step, read] = _call("read", {"path": "canvas.md"}, "c1")
        assert isinstance(step, AIMessage)
        finish = {"name": FINISH_TASK_NAME, "args": {"outcome": "done"}, "id": "f1"}
        beside = step.model_copy(update={"tool_calls": [*step.tool_calls, finish]})
        refused = ToolMessage(content="no", tool_call_id="f1", name="finish_task", status="error")

        for before in ([], _finish("done")):
            assert review_outcome([_task(), *before, beside, read, refused]).declared is None

    def test_subscribe_needs_a_trigger_watch(self) -> None:
        unbacked = review_outcome(
            [_task(), *_call("create_tasks", {}, "c1"), *_finish("subscribe")]
        )
        backed = review_outcome(
            [
                _task(),
                *_call("start_task_when", {"task_id": "t", "start": {"event": "x"}}, "c1"),
                *_finish("subscribe"),
            ]
        )

        assert unbacked == OutcomeReview(
            OutcomeState.SUBSCRIBE,
            "subscribe was declared but no task of yours listens for anything",
        )
        assert backed.verified

    @pytest.mark.parametrize("outcome", ["ask", "blocked"])
    def test_ask_and_blocked_are_no_outcome_a_run_can_end_on(self, outcome: str) -> None:
        assert review_outcome([_task(), *_finish(outcome)]).declared is None

    def test_a_run_that_asked_the_user_waits_on_its_question_and_needs_no_work(self) -> None:
        ask = _call(ASK_USER_TOOL_NAME, {"question": "Which database?"}, "a1")
        ask[-1] = ToolMessage(content="Which database?", tool_call_id="a1", name=ASK_USER_TOOL_NAME)

        assert review_outcome([_task(), *ask]) == OutcomeReview(None, None, asked="Which database?")

    def test_a_refused_ask_is_no_question(self) -> None:
        ask = _call(ASK_USER_TOOL_NAME, {"question": "Which database?"}, "a1")
        ask[-1] = ToolMessage(
            content="nobody to ask", tool_call_id="a1", name=ASK_USER_TOOL_NAME, status="error"
        )

        assert review_outcome([_task(), *ask]).asked is None

    def test_an_unknown_outcome_counts_as_undeclared(self) -> None:
        assert review_outcome([_task(), *_finish("finished")]).declared is None


def _finish_saying(nothing_for_user: object, call_id: str = "finish") -> list[AnyMessage]:
    args = {"result": "nothing new", "outcome": "schedule", "nothing_for_user": nothing_for_user}
    return _call(FINISH_TASK_NAME, args, call_id)


class TestTheRunSaysItFoundNothingForTheUser:
    """A declaration no tool call can back: read as said, and only when said plainly."""

    def test_the_declaration_is_read_off_the_finish_call(self) -> None:
        review = review_outcome([_task(), *_finish_saying(True)])

        assert review == OutcomeReview(
            OutcomeState.SCHEDULE,
            "schedule was declared but no task of yours was left to wake you",
            nothing_for_user=True,
        )

    @pytest.mark.parametrize("sent", [False, None, "true", 1], ids=repr)
    def test_anything_but_a_plain_true_is_not_the_declaration(self, sent: object) -> None:
        assert review_outcome([_task(), *_finish_saying(sent)]).nothing_for_user is False

    def test_a_finish_that_leaves_it_out_declares_nothing(self) -> None:
        assert review_outcome([_task(), *_finish("ask")]).nothing_for_user is False

    def test_a_run_that_never_finished_declares_nothing(self) -> None:
        review = review_outcome([_task(), *_call("read", {"path": "canvas.md"}, "c1")])

        assert review == OutcomeReview(None, None, nothing_for_user=False)

    def test_the_last_finish_speaks_for_the_run(self) -> None:
        """A nudged run finishes twice; the result delivered is the second one's."""
        nudged = [_task(), *_finish_saying(True, "first"), *_finish_saying(False, "second")]

        assert review_outcome(nudged).nothing_for_user is False

    @pytest.mark.parametrize("tag", [AgentTag.HIL_DECISION, AgentTag.CARRIED_WORK])
    def test_an_earlier_runs_finish_does_not_speak_for_the_run_that_continues_it(
        self, tag: AgentTag
    ) -> None:
        continued = [
            _task(),
            *_finish_saying(True),
            HumanMessage(content=wrap_agent_payload(tag, "DECISION ap_1=DENIED")),
            AIMessage(content="Skipped it, as you said."),
        ]

        assert review_outcome(continued) == NOT_REVIEWED

    def test_a_finish_the_gate_sent_back_still_speaks_for_its_own_run(self) -> None:
        refusal = HumanMessage(content=wrap_agent_payload(AgentTag.FINISH_GATE, "Not finished"))
        sent_back = [_task(), *_finish_saying(True), refusal, AIMessage(content="Nothing new.")]

        assert review_outcome(sent_back).declared is OutcomeState.SCHEDULE

    def test_an_unbacked_outcome_does_not_take_the_declaration_away(self) -> None:
        args = {"result": "nothing new", "outcome": "done", "nothing_for_user": True}

        review = review_outcome([_task(), *_call(FINISH_TASK_NAME, args, "finish")])

        assert review == OutcomeReview(
            OutcomeState.DONE, "done was declared but no work call succeeded", nothing_for_user=True
        )

    def test_the_tool_takes_the_argument_the_review_reads(self) -> None:
        assert finish_executor_run.args["nothing_for_user"]["type"] == "boolean"


class TestReviewRun:
    def test_a_previous_delegation_s_work_does_not_back_this_one(self) -> None:
        thread: list[AnyMessage] = [
            HumanMessage(content="first task"),
            *_call("create_tasks", {"tasks": [{"check_again": "2026-10-30"}]}, "c1"),
            AIMessage(content="first done"),
            HumanMessage(content="second task"),
            *_finish("schedule"),
        ]

        assert not review_state(State(messages=thread)).verified


class TestAFoldKeepsTheWorkItRemoves:
    """A worker folds past 64k; the calls it folds away must still back the run's outcome."""

    @staticmethod
    def _thread() -> tuple[HumanMessage, list[AnyMessage]]:
        request = HumanMessage(content="remind me friday", id="request-1")
        older = HumanMessage(content="an older request", id="request-0")
        steps = [
            *_call("create_tasks", {"tasks": [{"check_again": "2026-10-30"}]}, "c1"),
            *_call("read", {"path": "notes.md"}, "c2", error=True),
        ]
        for index, message in enumerate(steps):
            message.id = f"step-{index}"
        return request, [older, request, *steps]

    def test_the_running_requests_successful_calls_are_recorded_with_their_result(self) -> None:
        request, thread = self._thread()

        records = record_folded_work(thread, thread[2:], kept=[])

        assert records == [
            WorkRecord(
                request_id="request-1",
                call={
                    "name": "create_tasks",
                    "args": {"tasks": [{"check_again": "2026-10-30"}]},
                    "id": "c1",
                    "type": "tool_call",
                },
                result="ok",
            )
        ]
        assert request.id == "request-1"

    def test_an_earlier_requests_records_are_dropped_and_this_ones_kept(self) -> None:
        _, thread = self._thread()
        earlier = WorkRecord(request_id="request-0", call=_record_call("x"), result="")
        kept = WorkRecord(request_id="request-1", call=_record_call("y"), result="")

        records = record_folded_work(thread, [], kept=[earlier, kept])

        assert records == [kept]

    def test_folded_work_backs_the_outcome_once_its_messages_are_gone(self) -> None:
        request, thread = self._thread()
        folded = record_folded_work(thread, thread[2:], kept=[])
        after_fold = State(messages=[request, *_finish("schedule")], work_log=folded)

        assert review_state(after_fold).verified
        assert not review_state(State(messages=[request, *_finish("schedule")])).verified

    def test_an_older_requests_folded_calls_are_never_recorded_for_this_one(self) -> None:
        request, thread = self._thread()
        before = _call("create_tasks", {"tasks": [{"check_again": "2026-10-01"}]}, "c0")
        for index, message in enumerate(before):
            message.id = f"before-{index}"
        thread = [thread[0], *before, *thread[1:]]

        records = record_folded_work(thread, thread, kept=[])

        assert [r["call"]["id"] for r in records] == ["c1"]

    @pytest.mark.regression
    def test_a_folded_activation_keeps_its_artifact_for_a_repeated_call(self) -> None:
        request = HumanMessage(content="triage my inbox", id="request-1")
        args: dict[str, object] = {"integration_id": "gmail"}
        steps = _call("activate_integration", args, "c1")
        for index, message in enumerate(steps):
            message.id = f"step-{index}"
        assert isinstance(steps[1], ToolMessage)
        steps[1].artifact = {"activated_integration": "gmail"}

        records = record_folded_work([request, *steps], steps, kept=[])

        assert records[0]["artifact"] == {"activated_integration": "gmail"}
        saved = earlier_result(
            State(messages=[request], work_log=records), "activate_integration", args
        )
        assert saved is not None
        assert saved.folded is True
        assert saved.artifact == {"activated_integration": "gmail"}

    @pytest.mark.regression
    def test_a_folded_media_read_records_that_it_cannot_be_replayed_as_text(self) -> None:
        request = HumanMessage(content="read screenshot", id="request-1")
        args: dict[str, object] = {"path": "/workspace/x/shot.png"}
        steps = _call("read", args, "c1")
        for index, message in enumerate(steps):
            message.id = f"step-{index}"
        assert isinstance(steps[1], ToolMessage)
        steps[1].content = [
            {"type": "text", "text": "Image file /workspace/x/shot.png, shown below."},
            {"type": "image", "base64": "AAAA", "mime_type": "image/png"},
        ]

        records = record_folded_work([request, *steps], steps, kept=[])

        assert records[0]["has_media"] is True
        saved = earlier_result(State(messages=[request], work_log=records), "read", args)
        assert saved is not None
        assert saved.folded is True
        assert saved.has_media is True

    def test_the_record_keeps_the_whole_result_a_repeated_read_returns(self) -> None:
        request = HumanMessage(content="read it", id="request-1")
        steps = _answered("read", {"path": "x"}, "c1", "a" * 600)
        for index, message in enumerate(steps):
            message.id = f"step-{index}"
        thread: list[AnyMessage] = [request, *steps]

        [record] = record_folded_work(thread, steps, kept=[])

        assert record["result"] == "a" * 600

    def test_a_folded_rearm_keeps_a_briefed_task_awake(self) -> None:
        request = HumanMessage(
            content=f"Execute the scheduled task: ship it\n\n{TASK_REARM_BRIEF}", id="request-1"
        )
        steps = _call("update_tasks", {"changes": [{"check_again": "3d"}]}, "c1")
        for index, message in enumerate(steps):
            message.id = f"step-{index}"
        folded = record_folded_work([request, *steps], steps, kept=[])

        ended = [request, *_finish("schedule", RECORD)]

        assert review_state(State(messages=ended, work_log=folded)).verified
        assert review_state(State(messages=ended)).problem == LEFT_ASLEEP

    def test_done_with_several_open_items_names_each_one(self) -> None:
        todos: list[Step] = [
            Step(id="t1", content="draft it", status="pending", created_at=""),
            Step(id="t2", content="send it", status="in_progress", created_at=""),
        ]

        review = review_outcome([_task(), *_call("x", {}, "c1"), *_finish("done")], todos=todos)

        assert review.problem == (
            "done was declared with work-list items still open: draft it; send it"
        )


def _record_call(name: str) -> ToolCall:
    return {"name": name, "args": {}, "id": f"{name}-1", "type": "tool_call"}


def _briefed(brief: str, request_id: str | None = None) -> HumanMessage:
    return HumanMessage(content=f"Execute this task: ship it\n\n{brief}", id=request_id)


BRIEFS = [TASK_REARM_BRIEF, TASK_WAKES_AGAIN_BRIEF, TASK_STAYS_BRIEF]
READ = _call("read", {"path": "canvas.md"}, "c1")


class TestARunOfATaskEndsWithARecord:
    """What a run does not record is gone: the next one starts from an empty thread."""

    @pytest.mark.parametrize("brief", BRIEFS, ids=["rearm", "wakes again", "stays"])
    def test_ending_without_one_is_sent_back(self, brief: str) -> None:
        ended = [_briefed(brief), *READ, *_finish("done")]

        assert review_outcome(ended) == OutcomeReview(OutcomeState.DONE, NO_RECORD)

    @pytest.mark.parametrize("brief", BRIEFS, ids=["rearm", "wakes again", "stays"])
    def test_a_plain_reply_is_sent_back_for_one(self, brief: str) -> None:
        state = State(messages=[_briefed(brief), *READ, AIMessage(content="shipped")])

        assert finish_gate(state) == NO_RECORD

    def test_the_record_is_read_whole(self) -> None:
        said = {**RECORD, "details": {"pr": "12"}, "check_again": "3d", "waits_on": "event"}

        review = review_outcome([_briefed(TASK_REARM_BRIEF), *_finish("schedule", said)])

        assert review.record == RunRecord.model_validate(said)
        assert review.verified

    @pytest.mark.parametrize(
        ("wrong", "why"),
        [
            ({"now_true": "Open."}, "the record cannot be read: log: Field required"),
            ({**RECORD, "log": ""}, "log: String should have at least 1 character"),
            ({**RECORD, "check_again": "soon"}, "'soon' is not a time. Pass an ISO datetime"),
            ({**RECORD, "check_again": "9999999999w"}, "is not a time"),
            ({**RECORD, "summary": "x"}, "summary: Extra inputs are not permitted"),
            ("Still open.", "should be a valid dictionary"),
            ({**RECORD, "done": "live", "check_again": "3d"}, "says both done and check_again"),
            ({**RECORD, "done": "live", "failed": "No answer."}, "says both done and failed"),
        ],
        ids=[
            "a part",
            "an empty line",
            "no time",
            "no such time",
            "a word of its own",
            "text",
            "both",
            "done and failed",
        ],
    )
    def test_one_that_cannot_be_kept_says_why(self, wrong: object, why: str) -> None:
        review = review_outcome([_briefed(TASK_REARM_BRIEF), *READ, *_finish("done", wrong)])

        assert review.problem is not None and why in review.problem
        assert review.record is None

    @pytest.mark.parametrize("brief", BRIEFS, ids=["rearm", "wakes again", "stays"])
    @pytest.mark.parametrize("outcome", ["done", "schedule", None])
    def test_a_run_nothing_worked_in_may_end_by_saying_why(
        self, brief: str, outcome: str | None
    ) -> None:
        """An app that never answered leaves no call that worked, and no next check of the run's own."""
        said = {**RECORD, "failed": "Google Sheets didn't answer."}
        ended = [_briefed(brief), *_finish(outcome, said)]

        assert review_outcome(ended).record == RunRecord.model_validate(said)
        assert finish_gate(State(messages=ended[:-1])) is None

    def test_everything_wrong_with_it_is_named_and_nothing_it_held_is_repeated(self) -> None:
        wrong = {"log": "", "now_true": {"rent": 5}, "details": {"rent": 5}}

        review = review_outcome([_briefed(TASK_REARM_BRIEF), *READ, *_finish("done", wrong)])

        assert review.problem == (
            "the record cannot be read: log: String should have at least 1 character; "
            "now_true: Input should be a valid string; "
            "details.rent: Input should be a valid string"
        )

    def test_done_and_to_be_looked_at_again_is_refused_in_these_words(self) -> None:
        both = {**RECORD, "done": "live", "check_again": "3d"}

        review = review_outcome([_briefed(TASK_REARM_BRIEF), *READ, *_finish("done", both)])

        assert review.problem == (
            "the record says both done and check_again: a finished task is not looked at again"
        )

    def test_a_run_of_no_task_has_none_to_give(self) -> None:
        review = review_outcome([_task(), *READ, *_finish("done", RECORD)])

        assert review.problem is not None and "this is not one" in review.problem

    def test_one_beside_a_claim_nothing_backs_is_not_kept(self) -> None:
        review = review_outcome(
            [_briefed(TASK_REARM_BRIEF), *_finish("done", {**RECORD, "done": "It is live"})]
        )

        assert review.problem == "done was declared but no work call succeeded"
        assert review.record is None

    @pytest.mark.parametrize("asks", [True, False], ids=["with a question", "with none"])
    def test_a_record_sent_beside_other_calls_is_never_kept(self, asks: bool) -> None:
        """Its finish was refused, so keeping it could close a task over a question still open."""
        finish = {"outcome": "done", "record": {**RECORD, "done": "Booked"}}
        turn = [
            *([_call(ASK_USER_TOOL_NAME, {"question": "Which night?"}, "a1")] if asks else []),
            _call("read", {"path": "canvas.md"}, "c2"),
            _call(FINISH_TASK_NAME, finish, "f1", error=True),
        ]
        calls = [
            call for step, _ in turn if isinstance(step, AIMessage) for call in step.tool_calls
        ]
        results = [result for _, result in turn]

        review = review_outcome(
            [_briefed(TASK_REARM_BRIEF), *READ, AIMessage(content="", tool_calls=calls), *results]
        )

        assert review == OutcomeReview(None, None, asked="ok" if asks else None)

    @pytest.mark.parametrize("asked_to_connect", [True, False])
    def test_an_app_code_opened_backs_a_record_only_when_it_is_the_whole_job(
        self, asked_to_connect: bool
    ) -> None:
        step, result = _call("activate_integration", {"integration_id": "notion"}, "c1")
        opened = None if asked_to_connect else {"activated_integration": "notion"}
        opening = [
            step.model_copy(update={"response_metadata": {OPENING_STEP_METADATA_KEY: True}}),
            result.model_copy(update={"artifact": opened}),
        ]
        said = {**RECORD, "done": "Asked them to connect it"}

        review = review_outcome([_briefed(TASK_REARM_BRIEF), *opening, *_finish("done", said)])

        assert (review.record is not None) is asked_to_connect
        unfinished = review_outcome(
            [_briefed(TASK_REARM_BRIEF), *opening, *_finish("done", RECORD)]
        )
        assert unfinished.problem == LEFT_ASLEEP

    def test_a_run_that_asks_the_user_leaves_its_task_to_the_answer(self) -> None:
        ask = _call(ASK_USER_TOOL_NAME, {"question": "Share the database?"}, "a1")
        ask[-1] = ToolMessage(
            content="Share the database?", tool_call_id="a1", name=ASK_USER_TOOL_NAME
        )

        review = review_outcome([_briefed(TASK_REARM_BRIEF), *READ, *ask])

        assert review == OutcomeReview(None, None, asked="Share the database?")

    def test_a_run_wound_down_in_plain_text_carries_no_problem(self) -> None:
        """It could not call finish_task any more; comms must not call its work unverified."""
        ended = [_briefed(TASK_REARM_BRIEF), *READ, AIMessage(content="Out of time.")]

        assert review_outcome(ended) == OutcomeReview(None, None)


class TestATaskIsNeverLeftAsleep:
    """Seen in real use: tasks run once with no next check stayed open forever.

    Creating one without a next step is refused in code, so only a run that spent its
    scheduled check can leave a task asleep.
    """

    def _ended(self, *work: AnyMessage, **said: object) -> str | None:
        return review_outcome(
            [_briefed(TASK_REARM_BRIEF), *READ, *work, *_finish("done", {**RECORD, **said})]
        ).problem

    def test_a_record_that_says_neither_is_sent_back(self) -> None:
        assert self._ended() == LEFT_ASLEEP

    @pytest.mark.parametrize("said", [{"done": "It is live"}, {"check_again": "3d"}])
    def test_done_or_a_next_look_ends_the_run(self, said: dict[str, str]) -> None:
        assert self._ended(**said) is None

    @pytest.mark.parametrize(
        ("name", "args"),
        [
            (
                "update_tasks",
                {"changes": [{"task_ids": ["t"], "check_again": "3d", "waits_on": "time"}]},
            ),
            ("start_task_when", {"task_id": "t", "start": {"every": "daily"}}),
            ("complete_tasks", {"tasks": [{"task_id": "t", "outcome": "done"}]}),
        ],
    )
    def test_so_does_a_call_that_wakes_or_finishes_it(
        self, name: str, args: dict[str, Any]
    ) -> None:
        assert self._ended(*_call(name, args, "c2")) is None

    @pytest.mark.parametrize(
        ("name", "args"),
        [
            ("start_task_when", {"task_id": "t"}),
            ("bash", {"command": "run", "task_id": "t"}),
            ("update_tasks", {"changes": [{"task_ids": ["t"], "priority": "high"}]}),
        ],
    )
    def test_an_unrelated_edit_is_not_a_next_check(self, name: str, args: dict[str, Any]) -> None:
        assert self._ended(*_call(name, args, "c2")) == LEFT_ASLEEP

    def test_a_failed_next_check_does_not_count(self) -> None:
        failed = _call(
            "update_tasks",
            {"changes": [{"task_ids": ["t"], "check_again": "3d"}]},
            "c2",
            error=True,
        )

        assert self._ended(*failed) == LEFT_ASLEEP


class TestARunOfATaskThatWakesAgain:
    """Seen live: an hourly 'keep after me' task's own run sent the same reminder twice.

    Its recurrence already wakes GAIA, so schedule was rejected as unbacked, the
    completion nudge sent the run back, and it reminded the user again.
    """

    @pytest.mark.parametrize("brief", [TASK_WAKES_AGAIN_BRIEF, TASK_STAYS_BRIEF])
    def test_schedule_is_backed_by_the_wake_the_task_already_has(self, brief: str) -> None:
        assert review_outcome([_briefed(brief), *_finish("schedule", RECORD)]).verified

    def test_done_still_needs_a_work_call(self) -> None:
        review = review_outcome([_briefed(TASK_WAKES_AGAIN_BRIEF), *_finish("done", RECORD)])

        assert review.problem == "done was declared but no work call succeeded"

    def test_a_listening_task_can_be_finished(self) -> None:
        said = {**RECORD, "done": "The reply came"}

        assert review_outcome(
            [_briefed(TASK_WAKES_AGAIN_BRIEF), *READ, *_finish("done", said)]
        ).verified

    def test_one_run_never_finishes_a_task_that_repeats(self) -> None:
        said = {**RECORD, "done": "Today's digest is sent"}

        review = review_outcome([_briefed(TASK_STAYS_BRIEF), *READ, *_finish("done", said)])

        assert review.problem == "this task stays after a run, so its record cannot say done"

    def test_an_unbriefed_run_still_needs_a_task_for_schedule(self) -> None:
        review = review_outcome(
            [
                _task(),
                *_call("send_notification", {"title": "Call mom"}, "c1"),
                *_finish("schedule"),
            ]
        )

        assert review.problem == "schedule was declared but no task of yours was left to wake you"


def _read_call(args: dict[str, Any], *, account: str | None = None) -> tuple[str, dict[str, Any]]:
    """Return a repeated read as it reaches the guard: direct, or through the execute proxy as an account."""
    if account is None:
        return "read_mail", args
    return "execute", {"tool_name": "read_mail", "data": args, "account": account}


def _tool_call(name: str, args: dict[str, Any]) -> ToolCall:
    return {"name": name, "args": args, "id": "c0", "type": "tool_call"}


class TestAnEarlierResult:
    """What a repeated read is answered from, and whether a fold took it out of the thread."""

    def test_a_result_still_in_the_thread_is_not_a_folded_one(self) -> None:
        request = HumanMessage(content="read it", id="request-1")
        other = WorkRecord(request_id="request-1", call=_record_call("other"), result="old")
        live = _answered("read_mail", {"id": "t1"}, "c1", "the thread")
        state = State(messages=[request, *live], work_log=[other])

        assert earlier_result(state, *_read_call({"id": "t1"})) == SavedResult(
            "the thread", folded=False, later_tools=frozenset()
        )

    def test_a_result_a_fold_took_away_is_a_folded_one(self) -> None:
        request = HumanMessage(content="read it", id="request-1")
        folded = WorkRecord(
            request_id="request-1",
            call={"name": "read_mail", "args": {"id": "t1"}, "id": "c0", "type": "tool_call"},
            result="the thread",
        )
        state = State(messages=[request], work_log=[folded])

        assert earlier_result(state, *_read_call({"id": "t1"})) == SavedResult(
            "the thread", folded=True, later_tools=frozenset()
        )
        assert earlier_result(state, *_read_call({"id": "t2"})) is None

    def test_a_read_as_another_account_is_not_the_same_read(self) -> None:
        request = HumanMessage(content="read it", id="request-1")
        work = WorkRecord(
            request_id="request-1",
            call=_tool_call(*_read_call({"id": "t1"}, account="Work")),
            result="the work inbox's thread",
        )
        state = State(messages=[request], work_log=[work])

        assert earlier_result(state, *_read_call({"id": "t1"}, account="Personal")) is None
        assert earlier_result(state, *_read_call({"id": "t1"}, account="Work")) == SavedResult(
            "the work inbox's thread", folded=True, later_tools=frozenset()
        )

    def test_it_names_the_tools_the_run_ran_after_it(self) -> None:
        request = HumanMessage(content="read it", id="request-1")
        folded = WorkRecord(
            request_id="request-1",
            call=_tool_call("read_mail", {"id": "t1"}),
            result="the thread",
        )
        later = _answered("archive_mail", {"id": "t1"}, "c1", "archived")
        state = State(messages=[request, *later], work_log=[folded])

        saved = earlier_result(state, *_read_call({"id": "t1"}))

        assert saved is not None
        assert saved.later_tools == frozenset({"archive_mail"})

    def test_a_read_whose_latest_run_failed_has_no_saved_result(self) -> None:
        request = HumanMessage(content="read it", id="request-1")
        folded = WorkRecord(
            request_id="request-1",
            call=_tool_call("read_mail", {"id": "t1"}),
            result="the thread",
        )
        failed = _call("read_mail", {"id": "t1"}, "c1", error=True)
        state = State(messages=[request, *failed], work_log=[folded])

        assert earlier_result(state, *_read_call({"id": "t1"})) is None

    def test_a_read_that_failed_then_succeeded_has_its_latest_result(self) -> None:
        request = HumanMessage(content="read it", id="request-1")
        failed = _call("read_mail", {"id": "t1"}, "c1", error=True)
        read = _answered("read_mail", {"id": "t1"}, "c2", "the thread")
        state = State(messages=[request, *failed, *read], work_log=[])

        assert earlier_result(state, *_read_call({"id": "t1"})) == SavedResult(
            "the thread", folded=False, later_tools=frozenset()
        )

    def test_a_pointer_stub_is_never_the_saved_result(self) -> None:
        request = HumanMessage(content="read it", id="request-1")
        live = _answered("read_mail", {"id": "t1"}, "c1", "the thread")
        stub = [
            AIMessage(
                content="",
                tool_calls=[{"name": "read_mail", "args": {"id": "t1"}, "id": "c2"}],
            ),
            ToolMessage(
                content="[Loop guard: unchanged; its result is above.]",
                tool_call_id="c2",
                name="read_mail",
                additional_kwargs={LOOP_GUARD_POINTER_KWARG: True},
            ),
        ]
        state = State(messages=[request, *live, *stub], work_log=[])

        assert earlier_result(state, *_read_call({"id": "t1"})) == SavedResult(
            "the thread", folded=False, later_tools=frozenset()
        )


@pytest.mark.parametrize("brief", BRIEFS, ids=["rearm", "wakes again", "stays"])
def test_the_scripted_models_ending_of_a_tasks_run_passes_the_real_gate(brief: str) -> None:
    """The stub drives sim stacks; an ending the gate refuses would send its runs back forever."""
    stub = load_llm_stub_module("directives")
    asked = _briefed(f"[[say:Nothing new.]]\n{brief}")

    end = stub.resolve_response(
        [{"role": "user", "content": asked.content}], frozenset({FINISH_TASK_NAME})
    )

    assert review_outcome([asked, *_call(end.name, end.args, "f")]).verified


class TestAReplyThatSaysNothing:
    """A run that stopped on one had no answer, and the user heard that the work failed."""

    EMPTY = "the reply is empty, so the user would hear that the work failed"

    @staticmethod
    def _stopped_on(content: str | list[str | dict[str, object]]) -> State:
        return State(messages=[_task(), *_call("create_tasks", {}, "c1"), AIMessage(content)])

    @pytest.mark.parametrize(
        "content", ["", "  ", "Empty response from model.", [{"type": "reasoning", "summary": []}]]
    )
    def test_it_does_not_end_the_run(self, content: str | list[str | dict[str, object]]) -> None:
        assert finish_gate(self._stopped_on(content)) == self.EMPTY

    def test_words_beside_the_thinking_do(self) -> None:
        said: list[str | dict[str, object]] = [
            {"type": "reasoning", "summary": []},
            {"type": "text", "text": "Added milk."},
        ]
        assert finish_gate(self._stopped_on(said)) is None

    def test_a_run_with_no_reply_yet_is_judged_by_its_work(self) -> None:
        assert finish_gate(State(messages=[_task()])) == "no work call succeeded"


def _refused_finish(*beside: str) -> list[AnyMessage]:
    calls = [ToolCall(name=n, args={}, id=n) for n in beside]
    finish = ToolCall(name=FINISH_TASK_NAME, args={"result": "r", "outcome": "done"}, id="f")
    return [
        AIMessage("", tool_calls=[*calls, finish]),
        *(ToolMessage("ok", tool_call_id=n, name=n) for n in beside),
        ToolMessage("refused", tool_call_id="f", name=FINISH_TASK_NAME, status="error"),
    ]


@pytest.mark.parametrize(("beside", "declared"), [([], OutcomeState.DONE), (["edit"], None)])
def test_a_refused_finish_still_declares_its_outcome_only_when_it_was_alone(
    beside: list[str], declared: OutcomeState | None
) -> None:
    """Beside other calls its result was written before theirs, so it declares nothing."""
    review = review_outcome(
        [_task(), *_call("search", {}, "c1"), *_refused_finish(*beside)], [], []
    )
    assert review.declared is declared
