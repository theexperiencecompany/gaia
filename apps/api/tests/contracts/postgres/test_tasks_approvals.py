"""A task that asks before it acts: what a yes, a no, silence or ticking it off does next.

The conversation log is pretend (it takes the first decision, as the real one does); the ledger,
the task and its runs are real.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime
from typing import Literal
from unittest.mock import AsyncMock

from pydantic import ValidationError
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.ledger_world import pretend_decisions, pretend_requests
from tests.contracts.postgres.task_world import DAY, HOUR, ME, MINUTE, World
from tests.helpers import present

from app.agents.core.background.todo_run import TodoRunRequest
from app.agents.tools.execute.dispatch import ToolExecutionResult
from app.constants.tasks import RunCause, TaskNeed
from app.db.repositories.approval_ledger import approval_ledger_repository, new_approval_id
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.models.agent_models import AgentConfigurableView
from app.models.conversation_log_models import ApprovalDecided, ApprovalRequested
from app.models.execute_models import DispatchError, DispatchErrorKind
from app.models.hil_models import (
    ApprovalDescription,
    ApprovalDetail,
    ApprovalLedgerDocument,
    ApprovalProposal,
)
from app.models.outbox_models import ApprovalAnswer, TaskAsksWithdrawal
from app.models.task_ask_models import AskAction, LinkAnswer
from app.models.task_models import RunResult, TaskAnswer, TaskRunUpdate
from app.models.typed_answer import TypedAnswer
from app.schemas.tasks import LinkAnswerRequest, TaskCarryingOut, TaskDecideRequest
from app.services.conversation_service import get_or_create_task_conversation
from app.services.hil import ledger_decide
from app.services.hil.describe import describe_call
from app.services.hil.errors import UnknownResumeOwnerError
from app.services.hil.gate import Ask, ask_on_ledger
from app.services.hil.resume import resume_task_after_approval
from app.services.hil.utils import GatedCall
from app.services.hil.when import UserClock
from app.services.question_service import ask_question, open_question_of, resume_with_answer
from app.services.tasks import allowing, ask_cards, asks, reading
from app.services.tasks.engine import agent
from app.services.tasks.engine.starting import run_now
from app.utils.timezone import Timezone
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import analytics_context, worker_context
from shared.py.approvals import ApprovalDecider, ApprovalOutcome

WAITING = RunResult(status="success", summary="Waiting for your approval", is_waiting=True)
DAILY = {"kind": "schedule", "cron": "0 9 * * *"}


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    here = World(pg_engine, datetime.now(UTC))
    await here.move_to(here.zone)
    return here


@pytest.fixture(autouse=True)
def decided() -> Iterator[dict[str, ApprovalDecided]]:
    with pretend_decisions() as taken:
        yield taken


async def _asks(
    world: World,
    task: str,
    summary: str = "Send Sam the quote",
    answered: TypedAnswer | None = None,
    tool_name: str = "GMAIL_SEND_EMAIL",
    **says: str,
) -> str:
    """Start the task and have its run stop to ask before it acts."""
    if task not in await world.running():
        await world.tick()
    approval = await _card(task, summary, answered, tool_name, **says)
    await world.play(task, WAITING)
    return approval


async def _card(
    task: str,
    summary: str = "Send Sam the quote",
    answered: TypedAnswer | None = None,
    tool_name: str = "GMAIL_SEND_EMAIL",
    **says: str,
) -> str:
    chat = await get_or_create_task_conversation(ME, task, "Task")
    return await approval_ledger_repository.register(
        ApprovalProposal(
            conversation_id=chat,
            user_id=ME,
            fingerprint=summary,
            tool_name=tool_name,
            args={"to": "sam@acme.com", **says},
            summary=summary,
            owner_run_type="task",
            owner_id=task,
            answered=answered,
        ),
        new_approval_id(),
    )


async def _row(approval: str) -> ApprovalLedgerDocument:
    row = await approval_ledger_repository.get_by_approval_id(approval)
    assert row is not None
    return row


async def _answer(approval: str, outcome: ApprovalOutcome, feedback: str | None = None) -> bool:
    row = await _row(approval)
    return (
        await ledger_decide._decide(row, outcome, ApprovalDecider.USER, feedback=feedback)
    ).taken


async def _carry_out_what_is_owed(world: World) -> None:
    async with world.db.begin() as connection:
        rows = await connection.execute(
            text("DELETE FROM outbox WHERE effect = 'task_asks' RETURNING payload")
        )
        owed = [TaskAsksWithdrawal.model_validate(row[0]) for row in rows]
    for each in owed:
        await ledger_decide.withdraw_asks_of_finished_task(each)


async def _note_of_next_run(world: World, task: str) -> str:
    return (await _handed_to_next_run(world, task)).note


async def _handed_to_next_run(world: World, task: str) -> TaskAnswer:
    world.now = max(world.now, datetime.now(UTC)) + MINUTE
    await world.tick()
    run = await world.live(task)
    assert run.cause is RunCause.RESUME
    [event] = await task_event_repository.of_run(run.id)
    return TaskAnswer.model_validate(event.payload)


async def _one_off(world: World) -> str:
    task = await world.make({"kind": "at", "run_at": (world.now + MINUTE).isoformat()})
    world.now += 2 * MINUTE
    return task


@pytest.mark.parametrize(("result", "words"), [(WAITING, None), (None, "its words")])
async def test_a_run_that_stopped_to_ask_does_not_show_how_the_task_is_done(
    world: World, result: RunResult | None, words: str | None
) -> None:
    task = await world.make(DAILY)
    run = await run_now(ME, task, world.now)
    await task_run_repository.update(
        run.id, user_id=ME, update=TaskRunUpdate(task_hash="its words")
    )
    await world.play(task, *([result] if result else []))
    stored = await task_run_repository.get(run.id, user_id=ME)
    assert stored is not None and stored.status == "success"
    assert stored.task_hash == words


async def test_a_yes_goes_on_with_exactly_what_was_approved(world: World) -> None:
    task = await _one_off(world)
    approval = await _asks(world, task)
    assert await _answer(approval, ApprovalOutcome.APPROVED)
    handed = await _handed_to_next_run(world, task)
    assert (handed.approval_id, handed.note) == (approval, "Send Sam the quote")


async def test_a_yes_with_a_change_is_the_agents_to_make_with_the_change(world: World) -> None:
    task = await _one_off(world)
    approval = await _asks(world, task)
    await _answer(approval, ApprovalOutcome.APPROVED, "make it 10% cheaper")
    handed = await _handed_to_next_run(world, task)
    assert handed.approval_id is None
    assert f"APPROVAL_READY {approval}: the user approved Send Sam the quote" in handed.note


async def test_what_was_approved_is_done_once_by_code_and_the_agent_is_told_what_came_of_it(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[tuple[str, object]] = []
    briefs: list[str] = []

    async def _dispatch(*, tool_name: str, data: object, **_: object) -> ToolExecutionResult:
        made.append((tool_name, data))
        if tool_name == "SLACK_SEND_MESSAGE":
            error = DispatchError(
                kind=DispatchErrorKind.NOT_CONNECTED, detail="No such channel", hint="Connect it"
            )
            return ToolExecutionResult(ok=False, resolved_name=tool_name, error=error)
        return ToolExecutionResult(ok=True, resolved_name=tool_name, output="sent as m1")

    async def _executor(request: TodoRunRequest) -> None:
        briefs.append(request.task)

    monkeypatch.setattr(ledger_decide, "dispatch_tool", _dispatch)
    monkeypatch.setattr(ledger_decide, "_settle_terminal", AsyncMock())
    monkeypatch.setattr(agent, "run_on_executor", _executor)
    task = await _one_off(world)
    first = await _asks(world, task, "Email Dana")
    second = await _card(task, "Tell the team", tool_name="SLACK_SEND_MESSAGE")
    refused = await _card(task, "Email Omar")
    await _answer(first, ApprovalOutcome.APPROVED)
    await _answer(second, ApprovalOutcome.APPROVED)
    await _answer(refused, ApprovalOutcome.DENIED)

    world.now = max(world.now, datetime.now(UTC)) + MINUTE
    await world.tick()
    run = await world.live(task)
    events = await task_event_repository.of_run(run.id)
    stored = await reading.require_task(ME, task)
    await agent.do_with_agent(stored, run, events)
    sent = [("GMAIL_SEND_EMAIL", {"to": "sam@acme.com"})]
    assert made == [*sent, ("SLACK_SEND_MESSAGE", {"to": "sam@acme.com"})]
    assert "it is done, so do not do it again: Email Dana. Its result: sent as m1" in briefs[0]
    assert "Tell the team. It was tried and this came of it: No such channel" in briefs[0]
    assert "The user did not approve: Email Omar." in briefs[0]

    # The run broke off after the calls and starts over: nothing goes out twice.
    await agent.do_with_agent(stored, run, events)
    assert len(made) == 2
    assert "it is done, so do not do it again: Email Dana." in briefs[1]


async def test_a_run_waits_until_every_call_of_one_yes_is_kept(world: World) -> None:
    """Regression: 240 yeses are kept one by one, and the run left with the first 81 of them."""
    task = await _one_off(world)
    first = await _asks(world, task, "Email Dana")
    second = await _card(task, "Email Raj")
    await approval_ledger_repository.hold_answer([first, second])
    await _answer(first, ApprovalOutcome.APPROVED)
    world.now = max(world.now, datetime.now(UTC)) + MINUTE
    await world.tick()
    assert await world.running() == []

    await _answer(second, ApprovalOutcome.APPROVED)
    world.now += MINUTE
    await world.tick()
    run = await world.live(task)
    assert len(await task_event_repository.of_run(run.id)) == 2


async def test_answers_given_together_go_on_in_one_run_and_typed_words_in_their_own(
    world: World,
) -> None:
    task = await _one_off(world)
    first = await _asks(world, task, "Email Dana")
    second, refused = await _card(task, "Email Raj"), await _card(task, "Email Omar")
    changed = await _card(task, "Email Mei")
    await _answer(first, ApprovalOutcome.APPROVED)
    await _answer(second, ApprovalOutcome.APPROVED)
    await _answer(changed, ApprovalOutcome.DENIED, "make it shorter")
    await _answer(refused, ApprovalOutcome.DENIED)

    world.now = max(world.now, datetime.now(UTC)) + MINUTE
    await world.tick()
    run = await world.live(task)
    taken = await task_event_repository.of_run(run.id)
    assert [event.event_key for event in taken] == [
        f"approval:{each}" for each in (first, second, refused)
    ]
    await world.play(task, WAITING)
    assert 'wrote: "make it shorter".' in await _note_of_next_run(world, task)


async def test_hundreds_of_calls_are_one_ask_and_hide_no_other_task(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: 200 rows were read for all tasks together, so 240 mails showed 200 and nothing else asked."""
    monkeypatch.setattr(asks, "logged_requests", AsyncMock(return_value={}))
    big, other = await _one_off(world), await _one_off(world)
    for number in range(205):
        await _card(big, f"Email number {number}")
    await _card(other, "Email Ana")
    asked = {task.id: task.ask for task in (await reading.list_tasks(ME, world.zone)).tasks}
    assert len(present(asked[big]).actions) == 205
    assert len(present(asked[other]).actions) == 1


async def test_one_yes_to_many_calls_is_one_run_that_says_how_far_it_is(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: 240 yeses became five runs of 50, and each wrote to the user."""
    seen: list[TaskCarryingOut | None] = []
    briefs: list[str] = []

    async def _dispatch(*, tool_name: str, **_: object) -> ToolExecutionResult:
        seen.append((await reading.get_task(ME, task)).carrying_out)
        return ToolExecutionResult(ok=True, resolved_name=tool_name, output="sent " * 200)

    async def _executor(request: TodoRunRequest) -> None:
        briefs.append(request.task)

    monkeypatch.setattr(ledger_decide, "dispatch_tool", _dispatch)
    monkeypatch.setattr(ledger_decide, "_settle_terminal", AsyncMock())
    monkeypatch.setattr(agent, "run_on_executor", _executor)
    task = await _one_off(world)
    first = await _asks(world, task, "Email number 0")
    calls = [first, *[await _card(task, f"Email number {number}") for number in range(1, 60)]]
    for call in calls:
        await _answer(call, ApprovalOutcome.APPROVED)

    world.now = max(world.now, datetime.now(UTC)) + MINUTE
    await world.tick()
    run = await world.live(task)
    events = await task_event_repository.of_run(run.id)
    assert len(events) == 60
    await agent.do_with_agent(await reading.require_task(ME, task), run, events)
    assert seen[0] == TaskCarryingOut(done=0, of=60, are_mails=True)
    assert seen[-1] == TaskCarryingOut(done=59, of=60, are_mails=True)
    assert (await reading.get_task(ME, task)).carrying_out is None
    # What the model reads does not grow with the list.
    assert "60 calls" in briefs[0]
    assert len(briefs[0]) < 6000


@pytest.mark.parametrize(
    ("outcome", "feedback", "goes_on_with"),
    [
        (ApprovalOutcome.APPROVED, None, "The one on Hill Road"),
        (ApprovalOutcome.DENIED, "Use the other address", "Use the other address"),
        (ApprovalOutcome.DENIED, None, None),
        (ApprovalOutcome.EXPIRED, None, None),
    ],
)
async def test_what_they_typed_goes_on_with_the_run_a_yes_resumes_and_is_kept_nowhere_else(
    world: World, outcome: ApprovalOutcome, feedback: str | None, goes_on_with: str | None
) -> None:
    task = await _one_off(world)
    typed = TypedAnswer(question="Which flat?", words="The one on Hill Road")
    approval = await _asks(world, task, answered=typed)
    assert (await _row(approval)).answered == typed
    await _answer(approval, outcome, feedback)
    handed = (await _handed_to_next_run(world, task)).answered
    assert (handed and handed.words) == goes_on_with
    assert (await _row(approval)).answered is None


async def test_two_taps_on_approve_start_one_run(world: World) -> None:
    task = await _one_off(world)
    approval = await _asks(world, task)
    assert await _answer(approval, ApprovalOutcome.APPROVED)
    assert not await _answer(approval, ApprovalOutcome.APPROVED)
    await _note_of_next_run(world, task)
    await world.play(task)
    before = len(await world.runs(task))
    world.now += HOUR
    await world.tick()
    assert len(await world.runs(task)) == before


async def test_a_no_with_words_is_followed_not_sent_anyway(world: World) -> None:
    task = await _one_off(world)
    approval = await _asks(world, task)
    await _answer(approval, ApprovalOutcome.DENIED, "make it 10% cheaper first")
    note = await _note_of_next_run(world, task)
    assert note.startswith("You asked to do this: Send Sam the quote.")
    assert 'did not say yes and wrote: "make it 10% cheaper first". It was not done.' in note


async def test_a_plain_no_to_a_daily_task_waits_for_tomorrow(world: World) -> None:
    task = await world.make(DAILY)
    trigger = await world.trigger(task)
    assert trigger.next_fire_at is not None
    world.now = trigger.next_fire_at
    approval = await _asks(world, task)
    await _answer(approval, ApprovalOutcome.DENIED)
    runs = len(await world.runs(task))
    world.now += HOUR
    await world.tick()
    assert len(await world.runs(task)) == runs
    world.now += DAY
    await world.tick()
    assert len(await world.runs(task)) == runs + 1


async def test_a_plain_no_to_a_one_off_still_lets_it_finish_the_rest(world: World) -> None:
    task = await _one_off(world)
    approval = await _asks(world, task)
    await _answer(approval, ApprovalOutcome.DENIED)
    assert "must not be tried another way" in await _note_of_next_run(world, task)


async def test_an_approval_nobody_answered_lets_the_task_go_on_without_it(world: World) -> None:
    task = await _one_off(world)
    approval = await _asks(world, task)
    assert await ledger_decide.expire_ledger_approval(await _row(approval))
    assert "never answered" in await _note_of_next_run(world, task)


async def test_ticking_a_task_off_takes_its_card_back(world: World) -> None:
    """You sent the quote yourself and ticked it off: the card stayed, and a yes to it did nothing."""
    task = await _one_off(world)
    approval = await _asks(world, task)
    assert (await asks.asks_of(ME, datetime.now(UTC)))[task].id == approval
    await world.change(task, is_done=True)
    await _carry_out_what_is_owed(world)
    assert (await _row(approval)).outcome is ApprovalOutcome.WITHDRAWN
    assert not await _answer(approval, ApprovalOutcome.APPROVED)
    world.now += HOUR
    assert await world.tick() == 0


def _logged(approval: str, detail: ApprovalDetail) -> ApprovalRequested:
    return ApprovalRequested(
        id=f"approval:{approval}",
        task_id="t1",
        approval_id=approval,
        description=ApprovalDescription(action="Do it", headline="Do it", details=[detail]),
    )


async def test_a_call_that_waits_for_a_yes_is_asked_in_its_cards_own_words(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = await _one_off(world)
    approval = await _asks(world, task, "Email sam@acme.com about “Quote”")
    detail = ApprovalDetail(label="Message", value="Here is the quote.", expandable=True)
    requests = AsyncMock(return_value={approval: _logged(approval, detail)})
    monkeypatch.setattr(asks, "logged_requests", requests)

    ask = (await asks.asks_of(ME, datetime.now(UTC)))[task]

    headline = "Email sam@acme.com about “Quote”"
    assert (ask.kind, ask.happened, ask.prompt) == (TaskNeed.APPROVAL, None, f"{headline}?")
    assert ask.actions == [AskAction(id=approval, headline=headline, app="gmail", details=[detail])]
    row = await _row(approval)
    requests.assert_awaited_once_with(row.conversation_id, ME, [approval])


@pytest.mark.parametrize(
    ("tools", "happened"),
    [
        (("GMAIL_SEND_DRAFT", "GMAIL_REPLY_TO_THREAD"), "2 emails are ready to send."),
        (("GMAIL_SEND_DRAFT", "SLACK_SEND_MESSAGE"), "GAIA wants to do 2 things."),
    ],
)
async def test_several_calls_a_task_stopped_at_are_one_ask_and_each_is_answered_by_itself(
    world: World, tools: tuple[str, str], happened: str
) -> None:
    task = await _one_off(world)
    first = await _asks(world, task, "Email Dana", tool_name=tools[0])
    second = await _card(task, "Tell Raj", tool_name=tools[1])

    (row,) = await reading.rows_of(ME, [await reading.require_task(ME, task)])
    ask = present(row.ask)
    assert (ask.happened, ask.prompt, ask.because) == (
        happened,
        "Check them?",
        None,
    )
    assert [(each.id, each.headline) for each in ask.actions] == [
        (first, "Email Dana"),
        (second, "Tell Raj"),
    ]

    assert await _answer(first, ApprovalOutcome.APPROVED)
    left = (await asks.asks_of(ME, datetime.now(UTC)))[task]
    assert (left.happened, left.prompt, [each.id for each in left.actions]) == (
        None,
        "Tell Raj?",
        [second],
    )


async def test_only_the_finished_tasks_cards_are_taken_back(world: World) -> None:
    done, other = await _one_off(world), await _one_off(world)
    gone, kept = await _asks(world, done), await _asks(world, other)
    await world.change(done, is_done=True)
    await _carry_out_what_is_owed(world)
    assert (await _row(gone)).outcome is ApprovalOutcome.WITHDRAWN
    assert (await _row(kept)).outcome is None


async def test_a_task_opened_again_at_once_keeps_its_card(world: World) -> None:
    """Ticked by mistake and undone a second later: the ask is still wanted."""
    task = await _one_off(world)
    approval = await _asks(world, task)
    await world.change(task, is_done=True)
    await world.change(task, is_done=False)
    await _carry_out_what_is_owed(world)
    assert (await _row(approval)).outcome is None
    assert await _answer(approval, ApprovalOutcome.APPROVED)
    assert (await _handed_to_next_run(world, task)).approval_id == approval


async def test_an_ask_made_after_the_task_was_ticked_off_is_taken_back_too(world: World) -> None:
    """The run was still going when you ticked it off, and only then stopped to ask."""
    task = await _one_off(world)
    await world.tick()
    await world.change(task, is_done=True)
    await _carry_out_what_is_owed(world)
    approval = await _card(task)
    await world.play(task, WAITING)
    await _carry_out_what_is_owed(world)
    assert (await _row(approval)).outcome is ApprovalOutcome.WITHDRAWN


async def test_ticking_a_task_off_closes_its_question(world: World) -> None:
    task = await _one_off(world)
    await world.tick()
    chat = await get_or_create_task_conversation(ME, task, "Task")
    asked = await ask_question(
        AgentConfigurableView(
            execution_mode="background",
            task_run_id="run",
            active_task_id=task,
            conversation_id=chat,
            user_id=ME,
        ),
        ME,
        "Which Sam?",
        about="the recipient",
    )
    assert asked is not None
    await world.play(task, WAITING)
    await world.change(task, is_done=True)
    assert await open_question_of(ME, asked.waiter, task) is None
    assert not await resume_with_answer(asked, "Sam Lee", "reply")


async def test_a_subtasks_card_goes_with_its_parent(world: World) -> None:
    parent = await world.make()
    child = await world.make(
        {"kind": "at", "run_at": (world.now + MINUTE).isoformat()}, parent_id=parent
    )
    world.now += 2 * MINUTE
    approval = await _asks(world, child)
    await world.change(parent, is_done=True)
    await _carry_out_what_is_owed(world)
    assert (await _row(approval)).outcome is ApprovalOutcome.WITHDRAWN


async def test_a_paused_tasks_card_still_works(world: World) -> None:
    task = await world.make(DAILY)
    trigger = await world.trigger(task)
    assert trigger.next_fire_at is not None
    world.now = trigger.next_fire_at
    approval = await _asks(world, task)
    await world.change(task, is_paused=True)
    await _carry_out_what_is_owed(world)
    assert await _answer(approval, ApprovalOutcome.APPROVED)
    assert (await _handed_to_next_run(world, task)).approval_id == approval


async def test_a_yes_for_something_that_is_no_task_fails_loud(
    world: World, decided: dict[str, ApprovalDecided]
) -> None:
    task = await _one_off(world)
    row = (await _row(await _card(task))).model_copy(update={"owner_run_type": "todo"})
    yes = ApprovalDecided(
        id="d", approval_id=row.approval_id, outcome=ApprovalOutcome.APPROVED, decider=None
    )
    with pytest.raises(UnknownResumeOwnerError):
        await resume_task_after_approval(row, yes)


async def _in_the_app(task_id: str, ids: list[str], words_for: dict[str, str]) -> None:
    request = TaskDecideRequest(approval_ids=ids, decision="approve", words_for=words_for)
    await allowing.answer_soon(ME, task_id, request)


async def _from_the_phone(task_id: str, ids: list[str], words_for: dict[str, str]) -> None:
    request = LinkAnswerRequest(answer=LinkAnswer.YES, approval_ids=ids, words_for=words_for)
    await ask_cards.answer_card(ME, task_id, request, "UTC")


@pytest.mark.parametrize("say_yes", [_in_the_app, _from_the_phone])
async def test_each_of_several_goes_out_in_the_words_the_user_gave_it(
    world: World,
    say_yes: Callable[[str, list[str], dict[str, str]], Awaitable[None]],
) -> None:
    task = await _one_off(world)
    first = await _asks(world, task, "Email Dana", body="Hi Dana")
    second = await _card(task, "Email Raj", body="Hi Raj")
    with analytics_context(worker_context(Trigger.INTERACTIVE)):
        await say_yes(task, [first, second], {second: "Hi Raj!"})
    async with world.db.begin() as connection:
        (payload,) = await connection.scalars(
            text("DELETE FROM outbox WHERE effect = 'approval_answer' RETURNING payload")
        )
    await allowing.give_held_answer(ApprovalAnswer.model_validate(payload))
    assert [(await _row(each)).args["body"] for each in (first, second)] == ["Hi Dana", "Hi Raj!"]
    assert [(await _row(each)).outcome for each in (first, second)] == ["approved", "approved"]


@pytest.mark.parametrize(
    "fields",
    [
        {"approval_ids": ["a", "b"], "words": "Hi"},
        {"approval_ids": ["a"], "decision": "deny", "words": "Hi"},
        {"approval_ids": ["a"], "decision": "deny", "words_for": {"a": "Hi"}},
        {"approval_ids": ["a"], "words_for": {"b": "Hi"}},
    ],
)
def test_own_words_go_only_with_a_yes_to_what_they_are_for(fields: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        TaskDecideRequest.model_validate({"decision": "approve", **fields})


@pytest.mark.parametrize(
    "fields",
    [
        {"answer": "say"},
        {"answer": "yes", "approval_ids": ["a", "b"], "words": "Hi"},
        {"answer": "no", "approval_ids": ["a"], "words_for": {"a": "Hi"}},
        {"answer": "yes", "approval_ids": ["a"], "words_for": {"b": "Hi"}},
    ],
)
def test_words_from_the_phone_go_only_with_what_they_are_for(fields: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        LinkAnswerRequest.model_validate(fields)


@pytest.mark.parametrize("owner", ["task", None])
async def test_what_a_task_asks_waits_until_it_is_answered_and_a_chat_only_for_hours(
    world: World, owner: Literal["task"] | None
) -> None:
    """Regression: a yes asked for late in the evening was gone by the morning."""
    task = await world.make()
    chat = await get_or_create_task_conversation(ME, task, "Task")
    call = GatedCall(name="GMAIL_SEND_EMAIL", id="c1", args={"recipient_email": "sam@acme.com"})
    ask = Ask(
        proposal=ApprovalProposal(
            conversation_id=chat,
            user_id=ME,
            fingerprint="f",
            tool_name=call.name,
            args=call.args,
            owner_run_type=owner,
            owner_id=task if owner else None,
        ),
        task_id="work",
        call=call,
        description=describe_call(
            call.name, call.args, "Gmail", clock=UserClock.current(Timezone.utc())
        ),
        integration_name="Gmail",
        stream_id="stream",
        background=True,
    )
    with pretend_requests() as logged:
        asked = await ask_on_ledger(ask)
    assert isinstance(asked, str)
    assert (logged[asked].expires_at is None) == (owner == "task")
