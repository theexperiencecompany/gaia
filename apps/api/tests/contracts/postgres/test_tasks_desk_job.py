"""A morning at the Inbox desk: what needs the user is followed, the rest is said once, and no mail is passed over."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from importlib import import_module
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.mail_world import Mailbox, decision
from tests.contracts.postgres.task_world import ME
from tests.integration_account_factories import (
    make_integration_account,
    make_integration_record,
    provider_account_id,
)

from app.constants.briefing import BriefItemSource
from app.constants.desk_buckets import DeskBucket
from app.constants.email import FOUNDER_SENDER, GAIA_MAIL_HEADER
from app.constants.task_work import DESK_FIRST_WINDOW, DESK_SUBJECTS_READ, InboxDeskAsk
from app.constants.tasks import (
    RunCause,
    TaskAssignee,
    TaskDelivery,
    TaskDocumentKind,
    TaskFlag,
    TaskOrigin,
)
from app.constants.user_activity import ActivityStatus
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.mail_senders import mail_sender_repository
from app.db.repositories.pending_brief_items import pending_brief_items_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.tasks import task_repository
from app.models.inbox_desk_models import (
    DeskReport,
    ListItem,
    SenderNote,
    SortedMail,
    SortedThread,
)
from app.models.task_models import (
    DeskProgress,
    RunResult,
    TaskAnswer,
    TaskDocument,
    TaskExtras,
    TaskRunDocument,
)
from app.schemas.tasks import TaskCreateRequest, TaskUpdateRequest
from app.services.canvas_markdown import starting_canvas
from app.services.mail import thread_reader
from app.services.tasks import threads, writing
from app.services.tasks.desk import INBOX_DESK_REF
from app.services.tasks.engine import checks, delivering, pipelines
from app.services.tasks.engine.pipelines import do_the_work
from app.services.tasks.engine.running import carry_out
from app.services.tasks.engine.starting import run_now, start_due
from app.services.tasks.errors import rule_broken
from app.services.tasks.jobs.inbox_desk import acting, reading
from app.utils.errors import AppError, create_error
from app.utils.timezone import Timezone

SOMEONE_ELSE = "6812f0b3c9a14e2b7d5a9b02"
UTC_ZONE = "UTC"
NOW = datetime.now(UTC).replace(microsecond=0)
HOUR, DAY = timedelta(hours=1), timedelta(days=1)
RULES = ["Never bring up Ahrefs", "Count the threads under Clients"]
migration = import_module("app.db.migrations.versions.0046_mail_senders")


@pytest.fixture
def pooled_connections() -> bool:
    return True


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
    make_integration: MakeIntegration,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Mailbox]:
    await make_user(ME)
    await make_integration("gmail")
    _connect(monkeypatch, "ca_1")

    async def _brief_today(user_id: str) -> bool:
        return user_id == ME

    monkeypatch.setattr(delivering, "brief_carries_today", _brief_today)
    monkeypatch.setattr(threads, "_messages_in", lambda _ref: [])
    box = Mailbox()
    with box.open():
        yield box


def _connect(monkeypatch: pytest.MonkeyPatch, *accounts: str) -> None:
    """Give the user these Gmail accounts, and nobody else any."""
    record = make_integration_record(*map(make_integration_account, accounts), user_id=ME)

    async def _record(user_id: str, integration_id: str) -> object:
        return record if (user_id, integration_id) == (ME, "gmail") else None

    monkeypatch.setattr(reading, "get_account_record", _record)
    monkeypatch.setattr(thread_reader, "get_account_record", _record)


async def _desk(*rules: str, delivery: str = "brief") -> TaskDocument:
    request = TaskCreateRequest.model_validate(
        {"title": "Inbox desk", "assignee": "gaia", "delivery": delivery}
    )
    notes = {TaskDocumentKind.CANVAS: starting_canvas("Inbox desk", rules)}
    extras = TaskExtras(external_ref=INBOX_DESK_REF, notes=notes)
    return await writing.create_task(ME, request, UTC_ZONE, extras=extras)


async def _morning(desk: TaskDocument) -> TaskRunDocument:
    run = await run_now(ME, desk.id, datetime.now(UTC))
    await carry_out(run.id, do_the_work)
    ended = await task_run_repository.get(run.id, user_id=ME)
    assert ended is not None
    return ended


def _sorted(*said: dict[str, object]) -> SortedMail:
    plain = {"kind": "nothing", "title": "", "act_by": None, "finding": "", "work": ""}
    return SortedMail(
        threads=[
            SortedThread.model_validate({**plain, "n": n, **each})
            for n, each in enumerate(said, start=1)
        ]
    )


def _report(**said: object) -> DeskReport:
    plain = {"fyi": [], "senders": [], "suggestion": "", "list_items": [], "rules_left": []}
    return DeskReport.model_validate({**plain, **said})


async def _note(task_id: str, kind: TaskDocumentKind) -> str:
    return next(note.body for note in await task_repository.notes(task_id) if note.kind is kind)


async def _sent(db: AsyncEngine) -> list[tuple[str, str]]:
    """Return what is owed to a user as a message of its own, and to whom."""
    async with db.connect() as connection:
        rows = await connection.execute(
            text("SELECT user_id, payload ->> 'message' FROM outbox WHERE effect = 'task_message'")
        )
        return [(str(user_id), str(message)) for user_id, message in rows]


async def _held() -> list[str]:
    items = await pending_brief_items_repository.list_for_user(ME, sort=[("created_at", 1)])
    return [item.text for item in items]


async def _followed() -> dict[str | None, TaskDocument]:
    return {task.external_ref_id: task for task in await task_repository.followed_threads(ME)}


async def test_a_morning_follows_what_needs_the_user_and_says_the_rest_once(gmail: Mailbox) -> None:
    gmail.receive("t-reply", NOW - HOUR)
    gmail.receive(
        "t-bill", NOW - HOUR, sender="Bank <bank@bank.in>", labels=("INBOX", "CATEGORY_UPDATES")
    )
    receipt = gmail.receive("t-receipt", NOW - HOUR, sender="Shop <shop@shop.in>")
    pitch = gmail.receive("t-pitch", NOW - HOUR, sender="Sales <sales@pitch.io>")
    gmail.buckets = {receipt: DeskBucket.FYI, pitch: DeskBucket.JUNK}
    due = (NOW + 3 * DAY).date()
    # The newest message is read first.
    gmail.sorts = [
        _sorted(
            {
                "kind": "act",
                "title": "Bank · card declined",
                "act_by": due,
                "finding": "Card bill · by Friday",
            },
            {"kind": "reply", "title": "Priya · floor plan"},
        )
    ]
    gmail.reports = [_report(fyi=["1 receipt · Shop"])]
    desk = await _desk()

    run = await _morning(desk)

    assert (run.status, run.run_mode, run.summary) == (
        "success",
        "job",
        "Read 4 new emails in 1 inboxes, followed 2 threads",
    )
    followed = await _followed()
    assert followed.keys() == {"t-reply", "t-bill"}
    reply, bill = followed["t-reply"], followed["t-bill"]
    assert (reply.title, reply.flags, reply.parent_id) == (
        "Priya · floor plan",
        [TaskFlag.NEEDS_REPLY],
        desk.id,
    )
    assert (reply.external_ref_account, reply.delivery, reply.origin) == (
        "ca_1",
        TaskDelivery.NOW,
        TaskOrigin.SYSTEM,
    )
    assert (await _note(reply.id, TaskDocumentKind.CANVAS)).startswith("# Priya · floor plan\n")
    assert (bill.flags, bill.due_on) == ([TaskFlag.ACTION_NEEDED], due)
    assert await _held() == [
        "Card bill · by Friday · Updates",
        "1 receipt · Shop",
        "Want things like this on your list? Reply yes or no.",
    ]
    # Junk reaches neither question.
    assert not any("sales@pitch.io" in prompt for prompt in gmail.prompts)
    progress = await task_repository.desk_progress(desk.id)
    assert progress.asked == {InboxDeskAsk.TODOS: datetime.now(UTC).date()}
    (read_at,) = progress.processed_at.values()
    assert progress.processed_at.keys() == {"ca_1"}
    assert int(run.started_at.timestamp()) <= read_at <= datetime.now(UTC).timestamp()
    # Everything was asked for as the user, on their own account.
    assert gmail.asked_as == {(ME, provider_account_id("ca_1"))}
    assert gmail.judged_for == {(ME, "ca_1")}
    window = DESK_FIRST_WINDOW.total_seconds()
    since = {int(query.split()[0].removeprefix("after:")) + window for query in gmail.searches}
    assert all(NOW.timestamp() <= read_from <= datetime.now(UTC).timestamp() for read_from in since)
    assert "quick_sort: reply" in gmail.prompts[0]
    assert (await _note(desk.id, TaskDocumentKind.ACTIVITY)).endswith(
        " Card bill · by Friday · Updates; 1 receipt · Shop;"
        " Want things like this on your list? Reply yes or no."
    )
    (held, *_) = await pending_brief_items_repository.list_for_user(ME, sort=[("created_at", 1)])
    chat = await conversation_repository.find_task_conversation_id(ME, desk.id)
    assert (held.source, held.task_id, held.conversation_id) == (
        BriefItemSource.TASK,
        desk.id,
        chat,
    )


async def test_a_morning_with_no_mail_says_so_in_the_log_and_nowhere_else(
    pg_engine: AsyncEngine, gmail: Mailbox
) -> None:
    desk = await _desk(delivery="now")
    await _morning(desk)
    assert (await _note(desk.id, TaskDocumentKind.ACTIVITY)).endswith(" nothing to report")
    assert (await _held(), await _sent(pg_engine)) == ([], [])


async def test_a_desk_with_no_account_connected_reads_nothing(
    gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connect(monkeypatch)
    run = await _morning(await _desk())
    assert (run.status, run.summary) == ("success", reading.NO_ACCOUNT)
    assert gmail.searches == []


async def test_every_account_has_its_morning_and_says_where_a_thing_is(
    gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connect(monkeypatch, "ca_1", "ca_2", "ca_3")
    home, work = provider_account_id("ca_1"), provider_account_id("ca_2")
    gmail.account_of = {"t-home": home, "t-mine": home, "t-work": work}
    gmail.broken = {provider_account_id("ca_3")}
    shop = "Shop <shop@shop.in>"
    for _ in range(2):
        gmail.receive("t-home", NOW - HOUR, sender=shop)
        gmail.receive("t-work", NOW - HOUR, sender=shop)
    gmail.send("t-mine", NOW - HOUR, body="Could you quote for the roof?")
    gmail.sorts = [
        _sorted({"kind": "fyi", "finding": "Sale · Fri"}, {"kind": "fyi", "finding": "Roof · Mon"}),
        _sorted({"kind": "fyi", "finding": "Sale · Sat"}),
    ]
    gmail.reports = [_report()]
    desk = await _desk()

    run = await _morning(desk)

    assert run.summary == "Read 4 new emails in 2 inboxes, followed 0 threads"
    assert await _held() == [
        "ca_3@acme.com could not be read this morning; it is tried again tomorrow",
        "Sale · Fri · ca_1@acme.com",
        "Roof · Mon · ca_1@acme.com",
        "Sale · Sat · ca_2@acme.com",
    ]
    assert "THE THREADS in ca_1@acme.com" in gmail.prompts[0]
    assert "THE THREADS in ca_2@acme.com" in gmail.prompts[1]
    # One sender in two inboxes is one sender, and the unread account is read from where it was.
    assert (await mail_sender_repository.of_user(ME))["shop@shop.in"].mails == 4
    assert (await task_repository.desk_progress(desk.id)).processed_at.keys() == {"ca_1", "ca_2"}


async def test_the_morning_is_dated_on_the_users_clock(
    pg_engine: AsyncEngine, gmail: Mailbox
) -> None:
    # A zone where it is another day than in UTC right now.
    zone = "Pacific/Kiritimati" if datetime.now(UTC).hour >= 10 else "Pacific/Pago_Pago"
    async with pg_engine.begin() as connection:
        await connection.execute(text("UPDATE users SET timezone = :zone"), {"zone": zone})
    here = datetime.now(Timezone.parse_strict(zone).tzinfo).date()
    assert here != datetime.now(UTC).date()
    for n in range(3):
        gmail.receive(f"t{n}", NOW - HOUR, sender="CI <ci@build.io>")
    gmail.buckets = {"m2": DeskBucket.JUNK, "m3": DeskBucket.JUNK}
    # Due the very day it is there.
    gmail.sorts = [_sorted({"kind": "act", "title": "CI · quota", "act_by": here, "finding": "x"})]
    gmail.reports = [_report()]
    desk = await _desk()

    await _morning(desk)

    assert (await task_repository.desk_progress(desk.id)).asked == {InboxDeskAsk.TODOS: here}
    assert (await mail_sender_repository.of_user(ME))["ci@build.io"].last_seen == here
    assert (await _followed())["t0"].due_on == here


async def test_a_desk_finished_while_it_read_reports_and_remembers_nothing(
    gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    receipt = gmail.receive("t-receipt", NOW - HOUR)
    gmail.buckets = {receipt: DeskBucket.FYI}
    gmail.reports = [_report(fyi=["1 receipt · Shop"])]
    desk = await _desk()
    settle = acting._settle

    async def _finished_first(*settled: Any, **asked: Any) -> None:
        await writing.update_task(ME, desk.id, TaskUpdateRequest(is_done=True), UTC_ZONE)
        await settle(*settled, **asked)

    monkeypatch.setattr(acting, "_settle", _finished_first)
    await _morning(desk)

    assert await _held() == []
    assert await task_repository.desk_progress(desk.id) == DeskProgress()


@pytest.mark.parametrize("delivery", ["silent", "brief"])
async def test_a_silent_desk_keeps_its_findings_to_itself(
    pg_engine: AsyncEngine, gmail: Mailbox, delivery: str
) -> None:
    receipt = gmail.receive("t-receipt", NOW - HOUR)
    gmail.buckets = {receipt: DeskBucket.FYI}
    gmail.reports = [_report(fyi=["1 receipt · Shop"])]
    await _morning(await _desk(delivery=delivery))
    told = [] if delivery == "silent" else ["1 receipt · Shop"]
    assert (await _held(), await _sent(pg_engine)) == (told, [])


async def test_a_thread_that_cannot_be_followed_is_passed_over_but_a_fault_is_not(
    gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    refusals = [
        rule_broken("Gmail has no thread with that id"),
        create_error("Down", status_code=502),
    ]

    async def _refuses(*_: object) -> None:
        raise refusals.pop(0)

    monkeypatch.setattr(acting, "open_thread", _refuses)
    gmail.receive("t-reply", NOW - HOUR)
    gmail.sorts = [_sorted({"kind": "reply", "title": "Priya · floor plan"})] * 2
    desk = await _desk()

    assert (await _morning(desk)).summary == "Read 1 new emails in 1 inboxes, followed 0 threads"
    gmail.receive("t-reply", NOW)
    with pytest.raises(AppError, match="Down"):
        await _morning(desk)


async def test_a_followed_thread_is_then_read_whole_and_drafted_by_its_own_job(
    gmail: Mailbox,
) -> None:
    message = gmail.receive("t-reply", NOW - HOUR)
    gmail.sorts = [_sorted({"kind": "reply", "title": "Priya · floor plan"})]
    gmail.reports = [_report()]
    await _morning(await _desk())
    task = (await _followed())["t-reply"]
    assert await task_repository.mail_thread(task.id) is None

    gmail.says = [decision(draft="write", draft_text="Here it is.")]
    assert await start_due(datetime.now(UTC) + timedelta(minutes=1)) == 1
    live = await task_run_repository.live(task.id)
    assert live is not None
    await carry_out(live.id, do_the_work)

    kept = await task_repository.mail_thread(task.id)
    assert kept is not None
    assert (kept.last_message_id, len(gmail.drafts("t-reply"))) == (message, 1)


async def test_the_next_morning_reads_from_where_this_one_ended_and_leaves_followed_threads(
    gmail: Mailbox,
) -> None:
    gmail.receive("t-reply", NOW - HOUR)
    gmail.sorts = [_sorted({"kind": "reply", "title": "Priya · floor plan"})]
    desk = await _desk()
    await _morning(desk)
    (read_at,) = (await task_repository.desk_progress(desk.id)).processed_at.values()
    gmail.searches.clear()
    gmail.receive("t-reply", NOW, body="Any update?")

    await _morning(desk)

    assert all(query.startswith(f"after:{read_at}") for query in gmail.searches)
    # Nothing is left to sort or say, so no model was asked again.
    assert len(gmail.prompts) == 1
    assert len(await _followed()) == 1


async def test_a_thread_the_user_started_and_nobody_answered_is_followed(gmail: Mailbox) -> None:
    gmail.send("t-mine", NOW - HOUR, body="Could you quote for the roof?")
    gmail.sorts = [_sorted({"kind": "waiting", "title": "Roofer · quote"})]
    await _morning(await _desk())
    task = (await _followed())["t-mine"]
    assert task.flags == [TaskFlag.WAITING_FOR_REPLY]


async def test_the_users_own_mail_starts_nothing_on_a_thread_that_is_read_or_followed(
    gmail: Mailbox,
) -> None:
    gmail.receive("t-reply", NOW - HOUR)
    gmail.send("t-reply", NOW)
    gmail.sorts = [_sorted({"kind": "reply", "title": "Priya · floor plan"})]
    desk = await _desk()
    await _morning(desk)
    # Followed now, and the user writes on it again: nothing is left to sort.
    gmail.send("t-reply", NOW)
    await _morning(desk)
    assert len(gmail.prompts) == 1


async def test_a_thread_the_user_started_that_was_answered_is_sorted_once(gmail: Mailbox) -> None:
    gmail.send("t-roof", NOW - HOUR, body="Could you quote for the roof?")
    gmail.receive("t-roof", NOW - HOUR, body="It is 40,000.")
    gmail.sorts = [_sorted({"kind": "reply", "title": "Priya · roof"})]
    run = await _morning(await _desk())
    assert run.summary == "Read 1 new emails in 1 inboxes, followed 1 threads"
    assert gmail.prompts[0].count("Could you quote for the roof?") == 1


async def test_what_the_user_has_the_desk_watch_for_goes_to_the_agent(
    gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran = AsyncMock(return_value=RunResult(status="success", summary="Told them"))
    monkeypatch.setattr(pipelines, "do_with_agent", ran)
    gmail.receive("t-reply", NOW - HOUR)
    desk = await _desk()
    run = await run_now(ME, desk.id, datetime.now(UTC))
    event = run.model_copy(update={"cause": RunCause.EVENT})
    assert await do_the_work(desk, event, []) == ran.return_value
    ran.assert_awaited_once_with(desk, event, [])
    assert gmail.searches == []


async def test_only_mail_worth_reading_is_read_with_its_words(gmail: Mailbox) -> None:
    worth = gmail.receive("t-priya", NOW - HOUR)
    counted = gmail.receive("t-shop", NOW - HOUR, labels=("CATEGORY_PROMOTIONS",))
    own = gmail.send("t-mine", NOW - HOUR)
    gmail.sorts = [_sorted({}, {})]

    await _morning(await _desk())

    assert gmail.read_as == {
        worth: {"metadata", "full"},
        counted: {"metadata"},
        own: {"metadata"},
    }


async def test_the_founders_mail_is_gaias_only_with_its_stamp(gmail: Mailbox) -> None:
    gmail.receive("t-stamped", NOW - HOUR, sender=FOUNDER_SENDER, headers={GAIA_MAIL_HEADER: "1"})
    gmail.receive("t-person", NOW - HOUR, sender=FOUNDER_SENDER)
    gmail.sorts = [_sorted({"kind": "reply", "title": "Aryan · hello"})]
    run = await _morning(await _desk())
    assert run.summary == "Read 1 new emails in 1 inboxes, followed 1 threads"
    assert (await _followed()).keys() == {"t-person"}


async def test_gaias_own_mail_is_neither_sorted_nor_counted(gmail: Mailbox) -> None:
    for _ in range(4):
        gmail.receive("t-own", NOW - HOUR, sender="GAIA Support <support@heygaia.io>")
    run = await _morning(await _desk())
    assert gmail.prompts == []
    assert run.summary == "Read 0 new emails in 1 inboxes, followed 0 threads"
    assert await mail_sender_repository.of_user(ME) == {}


async def test_a_morning_that_broke_off_is_done_again_with_nothing_doubled(
    gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    gmail.receive("t-reply", NOW - HOUR)
    receipt = gmail.receive("t-receipt", NOW - HOUR)
    gmail.buckets = {receipt: DeskBucket.FYI}
    gmail.sorts = [_sorted({"kind": "reply", "title": "Priya · floor plan"})]
    gmail.reports = [_report(fyi=["1 receipt · Shop"]), _report(fyi=["1 receipt · Shop"])]
    desk = await _desk()
    settle = acting._settle

    async def _dies(*_: object, **__: object) -> None:
        raise RuntimeError("the worker died")

    monkeypatch.setattr(acting, "_settle", _dies)
    run = await run_now(ME, desk.id, datetime.now(UTC))
    with pytest.raises(RuntimeError, match="the worker died"):
        await carry_out(run.id, do_the_work)
    assert (await task_repository.desk_progress(desk.id)) == DeskProgress()
    assert await _held() == []

    monkeypatch.setattr(acting, "_settle", settle)
    assert (await _morning(desk)).status == "success"
    assert await _held() == ["1 receipt · Shop"]
    assert len(await _followed()) == 1


async def test_gmail_being_down_fails_the_run_and_moves_nothing(gmail: Mailbox) -> None:
    gmail.unreadable = True
    desk = await _desk()
    run = await run_now(ME, desk.id, datetime.now(UTC))
    with pytest.raises(Exception, match="Gmail is down"):
        await carry_out(run.id, do_the_work)
    ended = await task_run_repository.get(run.id, user_id=ME)
    assert ended is not None
    assert (ended.status, ended.changed_something) == ("failed", False)
    assert ended.retry_at is not None
    assert await task_repository.desk_progress(desk.id) == DeskProgress()


async def test_what_other_apps_need_and_rules_code_cannot_follow_go_to_the_agent_once(
    gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _apps(user_id: str) -> set[str]:
        return {"gmail", "googlecalendar"} if user_id == ME else set()

    monkeypatch.setattr(reading, "get_connected_integration_ids", _apps)
    gmail.receive("t-hotel", NOW - HOUR, sender="Hotel <no-reply@hotel.in>")
    gmail.receive("t-flight", NOW - HOUR, sender="IndiGo <no-reply@goindigo.in>")
    gmail.sorts = [
        _sorted(
            {
                "kind": "fyi",
                "title": "IndiGo · Goa",
                "finding": "Flight to Goa · Fri 7:40am",
                "work": "Add the flight to Goa, Fri 9 Jan 7:40, to Google Calendar",
            },
            {"kind": "fyi", "work": "Add the hotel to Google Calendar"},
        )
    ]
    gmail.reports = [_report(rules_left=["Count the threads under Clients"])]
    desk = await _desk(*RULES)

    await _morning(desk)

    assert "Google Calendar" in gmail.prompts[0]
    assert "Never bring up Ahrefs" in gmail.prompts[0]
    (left,) = await task_event_repository.due_answers(datetime.now(UTC), limit=5)
    brief = TaskAnswer.model_validate(left.payload)
    assert brief.is_left_over
    assert (
        "- Add the flight to Goa, Fri 9 Jan 7:40, to Google Calendar (from IndiGo · Goa)\n"
        "- Add the hotel to Google Calendar (from t-hotel)\n"
        "- The user's rule for every morning: Count the threads under Clients\n"
    ) in brief.note


async def _knows(
    pg_engine: AsyncEngine, address: str, days: int, treatment: str | None, whose: str = ME
) -> None:
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO mail_senders (user_id, address, first_seen, last_seen, days, mails,"
                " treatment) VALUES (:me, :address, :first, :last, :days, 80, :treatment)"
            ),
            {
                "me": whose,
                "address": address,
                "first": (NOW - days * DAY).date(),
                "last": (NOW - DAY).date(),
                "days": days,
                "treatment": treatment,
            },
        )


async def test_senders_are_counted_by_day_and_a_conclusion_is_said_once(
    pg_engine: AsyncEngine, gmail: Mailbox, make_user: MakeUser
) -> None:
    for n in range(DESK_SUBJECTS_READ + 1):
        gmail.receive(
            f"t{n}",
            NOW - HOUR,
            sender="GitHub <notifications@github.com>",
            headers={"Subject": f"Build {n}"},
        )
    for n in range(3):
        gmail.receive(f"b{n}", NOW - HOUR, sender="CI <ci@build.io>")
    gmail.receive("t-once", NOW - HOUR, sender="Once <once@x.co>")
    gmail.buckets = {f"m{n}": DeskBucket.JUNK for n in range(1, 11)}
    note = SenderNote(
        address="notifications@github.com",
        treatment="build notifications; count only",
        line="GitHub notifications are low priority",
    )
    gmail.reports = [_report(senders=[note])]
    await _knows(pg_engine, "notifications@github.com", 3, None)
    # Another user hears from the same address; what is concluded here is not theirs.
    await make_user(SOMEONE_ELSE)
    await _knows(pg_engine, "notifications@github.com", 3, None, whose=SOMEONE_ELSE)
    desk = await _desk()

    await _morning(desk)
    # Once more the same day, with the same mail still in the window.
    async with pg_engine.begin() as connection:
        await connection.execute(text("DELETE FROM task_mail_cursors"))
    await _morning(desk)

    # Only the sender with days behind them is asked about, with what they wrote about.
    newest = "; ".join(f"Build {n}" for n in range(DESK_SUBJECTS_READ, 0, -1))
    assert f"notifications@github.com: {newest}\n" in f"{gmail.prompts[0]}\n"
    assert "ci@build.io" not in gmail.prompts[0]
    assert len(gmail.prompts) == 1
    senders = await mail_sender_repository.of_user(ME)
    assert senders.keys() == {"notifications@github.com", "ci@build.io"}
    github, build = senders["notifications@github.com"], senders["ci@build.io"]
    assert (github.days, github.mails, github.treatment) == (
        4,
        80 + 2 * (DESK_SUBJECTS_READ + 1),
        "build notifications; count only",
    )
    theirs = (await mail_sender_repository.of_user(SOMEONE_ELSE))["notifications@github.com"]
    assert (theirs.mails, theirs.treatment) == (80, None)
    assert (build.days, build.mails, build.treatment) == (1, 6, None)
    assert await _held() == ["GitHub notifications are low priority; reply to change"]


async def test_a_change_for_a_sender_is_offered_once(
    pg_engine: AsyncEngine, gmail: Mailbox, make_user: MakeUser
) -> None:
    await _knows(pg_engine, "n@github.com", 9, "build notifications")
    await _knows(pg_engine, "quiet@x.co", 2, None)
    await make_user(SOMEONE_ELSE)
    await _knows(pg_engine, "n@github.com", 9, "build notifications", whose=SOMEONE_ELSE)
    offer = "Archive GitHub notifications as they come? Reply yes or no."
    gmail.reports = [_report(suggestion=offer)]
    desk = await _desk()

    await _morning(desk)
    await _morning(desk)

    assert "YOU MAY SUGGEST a change for n@github.com" in gmail.prompts[0]
    assert len(gmail.prompts) == 1
    assert await _held() == [offer]
    today = datetime.now(UTC).date()
    mine, theirs = [await mail_sender_repository.of_user(each) for each in (ME, SOMEONE_ELSE)]
    assert {each.address: each.suggested_on for each in mine.values()} == {
        "n@github.com": today,
        "quiet@x.co": None,
    }
    assert theirs["n@github.com"].suggested_on is None


async def test_what_a_rule_wants_on_their_list_goes_there_once(gmail: Mailbox) -> None:
    receipt = gmail.receive("t-receipt", NOW - HOUR)
    gmail.buckets = {receipt: DeskBucket.FYI}
    item = ListItem(title="Renew the passport", due=date(2027, 3, 1))
    again, blank = ListItem(title="RENEW the passport", due=None), ListItem(title=" ", due=None)
    call = ListItem(title="Call the bank", due=None)
    gmail.reports = [
        _report(list_items=[blank, item, again, call]),
        _report(list_items=[item]),
    ]
    desk = await _desk("Put what mail asks of me on my own list")
    await _morning(desk)
    await _morning(desk)
    theirs = [
        task
        for task in await task_repository.list_open(ME, limit=50)
        if task.assignee is TaskAssignee.USER
    ]
    assert {(task.title, task.due_on, task.origin) for task in theirs} == {
        ("Renew the passport", date(2027, 3, 1), TaskOrigin.CHAT),
        ("Call the bank", None, TaskOrigin.CHAT),
    }
    assert len(theirs) == 2


async def test_a_user_with_no_brief_today_is_sent_the_findings(
    pg_engine: AsyncEngine, gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _none(_user_id: str) -> bool:
        return False

    monkeypatch.setattr(delivering, "brief_carries_today", _none)
    receipt = gmail.receive("t-receipt", NOW - HOUR)
    gmail.buckets = {receipt: DeskBucket.FYI}
    gmail.reports = [_report(fyi=["1 receipt · Shop", "1 report · Bank"])]
    await _morning(await _desk())
    assert await _held() == []
    assert await _sent(pg_engine) == [(ME, "1 receipt · Shop\n1 report · Bank")]


OBSERVED = """# Observations
## Senders
### sa@ahrefs.com
- conclusion: Ahrefs site audits; low priority, count only unless errors
- confidence: low
- daily counts: earlier: 4; 2026-12-04: 0; 2026-12-06: 1; 2026-12-07: 6
- last seen: 2026-12-16
### notifications@github.com
- conclusion: GitHub notification mail; automated, count only
- confidence: high; first seen: 2026-10-21; last seen: 2026-12-23; daily counts: earlier:49, 2026-12-22:8, 2026-12-23:7; suggested: 2026-12-11
### x@y.co
- conclusion:
## People
### Priya
- conclusion: a client
"""


def test_what_the_desk_learned_moves_from_its_file_to_the_table() -> None:
    seen = date(2026, 12, 23)
    assert migration.senders_in(OBSERVED, seen) == [
        {
            "address": "sa@ahrefs.com",
            "first_seen": date(2026, 12, 16),
            "last_seen": date(2026, 12, 16),
            "days": 2,
            "mails": 7,
            "treatment": "Ahrefs site audits; low priority, count only unless errors",
            "suggested_on": None,
        },
        {
            "address": "notifications@github.com",
            "first_seen": date(2026, 10, 21),
            "last_seen": seen,
            "days": 2,
            "mails": 15,
            "treatment": "GitHub notification mail; automated, count only",
            "suggested_on": date(2026, 12, 11),
        },
    ]
