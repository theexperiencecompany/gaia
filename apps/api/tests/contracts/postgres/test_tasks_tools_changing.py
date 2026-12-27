"""What GAIA changes about a task when it is asked to: that, for the user who asked, and nothing else."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator, Mapping
from datetime import UTC, date, datetime, time, timedelta
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.task_chat import (
    CHAT,
    as_me,
    cards_shown,
    chat_world,
    completes,
    completes_by_default,
    says,
    shown_in,
    updates,
    updates_by_default,
)
from tests.contracts.postgres.task_world import ME, World
from tests.helpers import at, connect_postgres_app, present
import time_machine

from app.agents.tools import task_tools
from app.agents.tools.task_tools import (
    delete_tasks,
    get_task,
    run_task,
    start_task_when,
    stop_starting_task,
)
from app.constants.task_work import CANVAS_STANDING_RULES_SECTION
from app.constants.tasks import TaskDocumentKind
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.short_link_models import RecordTarget, ShortLinkTargetType
from app.models.task_models import TaskDocument, TaskTriggerDocument
from app.services.canvas_markdown import section_body
from app.services.links.placeholders import LINK_NOTE, link_placeholder
from app.services.tasks.errors import rule_broken
from app.services.tasks.notes import note_of
from app.utils.errors import AppError, create_error

EVERY_DAY = {"kind": "schedule", "cron": "0 9 * * *"}
NOT_THEIRS = {"error": "That task doesn't exist. Nothing was saved."}


@pytest.fixture(autouse=True)
def cards() -> Iterator[list[Mapping[str, object]]]:
    with cards_shown() as shown:
        yield shown


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    return await chat_world(pg_engine, make_user)


@pytest.fixture(autouse=True)
def _now(world: World) -> Iterator[None]:
    with time_machine.travel(world.now, tick=False):
        yield


async def _task(task_id: str) -> TaskDocument:
    return present(await task_repository.get(task_id, user_id=ME))


async def _starts(task_id: str) -> list[TaskTriggerDocument]:
    return (await task_trigger_repository.for_tasks(ME, [task_id])).get(task_id, [])


async def _changed(before: TaskDocument) -> dict[str, object]:
    """Return what is different about a task since it was read, but for when it was touched."""
    after = (await _task(before.id)).model_dump()
    was = before.model_dump()
    touched = {"updated_at", "activity_at"}
    return {name: now for name, now in after.items() if now != was[name] and name not in touched}


async def test_everything_asked_to_change_is_changed(
    world: World, make_integration: MakeIntegration, cards: list[Mapping[str, object]]
) -> None:
    for app in ("gmail", "slack"):
        await make_integration(app)
    trip, earlier = await world.make(title="Trip"), await world.make(title="Last trip")
    before = await _task(await world.make(title="Hotel", checklist=["Compare", "Book"]))
    compare, book = await task_repository.checklist(before.id)

    said = await updates(
        before.id,
        title="Find a hotel",
        details="In Alfama",
        due="2027-01-20T18:00",
        check_again="2027-01-06T10:00",
        waits_on="event",
        waiting_for="the hotel to answer",
        tell_on="telegram",
        apps=["gmail", "slack"],
        priority="high",
        add_steps=["Pay"],
        tick_steps=[compare.id],
        remove_steps=[book.id],
        part_of=trip,
        builds_on=[earlier],
        flags=["needs_reply"],
        worth_until="2027-02-01T09:00",
        reads_only=True,
    )

    assert await _changed(before) == {
        "title": "Find a hotel",
        # GAIA's wording from here on: what they called it is kept beside it.
        "title_they_wrote": "Hotel",
        "worded_through_seq": 0,
        "source_conversation_id": CHAT,
        "body": "In Alfama",
        "due_on": date(2027, 1, 20),
        "due_time": time(18),
        "due_timezone": "Asia/Kolkata",
        "due_at": datetime(2027, 1, 20, 12, 30, tzinfo=UTC),
        "waiting_on": "event",
        "waiting_for": "the hotel to answer",
        "delivery_channel": "telegram",
        "priority": "high",
        "parent_id": trip,
        "flags": ["needs_reply"],
        "expires_at": datetime(2027, 2, 1, 3, 30, tzinfo=UTC),
        "reads_only_from_apps": True,
    }
    [look] = await _starts(before.id)
    assert (look.set_by, look.next_fire_at) == ("gaia", datetime(2027, 1, 6, 4, 30, tzinfo=UTC))
    lines = [(line.title, line.completed) for line in await task_repository.checklist(before.id)]
    assert lines == [("Compare", True), ("Pay", False)]

    shown = at(said, "task")
    assert said["result"] == "Saved."
    assert shown["starts"][0]["next_fire_at"] == "2027-01-06T10:00+05:30"
    assert {app["id"] for app in shown["apps"]} == {"gmail", "slack"}
    assert shown["builds_on"] == [{"id": earlier, "title": "Last trip"}]
    assert shown_in(cards) == [("updated", ["Find a hotel"])]


async def test_one_change_changes_one_thing(world: World) -> None:
    before = await _task(
        await world.make(EVERY_DAY, title="Sum up the news", reads_only_from_apps=True)
    )
    for asked, changed in (
        ({"paused": True}, {"paused_at": world.now}),
        ({"paused": False}, {}),
        ({"tells": "silent"}, {"delivery": "silent"}),
        ({"reads_only": False}, {"delivery": "silent", "reads_only_from_apps": False}),
        (
            {"worth_until": "2w"},
            {
                "delivery": "silent",
                "reads_only_from_apps": False,
                "expires_at": world.now + timedelta(days=14),
            },
        ),
        ({"worth_until": ""}, {"delivery": "silent", "reads_only_from_apps": False}),
    ):
        assert (await updates(before.id, **asked))["result"] == "Saved."
        assert await _changed(before) == changed


async def test_a_task_is_opened_again_only_when_asked(world: World) -> None:
    task_id = await world.make(title="Chase the rent")
    await world.change(task_id, is_done=True)

    await updates_by_default(task_id, priority="low")
    assert (await _task(task_id)).completed_at is not None
    await updates(task_id, reopen=True)
    assert (await _task(task_id)).completed_at is None


async def test_a_to_do_becomes_a_reminder_and_then_gaias(world: World) -> None:
    task_id = await world.make(title="Call mum", assignee="user")

    await updates(task_id, due="2h", remind=True)
    ringing = await _task(task_id)
    # Two hours after six in the morning where they are.
    assert (ringing.is_reminder, ringing.due_time) == (True, time(8))
    outside = as_me(connected_app_grant_id="g")
    refused = await updates(task_id, outside, who="gaia")
    assert str(refused["error"]).startswith("A connected app can add the user's own to-dos")
    assert (await _task(task_id)).assignee == "user"
    await updates(task_id, who="gaia")
    assert (await _task(task_id)).assignee == "gaia"


async def test_a_time_that_cannot_be_read_is_refused_by_its_name(world: World) -> None:
    task_id = await world.make(title="Chase the rent")

    said = await updates(task_id, worth_until="2027-01-01T09:00")

    assert said == {
        "error": "worth_until has already passed; give a time in the future. Nothing was saved."
    }


async def test_a_rule_is_dated_by_the_day_it_is_where_they_are(world: World) -> None:
    task_id = await world.make(EVERY_DAY)

    with time_machine.travel(datetime(2027, 1, 4, 20, tzinfo=UTC), tick=False):
        record = {"log": "They want fewer mails"}
        await updates(task_id, add_rule="skip newsletters", record=record)

    canvas = present(await note_of(task_id, TaskDocumentKind.CANVAS)).body
    assert section_body(canvas, CANVAS_STANDING_RULES_SECTION) == "- 2027-01-05: skip newsletters"
    log = present(await note_of(task_id, TaskDocumentKind.ACTIVITY)).body
    assert log == "- 2027-01-04T20:00:00+00:00 They want fewer mails"


async def test_the_users_own_keeps_no_rules_and_is_told_where_to_write_instead(
    world: World,
) -> None:
    task_id = await world.make(title="Buy milk", assignee="user")

    assert await updates(task_id, add_rule="organic only") == {
        "error": "Only a task GAIA does has notes and rules; for the user's own, use details. "
        "Nothing was saved."
    }


@pytest.mark.parametrize(
    ("start", "first"),
    [
        ({"kind": "at", "at": "2027-01-05T09:00"}, datetime(2027, 1, 5, 3, 30, tzinfo=UTC)),
        (EVERY_DAY, datetime(2027, 1, 4, 3, 30, tzinfo=UTC)),
    ],
    ids=["once", "every day"],
)
@pytest.mark.parametrize(("asked_by_user", "set_by"), [(True, "user"), (False, "gaia")])
async def test_a_start_keeps_the_users_clock_and_who_asked_for_it(
    world: World,
    cards: list[Mapping[str, object]],
    start: dict[str, str],
    first: datetime,
    asked_by_user: bool,
    set_by: str,
) -> None:
    task_id = await world.make(title="Sum up the news")

    said = await says(start_task_when, task_id=task_id, start=start, asked_by_user=asked_by_user)

    [kept] = await _starts(task_id)
    assert (kept.set_by, kept.next_fire_at) == (set_by, first)
    assert said["result"] == "Saved."
    assert at(said, "task", "starts", 0, "next_fire_at").endswith("T09:00+05:30")
    assert shown_in(cards) == [("updated", ["Sum up the news"])]
    assert at(cards, 0, "task_data", "tasks", 0, "triggers", 0, "id") == kept.id


async def test_a_start_listens_to_the_account_that_was_named(
    world: World, make_integration: MakeIntegration
) -> None:
    await make_integration("gmail")
    await connect_postgres_app(world.db, ME, "gmail", accounts=["home", "work"])
    task_id = await world.make(title="Read my mail")
    mail = {"kind": "event", "event": {"name": "gmail_new_message", "account": "work"}}

    await says(start_task_when, task_id=task_id, start=mail, asked_by_user=True)

    [kept] = await _starts(task_id)
    assert kept.account_id == "work"


async def test_a_start_is_taken_away_whoever_set_it(
    world: World, cards: list[Mapping[str, object]]
) -> None:
    task_id = await world.make(EVERY_DAY, title="Sum up the news")
    await world.listen(task_id, set_by="gaia")
    starts = {start.kind.value: start.id for start in await _starts(task_id)}

    said = await says(stop_starting_task, task_id=task_id, start_id=starts["event"])
    assert said["result"] == "Saved."
    [left] = at(said, "task", "starts")
    assert (left["id"], left["next_fire_at"]) == (starts["schedule"], "2027-01-04T09:00+05:30")
    said = await says(stop_starting_task, task_id=task_id, start_id=starts["schedule"])

    assert "starts" not in at(said, "task")
    assert await _starts(task_id) == []
    assert shown_in(cards) == [("updated", ["Sum up the news"])] * 2


async def test_finishing_work_hands_over_its_link_and_says_what_was_achieved(
    world: World, cards: list[Mapping[str, object]]
) -> None:
    task_id = await world.make(title="Sign the lease")

    said = await completes(task_id, outcome="It is signed")

    link = link_placeholder(RecordTarget(type=ShortLinkTargetType.TODO_DELIVERABLE, id=task_id))
    assert said == {"result": f"Finished. {LINK_NOTE} Link to the result: {link}"}
    task = await _task(task_id)
    assert (task.completed_at, task.completed_by) == (world.now, "gaia")
    log = present(await note_of(task_id, TaskDocumentKind.ACTIVITY)).body
    assert log == "- 2027-01-04T00:30:00+00:00 Finished: It is signed"
    assert shown_in(cards) == [("finished", ["Sign the lease"])]


async def test_finishing_work_whose_link_cannot_be_made_is_still_said(world: World) -> None:
    task_id = await world.make(title="Sign the lease")

    with patch.object(task_tools, "attach_link", AsyncMock(return_value=None)) as asked:
        said = await completes(task_id, outcome="It is signed")

    assert said == {"result": "Finished."}
    asked.assert_awaited_once_with(
        ME, RecordTarget(type=ShortLinkTargetType.TODO_DELIVERABLE, id=task_id)
    )


async def test_work_that_repeats_ends_only_when_it_is_over_for_good(world: World) -> None:
    task_id = await world.make(EVERY_DAY, title="Sum up the news")

    for said in (
        await completes(task_id, outcome="Sent today's"),
        await completes_by_default(task_id, outcome="Sent today's"),
    ):
        assert said == {
            "error": "This one repeats, and one finished run doesn't end it: leave it. If the user "
            "asked to stop it for good, set stop_repeating. Nothing was saved."
        }
    assert (await _task(task_id)).completed_at is None

    await completes(task_id, outcome="They stopped it", stop_repeating=True)
    assert (await _task(task_id)).completed_at == world.now


async def test_their_own_that_repeats_is_ticked_until_its_next_day_begins(world: World) -> None:
    task_id = await world.make(EVERY_DAY, title="Stretch", assignee="user")

    assert await completes(task_id, outcome="x") == {"result": "Ticked."}

    task = await _task(task_id)
    # Tomorrow's nine in the morning where they are; it is still on.
    assert (task.completed_at, task.done_until) == (None, datetime(2027, 1, 5, 3, 30, tzinfo=UTC))


async def test_deleted_tasks_go_with_their_pieces_and_leave_a_card(
    world: World, cards: list[Mapping[str, object]]
) -> None:
    trip = await world.make(EVERY_DAY, title="Trip")
    milk = await world.make(title="Buy milk", assignee="user")
    hotel = await world.make(title="Hotel", parent_id=trip)

    assert await says(delete_tasks, task_ids=[trip, "nobody's"]) == NOT_THEIRS
    assert await task_repository.get(trip, user_id=ME) is not None

    assert await says(delete_tasks, task_ids=[trip, milk]) == {"result": "Deleted: Trip, Buy milk"}
    for gone in (trip, milk, hotel):
        assert await task_repository.get(gone, user_id=ME) is None
    assert shown_in(cards) == [("deleted", ["Trip", "Buy milk"])]
    # As it was: what started it is still on its card.
    assert at(cards, 0, "task_data", "tasks", 0, "triggers", 0, "cron") == EVERY_DAY["cron"]


async def test_a_task_started_by_hand_is_handed_to_a_worker(
    world: World, cards: list[Mapping[str, object]]
) -> None:
    task_id = await world.make(title="Sum up the news")

    with patch.object(task_tools, "enqueue_run", AsyncMock()) as enqueue:
        said = await says(run_task, task_id=task_id)

    assert said == {"result": "Started. It tells the user itself; do not wait for it."}
    run = await world.live(task_id)
    assert run.started_at == world.now
    enqueue.assert_awaited_once_with(run.id)
    assert shown_in(cards) == [("started", ["Sum up the news"])]


def _at(tool: BaseTool) -> Callable[..., Awaitable[dict[str, object]]]:
    """Call a tool that takes one task's id, the way updates and completes are called."""

    async def called(task_id: str, config: RunnableConfig, **asked: object) -> dict[str, object]:
        return await says(tool, config, task_id=task_id, **asked)

    return called


@pytest.mark.parametrize(
    ("call", "asked"),
    [
        (updates, {"title": "Mine now"}),
        (updates, {"add_rule": "tell me too"}),
        (_at(start_task_when), {"start": EVERY_DAY, "asked_by_user": True}),
        (_at(stop_starting_task), {"start_id": "any"}),
        (completes, {"outcome": "x"}),
        (_at(run_task), {}),
        (_at(get_task), {}),
    ],
    ids=["change", "rule", "start", "stop", "finish", "run", "read"],
)
async def test_nobody_reaches_another_persons_task(
    world: World,
    make_user: MakeUser,
    cards: list[Mapping[str, object]],
    call: Callable[..., Awaitable[dict[str, object]]],
    asked: dict[str, object],
) -> None:
    task_id = await world.make(title="Sum up the news")
    before = await _task(task_id)
    stranger = as_me(user_id=await make_user("6812f0b3c9a14e2b7d5a9b02"))

    assert await call(task_id, stranger, **asked) == NOT_THEIRS

    assert (await _task(task_id), await _starts(task_id), cards) == (before, [], [])
    assert await task_repository.notes(task_id) == []


@pytest.mark.parametrize(
    ("refused", "told"),
    [
        (rule_broken("Give it a time"), "Give it a time. Nothing was saved."),
        (rule_broken("It is over."), "It is over. Nothing was saved."),
        (
            create_error("You have no brief", fix="Turn it on."),
            "You have no brief. Turn it on. Nothing was saved.",
        ),
    ],
    ids=["a rule", "said as a sentence", "with what to do"],
)
async def test_a_refusal_reads_as_sentences_and_says_nothing_was_saved(
    refused: AppError, told: str
) -> None:
    async def _asks(first: int, *, second: int) -> dict[str, object]:
        if first == second:
            raise refused
        return {"result": first + second}

    # Wrapped here, for the tools themselves were when their module was read.
    answers = task_tools._tells_refusals(_asks)

    assert await answers(1, second=1) == {"error": told}
    assert await answers(1, second=2) == {"result": 3}
