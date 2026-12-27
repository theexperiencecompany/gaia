"""What waits for the user on a followed email: shown in a few true words, sent on their yes and never without it."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, time, timedelta
from typing import Any
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

from httpx import AsyncClient
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.conftest import FAKE_USER
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.mail_world import SEND, UPDATE, Mailbox, decision
from tests.helpers import present
from tests.integration_account_factories import make_integration_account, make_integration_record

from app.api.v1.dependencies.oauth_dependencies import get_user_timezone_from_preferences
from app.constants.outbox import OutboxOutcome
from app.constants.tasks import TaskFlag
from app.constants.user_activity import ActivityStatus
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.tasks import task_repository
from app.models.execute_models import DispatchErrorKind
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.outbox_models import TaskDraftSend
from app.models.task_ask_models import KeptAsk, KeptAskUpdate
from app.models.task_models import TaskExtras, TaskRunDocument, TaskUpdate
from app.schemas.tasks import TaskCreateRequest
from app.services.mail import thread_reader
from app.services.outbox.drain import drain_outbox
from app.services.tasks import asks, writing
from app.services.tasks.engine import checks
from app.services.tasks.engine.pipelines import do_the_work
from app.services.tasks.engine.running import carry_out
from app.services.tasks.engine.starting import run_now
from app.services.tasks.jobs.mail_thread import acting, facts as mail_facts, sending
from app.services.tasks.jobs.mail_thread.drafts import DraftResult

ME = FAKE_USER.user_id
KOLKATA = "Asia/Kolkata"
THREAD = "18c2f0a9b7d4e611"
DANA = "Dana Whitlock <dana@northwind.io>"
NOW = datetime.now(UTC).replace(microsecond=0)
PRICE = "The total for the year is $84,960."
Json = dict[str, Any]

OFFER = "Hi Dana, could you do $79,012 if we pay yearly?"
_WORDS: Json = {
    "happened": "Dana wants $84,960 for the contract.",
    "send_question": "Ask for $79,012?",
    "because": "They take 7% off for a year paid at once.",
    "their_words": "Pay yearly and we take 7% off.",
    "facts": [
        {"text": "$84,960", "said": PRICE},
        {"text": "$79,012", "said": "Pay yearly and we take 7% off."},
    ],
}
OFFERED = decision(draft="write", draft_text=OFFER, **_WORDS)
STILL_FITS = decision(draft="keep", **_WORDS)
WHICH_DAY = decision(
    draft="remove",
    question="Is Thursday at 3 fine?",
    choices=["Yes", "No"],
    happened="Dana can only do Thursday at 3.",
    send_question="",
)


@pytest.fixture(autouse=True)
def _allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, said in {
        "is_paid": True,
        "activity_status_of": ActivityStatus.ACTIVE,
        "_is_onboarded": True,
        "enforce_cost_budget": None,
    }.items():

        async def _answer(*_: object, _said: object = said, **__: object) -> object:
            return _said

        monkeypatch.setattr(checks, name, _answer)


@pytest.fixture
async def gmail(
    pg_engine: AsyncEngine,
    make_user: MakeUser,
    client: AsyncClient,
    test_app: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Mailbox]:
    await make_user(ME)
    async with pg_engine.begin() as connection:
        await connection.execute(text("UPDATE users SET timezone = :zone"), {"zone": KOLKATA})
    test_app.dependency_overrides[get_user_timezone_from_preferences] = lambda: KOLKATA
    account = make_integration_account("ca_1", label="me@acme.dev")
    record = make_integration_record(account, user_id=ME)
    for reads in (mail_facts, thread_reader):
        monkeypatch.setattr(reads, "get_account_record", AsyncMock(return_value=record))
    box = Mailbox()
    box.receive(THREAD, NOW, sender=DANA, body=f"{PRICE}\nPay yearly and we take 7% off.")
    with box.open():
        yield box


class Page:
    """The tasks page as the web app talks to it."""

    def __init__(self, client: AsyncClient, task_id: str) -> None:
        self._client, self.task_id = client, task_id

    async def _call(self, method: str, path: str, status: int, **sent: Any) -> Json:
        answer = await self._client.request(method, f"/api/v1/tasks{path}", **sent)
        assert answer.status_code == status, answer.text
        return dict(answer.json())

    async def ask(self) -> Json | None:
        """Return what the list shows of the task, once the opened task is seen to say the same."""
        (row,) = (await self._call("GET", "", 200))["tasks"]
        assert (await self._call("GET", f"/{self.task_id}", 200))["ask"] == row["ask"]
        shown = row["ask"]
        return dict(shown) if shown is not None else None

    async def opened(self) -> Json:
        return await self._call("GET", f"/{self.task_id}", 200)

    async def send(self, status: int = 200, words: str | None = None) -> Json:
        return await self._answer(status, answer="yes", words=words)

    async def undo(self, status: int = 200) -> Json:
        return await self._answer(status, answer="undo")

    async def tomorrow(self, status: int = 200) -> Json:
        return await self._answer(status, answer="later")

    async def _answer(self, status: int, **said: str | None) -> Json:
        return await self._call("POST", f"/{self.task_id}/ask", status, json=said)

    async def look(self) -> TaskRunDocument:
        run = await run_now(ME, self.task_id, datetime.now(UTC))
        await carry_out(run.id, do_the_work)
        ended = await task_run_repository.get(run.id, user_id=ME)
        assert ended is not None and ended.status == "success", ended
        return ended


@pytest.fixture
async def page(gmail: Mailbox, client: AsyncClient) -> Page:
    """Follow Dana's thread, looked at once: GAIA drafted an answer to the price."""
    request = TaskCreateRequest.model_validate(
        {"title": "Dana · contract", "assignee": "gaia", "delivery": "brief"}
    )
    extras = TaskExtras(external_ref=ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id=THREAD))
    task = await writing.create_task(ME, request, KOLKATA, extras=extras)
    opened = Page(client, task.id)
    gmail.says = [OFFERED]
    await opened.look()
    return opened


async def _the_hold_is_over(db: AsyncEngine) -> dict[OutboxOutcome, int]:
    """Run what the user's yes owed, as the drain does once its time has come."""
    async with db.begin() as connection:
        await connection.execute(text("DELETE FROM outbox WHERE effect <> 'task_draft_send'"))
        await connection.execute(text("UPDATE outbox SET run_after = now()"))
    return dict(await drain_outbox())


def _sent(gmail: Mailbox) -> list[object]:
    """Return the words of each mail that left, never those of a draft."""
    return [mail["snippet"] for mail in gmail.threads[THREAD] if mail["labelIds"] == ["SENT"]]


async def test_an_email_that_wants_an_answer_is_shown_as_one_line_with_its_proof(
    page: Page,
) -> None:
    ask = await page.ask()
    assert ask is not None
    assert (ask["kind"], ask["group"], ask["happened"], ask["prompt"]) == (
        "draft",
        "reply",
        "Dana wants $84,960 for the contract.",
        "Ask for $79,012?",
    )
    assert ask["draft"] == {
        "to_name": "Dana Whitlock",
        "call_name": "Dana",
        "to": ["dana@northwind.io"],
        "cc": [],
        "subject": "Re: Floor plan",
        "body": OFFER,
        "is_reworded": False,
        "replies": [],
    }
    assert [(fact["text"], fact["said"], fact["said_by"]) for fact in ask["facts"]] == [
        ("$84,960", PRICE, "Dana Whitlock"),
        ("$79,012", "Pay yearly and we take 7% off.", "Dana Whitlock"),
    ]
    assert ask["after"].startswith("If Dana hasn't answered by ")
    assert ask["because"] == "They take 7% off for a year paid at once."
    assert (ask["mail"]["from_name"], ask["mail"]["said"], ask["mail"]["body"]) == (
        "Dana Whitlock",
        "Pay yearly and we take 7% off.",
        f"{PRICE}\nPay yearly and we take 7% off.",
    )


async def test_a_yes_is_held_and_then_sends_exactly_what_was_shown(
    pg_engine: AsyncEngine, gmail: Mailbox, page: Page
) -> None:
    said_at = datetime.now(UTC)
    assert (await page.send())["ask"] is None
    kept = await task_ask_repository.get(page.task_id, user_id=ME)
    assert kept is not None and kept.send_at is not None
    assert timedelta(seconds=6) < kept.send_at - said_at < timedelta(seconds=30)
    # Before the hold is over the drain leaves it alone.
    async with pg_engine.begin() as connection:
        await connection.execute(text("DELETE FROM outbox WHERE effect <> 'task_draft_send'"))
    assert await drain_outbox() == {}
    assert SEND not in gmail.tools_used

    assert await _the_hold_is_over(pg_engine) == {OutboxOutcome.DONE: 1}

    assert gmail.tools_used.count(SEND) == 1
    assert _sent(gmail) == [OFFER]
    assert gmail.drafts(THREAD) == []
    assert await page.ask() is None
    task = await task_repository.get(page.task_id, user_id=ME)
    assert task is not None
    assert (task.flags, task.waiting_for) == (
        [TaskFlag.WAITING_FOR_REPLY],
        "Dana Whitlock to answer",
    )


async def test_pressing_send_twice_sends_once(
    pg_engine: AsyncEngine, gmail: Mailbox, page: Page
) -> None:
    await page.send()
    await page.send()
    assert await _the_hold_is_over(pg_engine) == {OutboxOutcome.DONE: 1}
    assert gmail.tools_used.count(SEND) == 1


async def test_a_yes_taken_back_sends_nothing_and_shows_the_ask_again(
    pg_engine: AsyncEngine, gmail: Mailbox, page: Page
) -> None:
    await page.send()
    before = await page.undo()
    assert before["ask"]["prompt"] == "Ask for $79,012?"
    assert await _the_hold_is_over(pg_engine) == {OutboxOutcome.DONE: 1}
    assert SEND not in gmail.tools_used
    # Nothing is held any more, so there is nothing to undo.
    await page.undo(status=409)
    # Said again, it goes.
    await page.send()
    await _the_hold_is_over(pg_engine)
    assert gmail.tools_used.count(SEND) == 1


async def test_a_yes_stays_as_the_last_answer_until_it_is_taken_back_or_comes_to_nothing(
    pg_engine: AsyncEngine, gmail: Mailbox, page: Page
) -> None:
    """Its page may still be open on another device, which shows what was answered."""
    asked_at = datetime.fromisoformat(present(await page.ask())["asked_at"])
    given = (await page.send(words="Hi Dana, $80,000."))["last_answer"]
    assert (given["answer"], given["words"], given["about"]) == (
        "yes",
        "Hi Dana, $80,000.",
        [page.task_id],
    )
    assert datetime.fromisoformat(given["at"]) >= asked_at
    assert (await page.undo())["last_answer"] is None

    # The draft keeps their words, so a second yes is to those.
    assert present((await page.send())["last_answer"])["words"] == "Hi Dana, $80,000."
    gmail.fails_with = DispatchErrorKind.ACCOUNT_EXPIRED
    await _the_hold_is_over(pg_engine)
    assert present(await page.ask())["problem"] is not None
    assert (await page.opened())["last_answer"] is None


async def test_an_earlier_yes_that_was_taken_back_never_sends(gmail: Mailbox, page: Page) -> None:
    """Its work is still owed, and may run while a later yes is held."""
    await page.send()
    first = await task_ask_repository.get(page.task_id, user_id=ME)
    assert first is not None and first.send_at is not None
    owed = TaskDraftSend(user_id=ME, task_id=page.task_id, send_at=first.send_at)
    await page.undo()
    await sending.send_held(owed)
    await page.send()
    await sending.send_held(owed)
    assert _sent(gmail) == []
    again = await task_ask_repository.get(page.task_id, user_id=ME)
    assert again is not None and again.send_at is not None
    await sending.send_held(owed.model_copy(update={"send_at": again.send_at}))
    assert _sent(gmail) == [OFFER]


async def test_it_is_too_late_to_undo_once_the_hold_is_over(
    pg_engine: AsyncEngine, page: Page
) -> None:
    await page.send()
    async with pg_engine.begin() as connection:
        await connection.execute(text("UPDATE task_asks SET send_at = now() - interval '1 second'"))
    await page.undo(status=409)


async def test_the_users_own_words_go_out_in_place_of_gaias(
    pg_engine: AsyncEngine, gmail: Mailbox, page: Page
) -> None:
    await page.send(words="Hi Dana, $80,000 and we sign today.")
    assert await _the_hold_is_over(pg_engine) == {OutboxOutcome.DONE: 1}
    assert gmail.tools_used[-2:] == [UPDATE, SEND]
    update = gmail.writes[-2][1]
    assert (update["recipient_email"], update["subject"], update["thread_id"]) == (
        "dana@northwind.io",
        "Re: Floor plan",
        THREAD,
    )
    assert _sent(gmail) == ["Hi Dana, $80,000 and we sign today."]


async def test_words_put_in_before_a_try_broke_off_are_not_taken_for_a_change_in_gmail(
    pg_engine: AsyncEngine, gmail: Mailbox, page: Page
) -> None:
    await page.send(words="Hi Dana, $80,000 and we sign today.")

    def _breaks_next() -> None:
        gmail.fails_with = DispatchErrorKind.TIMEOUT

    gmail.after_write = _breaks_next
    assert await _the_hold_is_over(pg_engine) == {OutboxOutcome.RETRIED: 1}
    assert gmail.tools_used[-2:] == [UPDATE, SEND]
    gmail.after_write, gmail.fails_with = None, None
    assert await _the_hold_is_over(pg_engine) == {OutboxOutcome.DONE: 1}
    assert _sent(gmail) == ["Hi Dana, $80,000 and we sign today."]
    assert gmail.tools_used.count(UPDATE) == 1


async def test_a_mail_that_went_out_before_its_try_broke_off_is_not_sent_again(
    pg_engine: AsyncEngine, gmail: Mailbox, page: Page
) -> None:
    await page.send()
    # Gmail sent it and its answer was lost.
    gmail.send_draft(THREAD, datetime.now(UTC))
    assert await _the_hold_is_over(pg_engine) == {OutboxOutcome.DONE: 1}
    assert SEND not in gmail.tools_used
    assert await page.ask() is None


async def test_a_mail_gmail_refuses_comes_back_with_the_reason(
    pg_engine: AsyncEngine, gmail: Mailbox, page: Page
) -> None:
    await page.send()
    gmail.fails_with = DispatchErrorKind.ACCOUNT_EXPIRED
    assert await _the_hold_is_over(pg_engine) == {OutboxOutcome.DONE: 1}
    ask = await page.ask()
    assert ask is not None
    assert ask["problem"] == "Gmail didn't send this. Try again."
    gmail.fails_with = None
    await page.send()
    await _the_hold_is_over(pg_engine)
    assert await page.ask() is None
    assert gmail.drafts(THREAD) == []


async def test_a_draft_changed_in_gmail_is_never_sent_from_here(
    pg_engine: AsyncEngine, gmail: Mailbox, page: Page
) -> None:
    gmail.edit_draft(THREAD)
    await page.send(status=409)
    assert await _the_hold_is_over(pg_engine) == {}
    assert SEND not in gmail.tools_used


async def test_a_draft_changed_in_gmail_during_the_hold_stays_there(
    pg_engine: AsyncEngine, gmail: Mailbox, page: Page
) -> None:
    await page.send()
    gmail.edit_draft(THREAD)
    assert await _the_hold_is_over(pg_engine) == {OutboxOutcome.DONE: 1}
    assert SEND not in gmail.tools_used
    ask = await page.ask()
    assert ask is not None
    assert ask["problem"] == "You changed this mail in Gmail, so it wasn't sent from here."


async def test_new_mail_during_the_hold_never_changes_what_goes_out(
    pg_engine: AsyncEngine, gmail: Mailbox, page: Page
) -> None:
    await page.send()
    gmail.receive(THREAD, datetime.now(UTC), sender=DANA, body="Forget it, $90,000 now.")
    gmail.says = [decision(draft="write", draft_text="Fine, $90,000.")]
    asked = len(gmail.prompts)
    run = await page.look()
    # The look sees the yes before it asks the model anything.
    assert (run.summary, len(gmail.prompts)) == (mail_facts.GOING_OUT, asked)
    await _the_hold_is_over(pg_engine)
    assert _sent(gmail) == [OFFER]


async def test_a_yes_given_while_gaia_reads_newer_mail_still_sends_what_was_shown(
    pg_engine: AsyncEngine, gmail: Mailbox, page: Page
) -> None:
    async def _press_send() -> None:
        await page.send()

    gmail.receive(THREAD, datetime.now(UTC), sender=DANA, body="Any news?")
    gmail.says = [decision(draft="write", draft_text="Not yet.")]
    gmail.while_it_thinks = _press_send
    await page.look()
    assert await _the_hold_is_over(pg_engine) == {OutboxOutcome.DONE: 1}
    assert _sent(gmail) == [OFFER]


def _press_send_as_it_acts(page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    """Have the user say yes in the instant between GAIA's last check and its own change."""
    change = acting.change_draft

    async def _after_a_yes(*args: Any, **kwargs: Any) -> DraftResult:
        await page.send()
        return await change(*args, **kwargs)

    monkeypatch.setattr(acting, "change_draft", _after_a_yes)


async def test_a_yes_overtaken_by_a_rewrite_comes_back_to_be_read_again(
    pg_engine: AsyncEngine, gmail: Mailbox, page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    _press_send_as_it_acts(page, monkeypatch)
    gmail.receive(THREAD, datetime.now(UTC), sender=DANA, body="Any news?")
    gmail.says = [decision(draft="write", draft_text="Not yet.")]
    await page.look()
    await _the_hold_is_over(pg_engine)
    assert _sent(gmail) == []
    ask = await page.ask()
    assert ask is not None
    assert (ask["draft"]["body"], ask["problem"]) == (
        "Not yet.",
        "GAIA rewrote this before it went out. Read it again first.",
    )


async def test_a_yes_to_a_draft_gaia_leaves_as_it_is_sends_it(
    pg_engine: AsyncEngine, gmail: Mailbox, page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    _press_send_as_it_acts(page, monkeypatch)
    gmail.receive(THREAD, datetime.now(UTC), sender=DANA, body="Any news?")
    gmail.says = [STILL_FITS]
    await page.look()
    assert await _the_hold_is_over(pg_engine) == {OutboxOutcome.DONE: 1}
    assert _sent(gmail) == [OFFER]


async def test_nothing_else_a_task_asks_takes_a_yes_away(
    pg_engine: AsyncEngine, gmail: Mailbox, page: Page
) -> None:
    await page.send()
    await task_ask_repository.keep(
        KeptAsk(user_id=ME, task_id=page.task_id, happened="It is done.", question="Take a look?")
    )
    assert await _the_hold_is_over(pg_engine) == {OutboxOutcome.DONE: 1}
    assert _sent(gmail) == [OFFER]


async def test_left_for_tomorrow_it_is_back_in_the_morning(page: Page) -> None:
    assert (await page.tomorrow())["ask"] is None
    kept = await task_ask_repository.get(page.task_id, user_id=ME)
    assert kept is not None and kept.remind_at is not None
    here = ZoneInfo(KOLKATA)
    back_at = kept.remind_at.astimezone(here)
    tomorrow = datetime.now(here).date() + timedelta(days=1)
    assert (back_at.date(), back_at.time()) == (tomorrow, time(8))
    assert await asks.asks_of(ME, kept.remind_at - timedelta(microseconds=1)) == {}
    assert (await asks.asks_of(ME, kept.remind_at)).keys() == {page.task_id}
    it_is_morning = KeptAskUpdate(remind_at=datetime.now(UTC) - timedelta(minutes=1))
    await task_ask_repository.update(page.task_id, user_id=ME, update=it_is_morning)
    assert await page.ask() is not None


async def test_news_brings_back_what_was_left_for_tomorrow(gmail: Mailbox, page: Page) -> None:
    await page.tomorrow()
    gmail.says = [STILL_FITS]
    # A look with nothing new leaves it put off.
    await page.look()
    assert await page.ask() is None
    gmail.receive(THREAD, datetime.now(UTC), sender=DANA, body="Any news?")
    await page.look()
    ask = await page.ask()
    assert ask is not None
    assert ask["draft"]["body"] == OFFER


async def test_a_reply_that_binds_the_user_is_theirs_to_decide(gmail: Mailbox, page: Page) -> None:
    gmail.receive(THREAD, datetime.now(UTC), sender=DANA, body="$79,012 is fine. Deal?")
    gmail.says = [
        decision(
            draft="write",
            draft_text="Deal.",
            commits=True,
            happened="Dana takes $79,012.",
            send_question="Say deal?",
        )
    ]
    await page.look()
    ask = await page.ask()
    assert ask is not None
    assert (ask["kind"], ask["group"], ask["commits"]) == ("draft", "decide", True)


async def test_a_nudge_is_a_follow_up_whatever_it_says(gmail: Mailbox, page: Page) -> None:
    waits = TaskUpdate(flags=[TaskFlag.WAITING_FOR_REPLY])
    await task_repository.update(page.task_id, user_id=ME, update=waits)
    ask = await page.ask()
    assert ask is not None and ask["group"] == "follow_up"


async def test_a_question_is_shown_with_what_it_is_about(gmail: Mailbox, page: Page) -> None:
    gmail.receive(THREAD, datetime.now(UTC), sender=DANA, body="I can only do Thursday at 3")
    gmail.says = [WHICH_DAY]
    await page.look()
    ask = await page.ask()
    assert ask is not None
    assert (ask["kind"], ask["group"], ask["happened"], ask["prompt"], ask["draft"]) == (
        "question",
        "decide",
        "Dana can only do Thursday at 3.",
        "Is Thursday at 3 fine?",
        None,
    )
    assert ask["choices"] == ["Yes", "No"]
    # There is no mail behind it, so there is nothing to send.
    await page.send(status=422)
    await page.tomorrow()
    assert await page.ask() is None


async def test_a_thread_that_is_settled_asks_nothing_any_more(gmail: Mailbox, page: Page) -> None:
    gmail.receive(THREAD, datetime.now(UTC), sender=DANA, body="All signed, thank you!")
    gmail.says = [
        decision(state="waiting_for_reply", draft="remove", happened="", send_question="")
    ]
    await page.look()
    assert await page.ask() is None
    assert await task_ask_repository.get(page.task_id, user_id=ME) is None


async def test_a_draft_from_before_asks_were_kept_is_shown_as_gmail_holds_it(
    gmail: Mailbox, page: Page
) -> None:
    await task_ask_repository.delete(page.task_id, user_id=ME)
    assert await page.ask() is None
    gmail.says = [STILL_FITS]
    await page.look()
    ask = await page.ask()
    assert ask is not None
    assert ask["draft"]["body"] == OFFER
