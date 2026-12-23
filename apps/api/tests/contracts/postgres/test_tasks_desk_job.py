"""A morning at the Inbox desk: what needs the user is followed, the rest is said once, and no mail is passed over."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from importlib import import_module

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.mail_world import Mailbox, decision
from tests.contracts.postgres.task_world import ME
from tests.integration_account_factories import make_integration_account, make_integration_record

from app.constants.desk_buckets import DeskBucket
from app.constants.task_work import InboxDeskAsk
from app.constants.tasks import TaskAssignee, TaskDocumentKind, TaskFlag
from app.constants.user_activity import ActivityStatus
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
    TaskAnswer,
    TaskDocument,
    TaskExtras,
    TaskRunDocument,
)
from app.schemas.tasks import TaskCreateRequest
from app.services.canvas_markdown import starting_canvas
from app.services.mail import thread_reader
from app.services.tasks import threads, writing
from app.services.tasks.desk import INBOX_DESK_REF
from app.services.tasks.engine import checks, delivering
from app.services.tasks.engine.pipelines import do_the_work
from app.services.tasks.engine.running import carry_out
from app.services.tasks.engine.starting import run_now, start_due
from app.services.tasks.jobs.inbox_desk import acting, reading

UTC_ZONE = "UTC"
NOW = datetime.now(UTC).replace(microsecond=0)
HOUR, DAY = timedelta(hours=1), timedelta(days=1)
RULES = ["Never bring up Ahrefs", "Count the threads under Clients"]
migration = import_module("app.db.migrations.versions.0030_mail_senders")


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
    record = make_integration_record(make_integration_account("ca_1"), user_id=ME)

    async def _record(*_: object) -> object:
        return record

    async def _brief_today(_user_id: str) -> bool:
        return True

    monkeypatch.setattr(reading, "get_account_record", _record)
    monkeypatch.setattr(thread_reader, "get_account_record", _record)
    monkeypatch.setattr(delivering, "brief_carries_today", _brief_today)
    monkeypatch.setattr(threads, "_messages_in", lambda _ref: [])
    box = Mailbox()
    with box.open():
        yield box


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
    assert NOW.timestamp() <= read_at <= datetime.now(UTC).timestamp()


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
    async def _apps(_user_id: str) -> set[str]:
        return {"gmail", "googlecalendar"}

    monkeypatch.setattr(reading, "get_connected_integration_ids", _apps)
    gmail.receive("t-flight", NOW - HOUR, sender="IndiGo <no-reply@goindigo.in>")
    gmail.sorts = [
        _sorted(
            {
                "kind": "fyi",
                "title": "IndiGo · Goa",
                "finding": "Flight to Goa · Fri 7:40am",
                "work": "Add the flight to Goa, Fri 9 Jan 7:40, to Google Calendar",
            }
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
    assert "Add the flight to Goa, Fri 9 Jan 7:40, to Google Calendar" in brief.note
    assert "rule for every morning: Count the threads under Clients" in brief.note


async def _knows(pg_engine: AsyncEngine, address: str, days: int, treatment: str | None) -> None:
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO mail_senders (user_id, address, first_seen, last_seen, days, mails,"
                " treatment) VALUES (:me, :address, :first, :last, :days, 80, :treatment)"
            ),
            {
                "me": ME,
                "address": address,
                "first": (NOW - days * DAY).date(),
                "last": (NOW - DAY).date(),
                "days": days,
                "treatment": treatment,
            },
        )


async def test_senders_are_counted_by_day_and_a_conclusion_is_said_once(
    pg_engine: AsyncEngine, gmail: Mailbox
) -> None:
    for n in range(3):
        gmail.receive(f"t{n}", NOW - HOUR, sender="GitHub <notifications@github.com>")
        gmail.receive(f"b{n}", NOW - HOUR, sender="CI <ci@build.io>")
    gmail.receive("t-once", NOW - HOUR, sender="Once <once@x.co>")
    gmail.buckets = {f"m{n}": DeskBucket.JUNK for n in range(1, 8)}
    note = SenderNote(
        address="notifications@github.com",
        treatment="build notifications; count only",
        line="GitHub notifications are low priority",
    )
    gmail.reports = [_report(senders=[note])]
    await _knows(pg_engine, "notifications@github.com", 3, None)
    desk = await _desk()

    await _morning(desk)
    # Once more the same day, with the same mail still in the window.
    async with pg_engine.begin() as connection:
        await connection.execute(text("DELETE FROM task_mail_cursors"))
    await _morning(desk)

    # Only the sender with days behind them is asked about, with what they wrote about.
    assert "notifications@github.com: Floor plan; Floor plan; Floor plan" in gmail.prompts[0]
    assert "ci@build.io" not in gmail.prompts[0]
    assert len(gmail.prompts) == 1
    senders = await mail_sender_repository.of_user(ME)
    assert senders.keys() == {"notifications@github.com", "ci@build.io"}
    github, build = senders["notifications@github.com"], senders["ci@build.io"]
    assert (github.days, github.mails, github.treatment) == (
        4,
        86,
        "build notifications; count only",
    )
    assert (build.days, build.mails, build.treatment) == (1, 6, None)
    assert await _held() == ["GitHub notifications are low priority; reply to change"]


async def test_a_change_for_a_sender_is_offered_once(
    pg_engine: AsyncEngine, gmail: Mailbox
) -> None:
    await _knows(pg_engine, "n@github.com", 9, "build notifications")
    offer = "Archive GitHub notifications as they come? Reply yes or no."
    gmail.reports = [_report(suggestion=offer)]
    desk = await _desk()

    await _morning(desk)
    await _morning(desk)

    assert "YOU MAY SUGGEST a change for n@github.com" in gmail.prompts[0]
    assert len(gmail.prompts) == 1
    assert await _held() == [offer]


async def test_what_a_rule_wants_on_their_list_goes_there_once(gmail: Mailbox) -> None:
    receipt = gmail.receive("t-receipt", NOW - HOUR)
    gmail.buckets = {receipt: DeskBucket.FYI}
    item = ListItem(title="Renew the passport", due=date(2027, 3, 1))
    gmail.reports = [_report(list_items=[item]), _report(list_items=[item])]
    desk = await _desk("Put what mail asks of me on my own list")
    await _morning(desk)
    await _morning(desk)
    theirs = [
        task
        for task in await task_repository.list_open(ME, limit=50)
        if task.assignee is TaskAssignee.USER
    ]
    assert [(task.title, task.due_on) for task in theirs] == [
        ("Renew the passport", date(2027, 3, 1))
    ]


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
    async with pg_engine.connect() as connection:
        rows = await connection.execute(
            text("SELECT payload ->> 'message' FROM outbox WHERE effect = 'task_message'")
        )
        assert [row[0] for row in rows] == ["1 receipt · Shop\n1 report · Bank"]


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
