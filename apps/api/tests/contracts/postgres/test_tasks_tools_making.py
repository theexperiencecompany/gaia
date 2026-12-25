"""What GAIA puts on the Tasks page when it is asked to: every thing said is kept, and nothing that was not."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import UTC, date, datetime, time
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.mail_world import Mailbox
from tests.contracts.postgres.task_chat import (
    AS_ME,
    CHAT,
    as_me,
    cards_shown,
    chat_world,
    says,
    says_by_default,
    shown_in,
)
from tests.contracts.postgres.task_world import ME, World
from tests.helpers import at, connect_postgres_app, present
import time_machine

from app.agents.tools.task_tools import create_task
from app.constants.tasks import TaskDocumentKind
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.task_models import TaskDocument, TaskTriggerDocument
from app.services.canvas_markdown import section_body
from app.services.tasks import threads
from app.services.tasks.notes import note_of

SAVED_NOTHING = " Nothing was saved."
EVERY_MONDAY = {"kind": "schedule", "cron": "0 9 * * 1"}
RULED = "# Visa\n\n## Standing rules\n- never call them"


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


@pytest.fixture
def gmail() -> Iterator[Mailbox]:
    box = Mailbox()
    with box.open(), patch.object(threads, "_messages_in", lambda _ref: []):
        yield box


async def _made(**asked: object) -> TaskDocument:
    """Have the tool make a task and return it as it is stored."""
    return await _stored(await says(create_task, **asked))


async def _stored(said: dict[str, object]) -> TaskDocument:
    assert at(said, "result") == "Created."
    return present(await task_repository.get(str(at(said, "task", "id")), user_id=ME))


async def _starts(task: TaskDocument) -> list[TaskTriggerDocument]:
    return (await task_trigger_repository.for_tasks(ME, [task.id])).get(task.id, [])


async def _titles() -> list[str]:
    return sorted(task.title for task in await task_repository.list_open(ME))


def _said_of(task: TaskDocument) -> dict[str, object]:
    """Return what the tool can say of a task beyond its title."""
    return task.model_dump(
        include={
            "assignee",
            "body",
            "priority",
            "parent_id",
            "is_reminder",
            "due_on",
            "due_time",
            "due_timezone",
            "waiting_on",
            "waiting_for",
            "expires_at",
            "delivery",
            "delivery_channel",
            "reads_only_from_apps",
            "flags",
            "origin",
            "source_conversation_id",
        }
    )


NOTHING_SAID: Mapping[str, object] = {
    "assignee": "gaia",
    "body": None,
    "priority": "none",
    "parent_id": None,
    "is_reminder": False,
    "due_on": None,
    "due_time": None,
    "due_timezone": None,
    "waiting_on": None,
    "waiting_for": None,
    "expires_at": None,
    "delivery": "now",
    "delivery_channel": None,
    "reads_only_from_apps": False,
    "flags": [],
    "origin": "chat",
    "source_conversation_id": CHAT,
}


async def test_all_that_was_said_of_gaias_work_is_kept(
    world: World, make_integration: MakeIntegration, cards: list[Mapping[str, object]]
) -> None:
    await make_integration("gmail")
    earlier = await world.make(title="Last year's visa")

    said = await says(
        create_task,
        who="gaia",
        title="Chase the visa",
        details="Ask the office where it stands",
        due="2027-02-10T09:30",
        starts=[{"kind": "at", "at": "2027-01-05T09:00"}],
        check_again="2027-01-06T10:00",
        waits_on="event",
        waiting_for="the office to answer",
        tell_on="telegram",
        apps=["gmail"],
        priority="high",
        checklist=["Write", "Call"],
        builds_on=[earlier],
        done_when=["The visa is issued"],
        evidence="A mail from the office",
        flags=["action_needed"],
        worth_until="2027-03-01T09:00",
        reads_only=True,
    )

    task = await _stored(said)
    assert _said_of(task) == {
        **NOTHING_SAID,
        "body": "Ask the office where it stands",
        "priority": "high",
        "due_on": date(2027, 2, 10),
        "due_time": time(9, 30),
        "due_timezone": "Asia/Kolkata",
        "waiting_on": "event",
        "waiting_for": "the office to answer",
        # Nine in the morning where they are.
        "expires_at": datetime(2027, 3, 1, 3, 30, tzinfo=UTC),
        "delivery_channel": "telegram",
        "reads_only_from_apps": True,
        "flags": ["action_needed"],
    }
    assert {(start.set_by, start.next_fire_at) for start in await _starts(task)} == {
        ("user", datetime(2027, 1, 5, 3, 30, tzinfo=UTC)),
        ("gaia", datetime(2027, 1, 6, 4, 30, tzinfo=UTC)),
    }
    canvas = present(await note_of(task.id, TaskDocumentKind.CANVAS)).body
    assert canvas.startswith("# Chase the visa\n")
    assert section_body(canvas, "Done when") == "- The visa is issued"
    assert section_body(canvas, "Evidence") == "A mail from the office"

    # What it reads back is on the user's clock, and the user sees its card.
    shown = at(said, "task")
    assert sorted(start["next_fire_at"] for start in shown["starts"]) == [
        "2027-01-05T09:00+05:30",
        "2027-01-06T10:00+05:30",
    ]
    assert [line["title"] for line in shown["checklist"]] == ["Write", "Call"]
    assert shown["builds_on"] == [{"id": earlier, "title": "Last year's visa"}]
    assert [app["id"] for app in shown["apps"]] == ["gmail"]
    assert shown_in(cards) == [("created", ["Chase the visa"])]


@pytest.mark.usefixtures("world")
async def test_what_was_not_said_is_not_made_up() -> None:
    # Its details only say its title again.
    asked = {"title": "Watch Malcolm X", "details": "watch Malcolm X."}
    task = await _made(who="gaia", only_when_asked=True, **asked)

    assert _said_of(task) == NOTHING_SAID
    assert await _starts(task) == []


@pytest.mark.usefixtures("world")
async def test_a_call_that_leaves_every_choice_out_chooses_none() -> None:
    theirs = await _stored(await says_by_default(create_task, title="Buy milk", who="user"))
    on_request = await says_by_default(
        create_task, title="Plan the trip", who="gaia", only_when_asked=True
    )

    assert not theirs.is_reminder
    assert not (await _stored(on_request)).reads_only_from_apps
    forgotten = await says_by_default(create_task, title="Chase the rent", who="gaia")
    assert "needs a next step" in str(forgotten["error"])


@pytest.mark.usefixtures("world")
async def test_what_is_known_already_is_in_its_notes_from_the_start() -> None:
    notes = "# Visa\n\n## Key Details\n- case: 4411"
    task = await _made(who="gaia", title="Chase the visa", only_when_asked=True, notes=notes)

    canvas = present(await note_of(task.id, TaskDocumentKind.CANVAS)).body
    assert section_body(canvas, "Key Details") == "- case: 4411"


@pytest.mark.usefixtures("world")
async def test_a_reminder_said_as_a_while_from_now_rings_on_the_users_clock() -> None:
    task = await _made(who="user", title="Call mum", due="2h", remind=True)

    assert _said_of(task) == {
        **NOTHING_SAID,
        "assignee": "user",
        "is_reminder": True,
        "due_on": date(2027, 1, 4),
        "due_time": time(8),
        "due_timezone": "Asia/Kolkata",
    }


async def test_a_piece_of_a_task_reports_to_it_unless_it_is_about_mail(
    world: World, gmail: Mailbox
) -> None:
    trip = await world.make(title="Plan the trip")
    gmail.receive("t-1", world.now)

    hotel = await _made(who="gaia", title="Find a hotel", part_of=trip, only_when_asked=True)
    visa = await _made(who="gaia", title="Visa mail", part_of=trip, email_thread="t-1")

    assert (hotel.parent_id, hotel.delivery) == (trip, "silent")
    assert (visa.parent_id, visa.delivery) == (trip, "now")


@pytest.mark.usefixtures("world")
async def test_a_look_with_no_reason_given_waits_for_time_alone() -> None:
    task = await _made(who="gaia", title="Chase the rent", check_again="3d")

    assert (task.waiting_on, task.waiting_for) == ("time", None)


async def test_a_start_listens_to_the_account_that_was_named(
    world: World, make_integration: MakeIntegration
) -> None:
    await make_integration("gmail")
    await connect_postgres_app(world.db, ME, "gmail", accounts=["home", "work"])
    mail = {"kind": "event", "event": {"name": "gmail_new_message", "account": "work"}}

    [start] = await _starts(await _made(who="gaia", title="Read my mail", starts=[mail]))

    assert (start.trigger_name, start.account_id) == ("gmail_new_message", "work")


@pytest.mark.usefixtures("world")
@pytest.mark.parametrize(
    ("asked", "why"),
    [
        (
            {"who": "gaia"},
            "A task of yours needs a next step or it is forgotten: starts, or check_again with "
            "waits_on. If only the user starts it, set only_when_asked.",
        ),
        (
            {"who": "gaia", "waits_on": "event"},
            "Say when to look again too: check_again, e.g. '3d'.",
        ),
        (
            {"who": "gaia", "waiting_for": "Rahul"},
            "Say when to look again too: check_again, e.g. '3d'.",
        ),
        (
            {"who": "user", "check_again": "3d"},
            "check_again is for a task GAIA does; for the user's own, use due.",
        ),
        (
            {"who": "gaia", "only_when_asked": True, "worth_until": "2027-01-01T09:00"},
            "worth_until has already passed; give a time in the future.",
        ),
    ],
    ids=["no next step", "waits, no look", "waits for someone, no look", "theirs", "over already"],
)
async def test_what_cannot_be_is_refused_with_what_to_do_instead(
    asked: dict[str, object], why: str
) -> None:
    said = await says(create_task, title="Chase the rent", **asked)

    assert said == {"error": why + SAVED_NOTHING}
    assert await _titles() == []


@pytest.mark.parametrize(
    "config",
    [as_me(connected_app_grant_id="grant"), RunnableConfig(configurable={"user_id": ME})],
    ids=["an app they connected", "no chat of theirs"],
)
@pytest.mark.usefixtures("world")
async def test_only_a_chat_with_gaia_gives_it_work(config: RunnableConfig) -> None:
    refused = await says(create_task, config, who="gaia", title="Mail Rahul", only_when_asked=True)
    theirs = await says(create_task, config, who="user", title="Buy milk")

    assert refused == {
        "error": "A connected app can add the user's own to-dos and reminders. Work for GAIA has "
        "to be asked for in GAIA." + SAVED_NOTHING
    }
    assert theirs["result"] == "Created."


@pytest.mark.parametrize(
    ("config", "is_a_piece", "notes", "is_refused"),
    [
        (as_me(execution_mode="background"), True, RULED, True),
        (as_me(execution_mode="background"), True, "# Visa\n\n## Context\nslow office", False),
        (as_me(execution_mode="background"), False, RULED, False),
        (AS_ME, True, RULED, False),
    ],
    ids=["a run on its own", "without rules", "no piece of a task", "the user is there"],
)
async def test_a_run_nobody_is_in_gives_a_piece_of_its_task_no_rules(
    world: World, config: RunnableConfig, is_a_piece: bool, notes: str, is_refused: bool
) -> None:
    part_of = {"part_of": await world.make(title="Move to Lisbon")} if is_a_piece else {}

    said = await says(
        create_task,
        config,
        who="gaia",
        title="Visa",
        notes=notes,
        only_when_asked=True,
        **part_of,
    )

    if is_refused:
        assert said == {
            "error": "Standing rules hold only the user's own words, and nobody is in this run. "
            "Say what you noticed in the record." + SAVED_NOTHING
        }
    else:
        assert said["result"] == "Created."


@pytest.mark.usefixtures("world")
async def test_a_run_that_may_only_read_hands_on_no_more_than_that() -> None:
    reading = as_me(apps_read_only=True)
    work = await says(create_task, reading, who="gaia", title="Read mail", only_when_asked=True)
    theirs = await says(create_task, reading, who="user", title="Buy milk")

    assert (await _stored(work)).reads_only_from_apps
    assert not (await _stored(theirs)).reads_only_from_apps


@pytest.mark.usefixtures("world")
async def test_results_go_to_the_daily_brief_only_when_there_is_one() -> None:
    asked = {"who": "gaia", "title": "Sum up the news", "only_when_asked": True, "tells": "brief"}
    has_one = await _made(**asked)
    state = await briefing_state_repository.state_for(ME)
    daily = state.schedule.daily.model_copy(update={"enabled": False})
    off = state.model_copy(update={"schedule": state.schedule.model_copy(update={"daily": daily})})
    with patch.object(
        briefing_state_repository, "state_for", AsyncMock(side_effect={ME: off}.__getitem__)
    ):
        refused = await says(create_task, **asked)

    assert has_one.delivery == "brief"
    assert refused == {
        "error": "You get no daily brief, so results cannot be added to one. Choose Tell me now or "
        "Don't notify me, or turn on daily briefs in Settings." + SAVED_NOTHING
    }


async def test_only_the_very_same_to_do_is_the_one_they_already_have(world: World) -> None:
    await world.make(title="Stretch")
    stretch = {"who": "user", "title": "Stretch", "remind": True, "starts": [EVERY_MONDAY]}
    first = await says(create_task, **stretch)
    again = await says(create_task, **stretch)

    assert again["result"] == "They already have this one; nothing was added."
    assert at(again, "task", "id") == at(first, "task", "id")
    for other in (
        {**stretch, "title": "Swim"},
        {**stretch, "remind": False},
        {**stretch, "due": "2027-01-11"},
        {**stretch, "starts": [{**EVERY_MONDAY, "cron": "0 9 * * 2"}]},
        {"who": "user", "title": "Stretch"},
    ):
        assert at(await says(create_task, **other), "result") == "Created."
    # A start only GAIA's work can have is refused, never taken for the to-do without one.
    refused = await says(create_task, who="user", title="Stretch", starts=[{"kind": "webhook"}])
    assert refused == {
        "error": "Your own task can repeat; anything else needs GAIA to do it." + SAVED_NOTHING
    }


@pytest.mark.usefixtures("world")
async def test_a_note_with_a_to_do_they_have_is_said_to_be_left_out() -> None:
    await says(create_task, who="user", title="Thesis defence")
    again = await says(create_task, who="user", title="Thesis defence", notes="Room B14")

    assert again["result"] == (
        "They already have this one; nothing was added. Its note was not kept: add it to its "
        "details with update_task."
    )


async def test_a_mail_thread_has_one_task_that_comes_back_when_it_was_finished(
    world: World, gmail: Mailbox, make_integration: MakeIntegration
) -> None:
    await make_integration("gmail")
    await connect_postgres_app(world.db, ME, "gmail", accounts=["work"])
    gmail.receive("t-1", world.now)
    asked = {"who": "gaia", "title": "Priya · plan", "email_thread": "t-1"}

    task = await _made(**asked)
    open_already = await says(create_task, **asked)
    await world.change(task.id, is_done=True)
    came_back = await says(create_task, **asked)

    assert task.external_ref_account == "work"
    assert open_already["result"] == (
        "Nothing was made: this thread has an open task already. Change that one with update_task."
    )
    assert came_back["result"] == (
        "This thread's finished task is open again, with its history. Your notes were not written: "
        "say where it stands now with update_task's record."
    )
    assert at(open_already, "task", "id") == at(came_back, "task", "id") == task.id


@pytest.mark.usefixtures("world", "gmail")
async def test_an_account_they_do_not_have_is_named_in_the_refusal() -> None:
    said = await says(
        create_task, who="gaia", title="Priya", email_thread="t-1", email_account="work"
    )

    assert said == {
        "error": "Error: no Gmail account is named 'work'. Its accounts: ." + SAVED_NOTHING
    }
