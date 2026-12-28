"""ask_user keeps the run's question, the event that may answer it, and tells the user once."""

from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
import pytest

from app.agents.tools import ask_user_tool
from app.agents.tools.ask_user_tool import AskUserArgs, ask_user, asks_user
from app.constants.waits import WaitCondition, WaiterKind
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.todos import todo_repository
from app.models.agent_config import AgentConfigurableView
from app.models.wait_models import WaitDocument

USER = "6812f0b3c9a14e2b7d5a91cc"
CONFIG: RunnableConfig = {
    "configurable": {
        "user_id": USER,
        "conversation_id": "todo-chat",
        "execution_mode": "background",
        "active_todo_id": "todo-1",
        "stream_id": "stream-1",
    },
    "metadata": {"user_id": USER},
}

KEPT = WaitDocument(
    id="60c5590f72eef292f9545afc",
    user_id=USER,
    condition=WaitCondition.QUESTION_ANSWERED,
    subject_id="todo-chat",
    subject_name="Which database? Tasks or Projects?",
    waiter=WaiterKind.TODO,
    waiter_id="todo-1",
    created_at=datetime(2026, 12, 5, tzinfo=UTC),
)


@pytest.fixture
def seams() -> Iterator[SimpleNamespace]:
    with (
        patch.object(ask_user_tool, "ask_question", AsyncMock(return_value=KEPT)) as ask,
        patch.object(ask_user_tool, "wait_for_user", AsyncMock()) as wait,
        patch.object(ask_user_tool, "notify_question_pending", AsyncMock()) as notify,
        patch.object(
            approval_ledger_repository,
            "find_waiting_from_run",
            AsyncMock(return_value=None),
            # create=True: the regression lane runs this suite against a base without the read.
            create=True,
        ) as waiting,
        patch.object(
            todo_repository, "get", AsyncMock(return_value=SimpleNamespace(hidden=False))
        ) as todo,
    ):
        yield SimpleNamespace(ask=ask, wait=wait, notify=notify, waiting=waiting, todo=todo)


async def _ask(**args: object) -> ToolMessage:
    result = await ask_user.ainvoke(
        {"type": "tool_call", "name": "ask_user", "id": "call-1", "args": {"so_far": "", **args}},
        config=CONFIG,
    )
    assert isinstance(result, ToolMessage)
    return result


class TestAskUser:
    async def test_a_run_the_user_never_sees_asks_them_nothing(
        self, seams: SimpleNamespace
    ) -> None:
        seams.todo.return_value = SimpleNamespace(hidden=True)

        asked = await _ask(question="Which database?", about="Notion")

        assert asked.status == "error"
        assert "nobody to ask" in str(asked.content)
        seams.ask.assert_not_awaited()
        seams.notify.assert_not_awaited()

    @pytest.mark.parametrize("missing", ["conversation_id", "stream_id"])
    async def test_a_run_it_cannot_place_is_not_looked_up_for_approvals(
        self, seams: SimpleNamespace, missing: str
    ) -> None:
        placed = {**CONFIG["configurable"], missing: None}
        result = await ask_user.ainvoke(
            {
                "type": "tool_call",
                "name": "ask_user",
                "id": "call-1",
                "args": {"so_far": "", "question": "Which database?", "about": "Notion"},
            },
            config={**CONFIG, "configurable": placed},
        )

        assert isinstance(result, ToolMessage)
        seams.waiting.assert_not_awaited()

    @pytest.mark.regression
    async def test_a_run_waiting_on_its_own_approval_asks_nothing_more(
        self, seams: SimpleNamespace
    ) -> None:
        """Regression: a WHOOP todo run asked "Please approve the pending…" beside its own approval notice."""
        seams.waiting.return_value = SimpleNamespace(summary="Connect “WHOOP MCP”")

        asked = await _ask(question="Please approve the pending WHOOP connection", about="WHOOP")

        assert asked.status == "error"
        assert asked.content == (
            "The user was already asked to approve Connect “WHOOP MCP”; that ask is this run's "
            "question. Do not ask about it again: finish, saying the run waits on it."
        )
        seams.waiting.assert_awaited_once_with("todo-chat", "stream-1")
        seams.ask.assert_not_awaited()
        seams.notify.assert_not_awaited()

    async def test_the_question_is_kept_for_the_runs_owner_told_once_and_is_the_result(
        self, seams: SimpleNamespace
    ) -> None:
        asked = await _ask(
            question="Which database?", about="Notion", choices=["Tasks", "Projects"]
        )

        worded = "Which database? Tasks or Projects?"
        assert (asked.status, asked.content) == ("success", worded)
        run, user, question = seams.ask.await_args.args
        assert isinstance(run, AgentConfigurableView)
        assert (run.active_todo_id, user, question) == ("todo-1", USER, worded)
        # What it is about and what it offered are kept with it: an answer is checked against them.
        assert seams.ask.await_args.kwargs == {
            "about": "Notion",
            "choices": ["Tasks", "Projects"],
            "connects_integration": None,
        }
        seams.notify.assert_awaited_once_with(KEPT, None)
        seams.wait.assert_not_awaited()

    async def test_what_the_run_already_has_reaches_the_user_before_the_question(
        self, seams: SimpleNamespace
    ) -> None:
        asked = await _ask(
            so_far="Best free sights: Alfama and Senhora do Monte.\n",
            question="Which airport do you leave from?",
            about="Lisbon trip",
        )

        assert asked.content == (
            "Best free sights: Alfama and Senhora do Monte.\n\nWhich airport do you leave from?"
        )
        # Only the question is kept as what waits: an answer is checked against it alone.
        assert seams.ask.await_args.args[2] == "Which airport do you leave from?"

    async def test_naming_an_integration_waits_on_its_connection_too(
        self, seams: SimpleNamespace
    ) -> None:
        await _ask(question="Connect Notion?", about="Notion", resume_when_connected="Notion")

        # The wait it keeps for the connection is queued with the question for the ask batch.
        seams.notify.assert_awaited_once_with(KEPT, seams.wait.return_value)
        # The question is kept as the one that rides with that sign-in, and no other question is.
        assert seams.ask.await_args.kwargs["connects_integration"] == "notion"
        run, user, condition, subject, name = seams.wait.await_args.args
        assert run is seams.ask.await_args.args[0]
        assert (user, condition, subject, name) == (
            USER,
            WaitCondition.INTEGRATION_CONNECTED,
            "notion",
            "Notion",
        )

    async def test_an_unknown_integration_is_refused_before_anything_is_kept(
        self, seams: SimpleNamespace
    ) -> None:
        asked = await _ask(question="Connect it?", about="it", resume_when_connected="not-a-thing")

        assert asked.status == "error"
        assert asked.content == (
            "Unknown integration id 'not-a-thing'. Pass the id the integration error named, "
            "or leave resume_when_connected out."
        )
        seams.ask.assert_not_awaited()
        seams.notify.assert_not_awaited()

    async def test_a_run_with_nobody_to_ask_is_told_to_finish_instead(
        self, seams: SimpleNamespace
    ) -> None:
        seams.ask.return_value = None

        asked = await _ask(question="Which database?", about="Notion")

        assert asked.status == "error"
        assert asked.content == (
            "This run has nobody to ask. Finish with finish_task and say in the result what "
            "is missing."
        )
        seams.notify.assert_not_awaited()

    @pytest.mark.parametrize("choices", [["   "], ["Work", ""]])
    async def test_a_blank_choice_is_refused_before_anything_is_kept(
        self, seams: SimpleNamespace, choices: list[str]
    ) -> None:
        """Review on #2278: a blank choice was kept, and then no answer could match it."""
        asked = await _ask(question="Which calendar?", about="Google Calendar", choices=choices)

        assert (asked.status, asked.content) == (
            "error",
            "Each choice needs words; leave out the blank one.",
        )
        seams.ask.assert_not_awaited()

    async def test_choices_are_kept_as_shown(self, seams: SimpleNamespace) -> None:
        await _ask(question="Which calendar?", about="Google Calendar", choices=[" Work ", "Home"])

        assert seams.ask.await_args.kwargs["choices"] == ["Work", "Home"]

    @pytest.mark.parametrize("question", ["", "   \n "])
    async def test_a_question_with_no_words_is_refused_before_anything_is_kept(
        self, seams: SimpleNamespace, question: str
    ) -> None:
        asked = await _ask(question=question, about="Notion")

        assert (asked.status, asked.content) == (
            "error",
            "Ask one concrete question; this one has no words.",
        )
        seams.ask.assert_not_awaited()

    async def test_a_question_that_could_not_be_delivered_is_withdrawn_and_the_run_fails(
        self, seams: SimpleNamespace
    ) -> None:
        seams.notify.side_effect = RuntimeError("notifications down")
        with (
            patch("app.agents.tools.ask_user_tool.wait_repository.take", AsyncMock()) as withdrawn,
            pytest.raises(RuntimeError, match="notifications down"),
        ):
            await _ask(question="Which database?", about="Notion")

        withdrawn.assert_awaited_once_with(KEPT)

    async def test_an_undelivered_question_withdraws_the_connection_it_queued_with_it(
        self, seams: SimpleNamespace
    ) -> None:
        seams.notify.side_effect = RuntimeError("notifications down")
        with (
            patch("app.agents.tools.ask_user_tool.wait_repository.take", AsyncMock()) as withdrawn,
            pytest.raises(RuntimeError, match="notifications down"),
        ):
            await _ask(question="Connect Notion?", about="Notion", resume_when_connected="Notion")

        assert [call.args[0] for call in withdrawn.await_args_list] == [
            KEPT,
            seams.wait.return_value,
        ]


class TestAsksUser:
    def test_a_turn_that_asks_ends_the_run(self) -> None:
        turn = AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "ask_user",
                    "args": {"question": "Which one?", "about": "Notion"},
                    "id": "a1",
                }
            ],
        )

        assert asks_user(turn, {}) == AskUserArgs(question="Which one?", about="Notion")

    @pytest.mark.parametrize(
        "calls",
        [
            [{"name": "plan_tasks", "args": {}, "id": "p1"}],
            [{"name": "ask_user", "args": {"question": ""}, "id": "a1"}],
        ],
        ids=["no-ask", "empty-question"],
    )
    def test_a_turn_without_a_valid_ask_goes_on(self, calls: list[dict[str, Any]]) -> None:
        assert asks_user(AIMessage(content="", tool_calls=calls), {}) is None


@pytest.mark.parametrize(
    ("choices", "worded"),
    [
        (["Work", "Personal"], "Which calendar? Work or Personal?"),
        (["Work", "Personal", "Family"], "Which calendar? Work, Personal or Family?"),
        (["  Work ", "Personal"], "Which calendar? Work or Personal?"),
        (["Work"], "Which calendar? Work?"),
        (None, "Which calendar?"),
    ],
)
def test_choices_read_as_part_of_the_question(choices: list[str] | None, worded: str) -> None:
    assert (
        AskUserArgs(question="Which calendar?", about="Google Calendar", choices=choices).worded
        == worded
    )
