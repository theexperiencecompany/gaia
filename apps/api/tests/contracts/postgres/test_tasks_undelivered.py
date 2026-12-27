"""Mails the user said yes to that reached nobody: the task stays open, says which, and asks where they should go.

The conversation log, Gmail and GAIA's agent are pretend; the ledger, the gate's own asking, the
task and its runs are real.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.ledger_world import pretend_decisions, pretend_requests
from tests.contracts.postgres.task_world import ME, MINUTE, World
from tests.helpers import present

from app.agents.core.background.todo_run import FinishedTodoRun, TodoRunRequest
from app.agents.tools.execute.dispatch import ToolExecutionResult
from app.constants.tasks import AskGroup, MailFate, RunCause, TaskNeed, TaskState
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.task_events import task_event_repository
from app.models.app_event_models import AppEvent
from app.models.execute_models import DispatchError, DispatchErrorKind
from app.models.hil_models import ApprovalProposal
from app.models.task_ask_models import LinkAnswer
from app.models.task_models import RunResult, TaskAnswer
from app.models.task_record_models import RunRecord
from app.models.workflow_models import TriggerType
from app.schemas.tasks import LinkAnswerRequest, TaskAskResponse, TaskResponse
from app.services.conversation_service import get_or_create_task_conversation
from app.services.hil import ledger_decide
from app.services.hil.describe import describe_call
from app.services.hil.gate import Ask, ask_on_ledger
from app.services.hil.second_try import is_a_second_try
from app.services.hil.utils import GatedCall
from app.services.hil.when import UserClock
from app.services.tasks import ask_cards, instead, new_address, reading
from app.services.tasks.engine import agent
from app.services.tasks.engine.finishing import finish
from app.services.tasks.engine.hearing import hear
from app.services.tasks.resending import leave_out
from app.utils.timezone import Timezone
from shared.py.approvals import ApprovalDecider, ApprovalOutcome
from shared.py.conversation_wire import ReplyOutcome

PEOPLE = ("rohan", "ana", "mei", "jonas", "priya")
JONAS = "jonas@erstmarkt.example"
MAILER = "Mail Delivery Subsystem <mailer-daemon@googlemail.com>"
NO_SUCH = "550 5.1.1 The email account that you tried to reach does not exist."


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture(autouse=True)
def every_domain_takes_mail(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(new_address, "validate_email", MagicMock())


def _address(who: str) -> str:
    return JONAS if who == "jonas" else f"{who}@fund.example"


@dataclass
class Round:
    """A task that wrote to five investors, one mail each, and what Gmail does with them."""

    world: World
    task: str = ""
    refuses: dict[str, DispatchError] = field(default_factory=dict)
    #: Everything Gmail was asked to send, by who it goes to.
    sent: list[str] = field(default_factory=list)
    #: What each of GAIA's runs was told.
    briefs: list[str] = field(default_factory=list)
    record: dict[str, object] = field(default_factory=lambda: {"done": "They are out"})

    async def dispatch(
        self, *, tool_name: str, data: Mapping[str, object], **_: object
    ) -> ToolExecutionResult:
        to = str(data["recipient_email"])
        if to in self.refuses:
            return ToolExecutionResult(ok=False, resolved_name=tool_name, error=self.refuses[to])
        self.sent.append(to)
        return ToolExecutionResult(
            ok=True, resolved_name=tool_name, output={"id": to, "threadId": f"thread-{to}"}
        )

    async def executor(self, request: TodoRunRequest) -> FinishedTodoRun:
        self.briefs.append(request.task)
        return FinishedTodoRun(
            run_id=request.todo_run.run_id,
            todo_id=self.task,
            user_id=ME,
            conversation_id=request.conversation_id,
            trigger_type=TriggerType.SCHEDULE,
            result_text="Done.",
            write_up="Done.",
            reply=ReplyOutcome.ANSWERED,
            record=RunRecord.model_validate({"log": "Sent", "now_true": "Sent", **self.record}),
        )

    async def ask(self, name: str, to: str, run: str = "round-1") -> str:
        """Have a run of GAIA's stop at one mail, as its gate does."""
        args: dict[str, object] = {
            "recipient_email": to,
            "subject": "Seed round",
            "body": f"Hi {name},\n\nwould 20 minutes next week work?\n\nLena",
        }
        chat = await get_or_create_task_conversation(ME, self.task, "Seed round outreach")
        clock = UserClock.current(Timezone.utc())
        description = describe_call("GMAIL_SEND_EMAIL", args, "Gmail", clock=clock)
        asked = await ask_on_ledger(
            Ask(
                proposal=ApprovalProposal(
                    conversation_id=chat,
                    user_id=ME,
                    fingerprint=f"{to}:{len(self.sent)}",
                    tool_name="GMAIL_SEND_EMAIL",
                    args=args,
                    summary=description.headline,
                    owner_run_type="task",
                    owner_id=self.task,
                    proposing_run_id=run,
                ),
                task_id="work",
                call=GatedCall(name="GMAIL_SEND_EMAIL", id="c1", args=args),
                description=description,
                integration_name="Gmail",
                stream_id="stream",
                background=True,
            )
        )
        assert isinstance(asked, str)
        return asked

    async def answer(self, *approvals: str, yes: bool = True) -> None:
        for each in approvals:
            row = present(await approval_ledger_repository.get_by_approval_id(each))
            outcome = ApprovalOutcome.APPROVED if yes else ApprovalOutcome.DENIED
            await ledger_decide._decide(row, outcome, ApprovalDecider.USER)

    async def goes_on(self) -> None:
        """Have the run that answers or a notice owe be done by GAIA's agent, once its time has come."""
        self.world.now = max(self.world.now, datetime.now(UTC)) + 2 * MINUTE
        await self.world.tick()
        run = await self.world.live(self.task)
        events = await task_event_repository.of_run(run.id)
        task = await reading.require_task(ME, self.task)
        result = present(await agent.do_with_agent(task, run, events))
        await finish(run, result, self.world.now)

    async def comes_back(self, thread: str, said: str = NO_SUCH, **fields: object) -> int:
        event = AppEvent(
            trigger_name="gmail_new_message",
            payload={
                "sender": MAILER,
                "subject": "Delivery Status Notification (Failure)",
                "message_text": said,
                "thread_id": thread,
                **fields,
            },
            key=f"notice-{thread}",
            user_id=ME,
        )
        return await hear(event, datetime.now(UTC))

    async def row(self) -> TaskResponse:
        page = await reading.list_tasks(ME, "UTC")
        [row] = [each for each in page.tasks if each.id == self.task]
        return row

    async def asks(self) -> TaskAskResponse:
        return present((await self.row()).ask)

    async def owed(self) -> list[Mapping[str, object]]:
        async with self.world.db.connect() as connection:
            rows = await connection.execute(
                text("SELECT payload FROM outbox WHERE effect = 'task_message' ORDER BY seq")
            )
            return [dict(row[0]) for row in rows]


@pytest.fixture
async def outreach(
    pg_engine: AsyncEngine, make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> Round:
    await make_user(ME)
    world = World(pg_engine, datetime.now(UTC))
    here = Round(world)
    monkeypatch.setattr(ledger_decide, "dispatch_tool", here.dispatch)
    monkeypatch.setattr(agent, "run_on_executor", here.executor)
    monkeypatch.setattr(agent, "deliver", AsyncMock(return_value=None))
    return here


@pytest.fixture(autouse=True)
def pretend_log() -> Iterator[None]:
    with pretend_decisions(), pretend_requests():
        yield


async def _sends_to_all(here: Round) -> list[str]:
    """Have the user say yes to all five, and GAIA send them and say that it is done."""
    world = here.world
    here.task = await world.make(
        {"kind": "at", "run_at": (world.now + MINUTE).isoformat()}, title="Seed round outreach"
    )
    world.now += 2 * MINUTE
    await world.tick()
    asked = [await here.ask(who.capitalize(), _address(who)) for who in PEOPLE]
    await world.play(here.task, RunResult(status="success", is_waiting=True))
    await here.answer(*asked)
    await here.goes_on()
    return asked


def _error(detail: str, kind: DispatchErrorKind = DispatchErrorKind.INVALID_ARGS) -> DispatchError:
    return DispatchError(kind=kind, detail=detail, hint="")


# ---- which one, and why ----


async def test_a_mail_gmail_refuses_keeps_the_task_open_and_heads_the_whole_list(
    outreach: Round,
) -> None:
    outreach.refuses[JONAS] = _error("Invalid To header")
    asked = await _sends_to_all(outreach)

    row = await outreach.row()
    ask = present(row.ask)

    assert (row.state, row.needs, ask.group) == (
        TaskState.WAITING,
        TaskNeed.UNDELIVERED,
        AskGroup.FIX,
    )
    assert (ask.happened, ask.because, ask.prompt) == (
        "4 went out. Jonas's didn't go out.",
        "The address doesn't exist.",
        "What's Jonas's right address?",
    )
    assert [(mail.name, mail.trouble, mail.fate) for mail in ask.mails] == [
        ("Jonas", f"{JONAS} doesn't exist", MailFate.REFUSED),
        ("Rohan", None, MailFate.WENT_OUT),
        ("Ana", None, MailFate.WENT_OUT),
        ("Mei", None, MailFate.WENT_OUT),
        ("Priya", None, MailFate.WENT_OUT),
    ]
    assert ask.mails[0].id == asked[3]
    assert ask.mails[0].sent_at is None
    assert all(mail.sent_at is not None for mail in ask.mails[1:])
    # The run that made the calls is told to look for the right address, not to try again.
    assert "Never send it to that address again" in outreach.briefs[-1]


async def test_a_task_whose_mails_all_went_out_is_finished_until_one_comes_back(
    outreach: Round,
) -> None:
    await _sends_to_all(outreach)
    done = await outreach.row()
    assert (done.state, done.ask) == (TaskState.DONE, None)

    assert await outreach.comes_back(f"thread-{JONAS}") == 1

    # GAIA looks for another address first, so nothing is asked of the user yet.
    looking = await outreach.row()
    assert (looking.state, looking.ask, looking.completed_at) == (TaskState.RUNNING, None, None)
    await outreach.goes_on()
    assert "Look for the right one" in outreach.briefs[-1]
    ask = await outreach.asks()
    assert (ask.happened, ask.prompt) == (
        "4 went out. Jonas's came back.",
        "What's Jonas's right address?",
    )
    assert (ask.mails[0].fate, ask.mails[0].sent_at is not None) == (MailFate.RETURNED, True)


async def test_the_same_notice_twice_or_about_nobodys_mail_changes_nothing(
    outreach: Round,
) -> None:
    await _sends_to_all(outreach)
    assert await outreach.comes_back("thread-of-somebody-else", "550 5.1.1 for x@y.example") == 0
    assert (await outreach.row()).state is TaskState.DONE
    assert await outreach.comes_back(f"thread-{JONAS}") == 1
    assert await outreach.comes_back(f"thread-{JONAS}") == 0
    await outreach.goes_on()
    assert len((await outreach.asks()).mails) == 5


async def test_a_notice_on_a_thread_of_its_own_is_known_by_the_address(outreach: Round) -> None:
    await _sends_to_all(outreach)
    said = f"Your message to {JONAS} could not be delivered."
    assert await outreach.comes_back("a-new-thread", said, subject="Undeliverable: Seed round") == 1


async def test_a_full_inbox_is_told_and_asks_to_send_it_again_with_no_run(outreach: Round) -> None:
    await _sends_to_all(outreach)
    await outreach.comes_back(f"thread-{JONAS}", "552 5.2.2 mailbox full")

    ask = await outreach.asks()

    said = "4 went out. Jonas's came back. Their inbox is full. Send it again?"
    assert " ".join([present(ask.happened), present(ask.because), ask.prompt]) == said
    [owed] = await outreach.owed()
    assert (owed["task_id"], owed["message"]) == (outreach.task, said)
    assert await outreach.world.running() == []


async def test_several_are_counted_and_one_nobody_knows_about_is_never_called_sent(
    outreach: Round,
) -> None:
    outreach.refuses[JONAS] = _error("Backend Error")
    outreach.refuses[_address("mei")] = _error("took too long", DispatchErrorKind.TIMEOUT)
    await _sends_to_all(outreach)
    ask = await outreach.asks()
    assert (ask.happened, ask.because, ask.prompt) == (
        "3 went out. 2 may not have gone out.",
        None,
        "Send them again?",
    )
    assert ask.choices == ["Send again"]
    assert [mail.trouble for mail in ask.mails[:2]] == [
        "Gmail never said if it went out, so look in Sent first",
        "Gmail didn't send it",
    ]


async def test_a_weekly_round_is_told_without_the_rounds_before_it(outreach: Round) -> None:
    await _sends_to_all(outreach)
    outreach.refuses["zoe@fund.example"] = _error("Invalid To header")
    await outreach.comes_back(f"thread-{JONAS}")
    await outreach.goes_on()
    await leave_out(ME, outreach.task)
    later = [
        await outreach.ask(who, f"{who.lower()}@fund.example", "round-2") for who in ("Zoe", "Al")
    ]
    await outreach.world.change(outreach.task, is_done=False)
    await outreach.answer(*later)
    await outreach.goes_on()

    ask = await outreach.asks()

    assert ask.happened == "1 went out. Zoe's didn't go out."
    assert [mail.name for mail in ask.mails] == ["Zoe", "Al"]


# ---- another address ----


async def _finds_another(here: Round) -> str:
    here.refuses[JONAS] = _error("Invalid To header")
    await _sends_to_all(here)
    return await here.ask("Jonas", "jonas@erstmarkt.de", run="second-look")


async def test_another_address_is_offered_and_goes_out_only_on_a_yes(outreach: Round) -> None:
    again = await _finds_another(outreach)

    ask = await outreach.asks()
    assert (ask.kind, ask.happened, ask.because, ask.prompt) == (
        TaskNeed.APPROVAL,
        "4 went out. Jonas's didn't go out.",
        "The address doesn't exist. I found another address.",
        "Send it to jonas@erstmarkt.de?",
    )
    assert [(action.id, action.name) for action in ask.actions] == [(again, "Jonas")]
    assert [mail.again_id for mail in ask.mails] == [again, None, None, None, None]
    assert "jonas@erstmarkt.de" not in outreach.sent

    await outreach.answer(again)
    await outreach.goes_on()

    assert outreach.sent[-1] == "jonas@erstmarkt.de"
    row = await outreach.row()
    assert (row.state, row.ask) == (TaskState.DONE, None)


async def test_a_no_to_another_address_leaves_that_person_out(outreach: Round) -> None:
    again = await _finds_another(outreach)
    await outreach.answer(again, yes=False)
    await outreach.goes_on()
    row = await outreach.row()
    assert (row.state, row.ask, len(outreach.sent)) == (TaskState.DONE, None, 4)


async def test_a_second_try_that_fails_too_takes_the_place_of_the_first(outreach: Round) -> None:
    outreach.refuses["jonas@erstmarkt.de"] = _error("No such user")
    again = await _finds_another(outreach)
    await outreach.answer(again)
    await outreach.goes_on()
    ask = await outreach.asks()
    assert (ask.kind, len(ask.mails), ask.mails[0].to) == (
        TaskNeed.UNDELIVERED,
        5,
        "jonas@erstmarkt.de",
    )


async def test_a_mail_to_somebody_else_takes_nobodys_place(outreach: Round) -> None:
    outreach.refuses[JONAS] = _error("Invalid To header")
    await _sends_to_all(outreach)
    other = await outreach.ask("Zoe", "zoe@fund.example")
    row = present(await approval_ledger_repository.get_by_approval_id(other))
    assert row.replaces_id is None
    ask = await outreach.asks()
    assert (ask.kind, ask.mails) == (TaskNeed.APPROVAL, [])


async def test_every_mail_is_asked_for_while_one_is_undelivered(outreach: Round) -> None:
    outreach.refuses[JONAS] = _error("Invalid To header")
    await _sends_to_all(outreach)
    chat = await get_or_create_task_conversation(ME, outreach.task, "Seed round outreach")
    assert await is_a_second_try("GMAIL_SEND_EMAIL", chat)
    assert not await is_a_second_try("GMAIL_FETCH_EMAILS", chat)
    await leave_out(ME, outreach.task)
    assert not await is_a_second_try("GMAIL_SEND_EMAIL", chat)


# ---- what the user says ----


async def test_leaving_them_out_finishes_what_was_only_waiting_for_that(outreach: Round) -> None:
    outreach.refuses[JONAS] = _error("Invalid To header")
    await _sends_to_all(outreach)
    no = LinkAnswerRequest(answer=LinkAnswer.NO)

    await ask_cards.answer_card(ME, outreach.task, no, "UTC")

    row = await outreach.row()
    assert (row.state, row.ask) == (TaskState.DONE, None)
    last = present((await reading.get_task(ME, outreach.task)).last_answer)
    assert (last.answer, last.about) == (LinkAnswer.NO, [outreach.task])
    with pytest.raises(Exception, match="isn't waiting for an answer any more"):
        await leave_out(ME, outreach.task)


async def test_an_address_they_give_goes_to_the_chat_that_wrote_the_mail(outreach: Round) -> None:
    outreach.refuses[JONAS] = _error("Invalid To header")
    await _sends_to_all(outreach)
    say = LinkAnswerRequest(answer=LinkAnswer.SAY, words="jonas@erstmarkt.de")

    await ask_cards.answer_card(ME, outreach.task, say, "UTC")

    assert (await outreach.row()).state is TaskState.RUNNING
    last = present((await reading.get_task(ME, outreach.task)).last_answer)
    assert (last.answer, last.words) == (LinkAnswer.SAY, "jonas@erstmarkt.de")
    outreach.world.now = max(outreach.world.now, datetime.now(UTC)) + MINUTE
    await outreach.world.tick()
    run = await outreach.world.live(outreach.task)
    [event] = await task_event_repository.of_run(run.id)
    said = TaskAnswer.model_validate(event.payload)
    assert run.cause is RunCause.RESUME
    assert said.conversation_id is not None
    assert present(said.answered).words == "jonas@erstmarkt.de"
    assert JONAS in said.note


async def test_words_about_nothing_that_waits_are_refused(outreach: Round) -> None:
    await _sends_to_all(outreach)
    with pytest.raises(Exception, match="isn't waiting for an answer any more"):
        await instead.do_instead(ME, outreach.task, [], "Send it again")
