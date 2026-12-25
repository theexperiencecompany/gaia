"""What each read of the tasks table finds: exactly the tasks its name says, out of a crowd of near misses."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.task_world import Find, finds_only_these
from tests.helpers import connect_postgres_app

from app.constants.task_work import InboxDeskAsk
from app.constants.tasks import (
    TaskAssignee,
    TaskDelivery,
    TaskDocumentKind,
    TaskFlag,
    TaskOrigin,
    TriggerKind,
    TriggerSetter,
    TriggerStatus,
)
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository as tasks
from app.db.unit_of_work import unit_of_work
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import (
    ChecklistItem,
    DeskProgress,
    TaskApp,
    TaskDocument,
    TaskLink,
    TaskNote,
    TaskProgress,
    TaskTriggerDocument,
    TaskTriggerUpdate,
)
from shared.py.ids import new_object_id

ME, OTHER = "6812f0b3c9a14e2b7d5a9b01", "6812f0b3c9a14e2b7d5a9b02"
NOW = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)
MINUTE, DAY = timedelta(minutes=1), timedelta(days=1)
GAIAS = {"assignee": TaskAssignee.GAIA}
DONE = {"completed_at": NOW}
OFF = {"paused_at": NOW}
THREAD = {"external_ref_source": ExternalRefSource.GMAIL_THREAD, "external_ref_id": "t1"}


@pytest.fixture(autouse=True)
async def _people(make_user: MakeUser) -> None:
    for person in (ME, OTHER):
        await make_user(person)


async def _make(**fields: object) -> str:
    given = {"title": "Task", "user_id": ME, "assignee": TaskAssignee.USER, "created_at": NOW}
    task = TaskDocument.model_validate({"id": new_object_id(), **given, **fields})
    return (await tasks.create(task)).id


def _due(at: datetime) -> dict[str, object]:
    return {"due_on": at.date(), "due_time": at.time(), "due_timezone": "UTC"}


MINE_ONLY = {"user_id": OTHER}
READS = {
    "open": Find(
        lambda limit: tasks.list_open(ME, limit=limit),
        [{}, {"created_at": NOW - DAY}],
        [MINE_ONLY, DONE, {**GAIAS, "system_key": "daily_briefing"}],
        is_limited=True,
    ),
    "done": Find(
        lambda limit: tasks.list_done(ME, limit=limit, since=NOW - DAY, before=NOW),
        [{"completed_at": NOW - MINUTE}, {"completed_at": NOW - DAY}],
        [
            MINE_ONLY,
            {"completed_at": None},
            {"completed_at": NOW},
            {"completed_at": NOW - DAY - MINUTE},
            {**GAIAS, "system_key": "daily_briefing"},
        ],
        is_limited=True,
    ),
    "all done": Find(
        lambda limit: tasks.list_done(ME, limit=limit),
        [{"completed_at": NOW}, {"completed_at": NOW - 900 * DAY}],
        [{"completed_at": None}],
        is_limited=True,
    ),
    "to ring": Find(
        lambda limit: tasks.due_to_ring(NOW, limit=limit),
        [_due(NOW - DAY), {**_due(NOW), "user_id": OTHER}],
        [
            _due(NOW + MINUTE),
            DONE,
            OFF,
            GAIAS,
            {"reminded_at": NOW},
            {"due_time": None},
            {"delivery": TaskDelivery.SILENT},
        ],
        is_limited=True,
    ),
    "past their last day": Find(
        lambda limit: tasks.past_last_day(NOW, limit=limit),
        [{"expires_at": NOW - DAY}, {"expires_at": NOW, "user_id": OTHER}],
        [
            {"expires_at": NOW + MINUTE},
            {"expires_at": None},
            DONE,
            OFF,
            {"flags": [TaskFlag.NEEDS_REPLY]},
            {"flags": [TaskFlag.WAITING_FOR_REPLY]},
        ],
        is_limited=True,
    ),
    "ignored": Find(
        lambda limit: tasks.ignored_since(NOW, limit=limit),
        [
            {"is_reminder": True, "reminder_count": 1, "reminded_at": NOW - DAY},
            {"is_reminder": True, "reminder_count": 1, "reminded_at": NOW, "user_id": OTHER},
        ],
        [
            {"reminded_at": NOW + MINUTE},
            {"is_reminder": False},
            {"reminder_count": 0},
            {"reminder_count": 2},
            DONE,
            OFF,
        ],
        is_limited=True,
    ),
    "set up by GAIA": Find(
        lambda _: tasks.system_tasks(ME),
        [{**GAIAS, "system_key": "a"}, {**GAIAS, "system_key": "b", **DONE}],
        [{**MINE_ONLY, "system_key": "c"}, {"system_key": None}],
        has_order=False,
    ),
    "told in the brief": Find(
        lambda _: tasks.told_in_brief(ME),
        [
            {**GAIAS, "delivery": TaskDelivery.BRIEF},
            {**GAIAS, "delivery": TaskDelivery.BRIEF, "created_at": NOW - DAY},
        ],
        [
            MINE_ONLY,
            DONE,
            {"assignee": TaskAssignee.USER},
            {"delivery": TaskDelivery.NOW},
            {"system_key": "a"},
            THREAD,
        ],
    ),
    "GAIA's that are on": Find(
        lambda _: tasks.live_of_gaia(ME),
        [GAIAS, {**GAIAS, "system_key": "a"}],
        [MINE_ONLY, DONE, OFF, {"assignee": TaskAssignee.USER}],
        has_order=False,
    ),
    "GAIA's that are open": Find(
        lambda _: tasks.open_of_gaia(ME),
        [{**GAIAS, "activity_at": NOW}, {**GAIAS, **OFF, "activity_at": NOW - DAY}],
        [MINE_ONLY, DONE, {"assignee": TaskAssignee.USER}],
    ),
    "what does anything by itself": Find(
        lambda _: tasks.acting_for(ME),
        [GAIAS, {"is_reminder": True}],
        [MINE_ONLY, DONE, OFF, {"assignee": TaskAssignee.USER}],
        has_order=False,
    ),
    "paused for a plan": Find(
        lambda _: tasks.paused_for(ME, DeactivationReason.SUBSCRIPTION_LAPSED),
        [{**OFF, "pause_reason": DeactivationReason.SUBSCRIPTION_LAPSED}],
        [
            MINE_ONLY,
            DONE,
            {"pause_reason": None},
            {"pause_reason": DeactivationReason.INTEGRATION_EXPIRED},
        ],
    ),
    "about a mail thread": Find(
        lambda _: tasks.about_thread(ME, "t1"),
        [THREAD, {**THREAD, **DONE, "created_at": NOW - DAY}],
        [
            MINE_ONLY,
            {"external_ref_id": "t2"},
            {"external_ref_source": ExternalRefSource.INBOX_DESK},
        ],
    ),
}


@pytest.mark.parametrize("find", READS.values(), ids=READS)
async def test_a_read_finds_what_its_name_says_and_nothing_like_it(find: Find) -> None:
    await finds_only_these(find, _make)


async def test_the_count_of_what_they_made_leaves_out_what_gaia_set_up() -> None:
    for fields in (
        GAIAS,
        {**GAIAS, **DONE, "origin": TaskOrigin.CHAT},
        {},
        {**GAIAS, **MINE_ONLY},
        {**GAIAS, "system_key": "a"},
        {**GAIAS, "origin": TaskOrigin.SYSTEM},
    ):
        await _make(**fields)
    assert await tasks.count_made(ME, TaskAssignee.GAIA) == 2


async def test_the_newest_open_task_about_a_thing_is_its_task() -> None:
    ref = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t1")
    assert await tasks.latest_about(ME, ref) is None
    await _make(**THREAD, **MINE_ONLY)
    await _make(**{**THREAD, "external_ref_id": "t2"})
    await _make(**{**THREAD, "external_ref_source": ExternalRefSource.INBOX_DESK})
    older = await _make(**THREAD, **DONE, created_at=NOW - 2 * DAY)
    newer = await _make(**THREAD, **DONE, created_at=NOW)
    assert older != newer
    assert (await _about(ref)).id == newer
    still_open = await _make(**THREAD, created_at=NOW - DAY)
    assert (await _about(ref)).id == still_open


async def _about(ref: ExternalRef) -> TaskDocument:
    task = await tasks.latest_about(ME, ref)
    assert task is not None
    return task


async def test_subtasks_come_in_the_order_they_were_made() -> None:
    parent, stranger = await _make(), await _make()
    second = await _make(parent_id=parent, created_at=NOW)
    first = await _make(parent_id=parent, created_at=NOW - DAY)
    await _make(parent_id=stranger)
    assert [task.id for task in await tasks.list_children(ME, parent)] == [first, second]
    assert await tasks.list_children(OTHER, parent) == []


async def test_titles_are_given_only_to_their_owner() -> None:
    mine, theirs, other = (
        await _make(title="Mine"),
        await _make(title="Theirs", **MINE_ONLY),
        await _make(),
    )
    assert await tasks.titles(ME, [mine, theirs]) == {mine: "Mine"}
    assert other not in await tasks.titles(ME, [mine])


async def test_a_task_is_found_by_the_end_of_its_id_and_never_by_a_pattern() -> None:
    mine = await _make()
    await _make(**MINE_ONLY)
    assert [task.id for task in await tasks.by_short_id(ME, mine[-8:])] == [mine]
    assert await tasks.by_short_id(ME, "%") == []


async def _lines(task_id: str) -> list[tuple[str, bool]]:
    return [(line.title, line.completed) for line in await tasks.checklist(task_id)]


async def test_a_checklist_keeps_its_order_through_every_edit(pg_engine: AsyncEngine) -> None:
    task, other = await _make(), await _make()
    line = {name: ChecklistItem(id=name.lower(), title=name) for name in "ABCD"}
    await tasks.add_checklist_items(task, [])
    await tasks.add_checklist_items(task, [line["A"], line["B"]])
    await tasks.add_checklist_items(task, [line["C"]])
    await tasks.add_checklist_items(other, [line["A"], line["D"]])
    await tasks.add_checklist_items(other, [line["B"]])
    assert await _lines(task) == [("A", False), ("B", False), ("C", False)]

    assert await tasks.edit_checklist_item(task, "a", title="A2", completed=True)
    assert await _lines(task) == [("A2", True), ("B", False), ("C", False)]
    assert await tasks.edit_checklist_item(task, "c", position=0)
    assert await _lines(task) == [("C", False), ("A2", True), ("B", False)]
    assert await tasks.remove_checklist_item(task, "a")
    await tasks.add_checklist_items(task, [line["D"]])
    assert await _lines(task) == [("C", False), ("B", False), ("D", False)]

    assert not await tasks.edit_checklist_item(task, "gone", title="X")
    assert not await tasks.remove_checklist_item(task, "gone")
    assert await _lines(other) == [("A", False), ("D", False), ("B", False)]
    # Places count from the top, as a line moved there leaves them.
    async with pg_engine.connect() as connection:
        places = await connection.scalars(
            text("SELECT position FROM task_checklist WHERE task_id = :id ORDER BY 1"),
            {"id": other},
        )
        assert list(places) == [0, 1, 2]


async def test_checklists_of_several_tasks_stay_apart_and_in_order() -> None:
    one, two, none = await _make(), await _make(), await _make()
    for task in (one, two):
        await tasks.add_checklist_items(
            task, [ChecklistItem(id=name, title=f"{name} {task}") for name in ("z", "y")]
        )
    lists = await tasks.checklists([one, two, none])
    assert {task: [line.id for line in lines] for task, lines in lists.items()} == {
        one: ["z", "y"],
        two: ["z", "y"],
    }
    assert await tasks.checklist(none) == []
    assert await tasks.whose_checklist_says([one, two], f"Z {one}".upper()) == {one}
    assert await tasks.whose_checklist_says([two], "z") == {two}
    assert await tasks.whose_checklist_says([one, two], "%") == set()


async def test_progress_counts_lines_and_subtasks_together() -> None:
    task, lines_only, none = await _make(), await _make(), await _make()
    for each in (task, lines_only):
        await tasks.add_checklist_items(
            each,
            [ChecklistItem(id="a", title="A", completed=True), ChecklistItem(id="b", title="B")],
        )
    for done in (DONE, DONE, {}):
        await _make(parent_id=task, **done)
    assert await tasks.progress([task, lines_only, none]) == {
        task: TaskProgress(done=3, total=5),
        lines_only: TaskProgress(done=1, total=2),
    }
    assert await tasks.progress([lines_only]) == {lines_only: TaskProgress(done=1, total=2)}


async def _listens(task_id: str, app: str, status: TriggerStatus = TriggerStatus.ACTIVE) -> None:
    trigger = await task_trigger_repository.create(
        TaskTriggerDocument(
            id=new_object_id(),
            task_id=task_id,
            user_id=ME,
            kind=TriggerKind.EVENT,
            set_by=TriggerSetter.USER,
            trigger_name="gmail_new_message",
            integration_id=app,
        )
    )
    if status is not TriggerStatus.ACTIVE:
        await task_trigger_repository.update(
            trigger.id, user_id=ME, update=TaskTriggerUpdate(status=status)
        )


async def test_the_apps_a_task_uses_and_whether_each_is_connected(
    pg_engine: AsyncEngine, make_integration: MakeIntegration
) -> None:
    for app in ("asana", "github", "gmail", "notion", "slack", "todoist"):
        await make_integration(app)
    await connect_postgres_app(pg_engine, ME, "slack", "connected")
    await connect_postgres_app(pg_engine, ME, "notion", "expired")
    await connect_postgres_app(pg_engine, OTHER, "gmail", "connected")
    task, other = await _make(), await _make()
    await tasks.replace_apps(task, ["todoist"])
    await tasks.replace_apps(task, ["slack", "notion", "gmail", "slack"])
    await tasks.replace_apps(other, ["asana"])
    # It listens to three more, one it uses anyway, and to one no longer.
    await _listens(task, "github")
    await _listens(task, "asana")
    await _listens(task, "slack")
    await _listens(task, "todoist", TriggerStatus.ENDED)
    own = [
        TaskApp(integration_id="slack", name="slack", is_connected=True, is_expired=False),
        TaskApp(integration_id="notion", name="notion", is_connected=False, is_expired=True),
        TaskApp(integration_id="gmail", name="gmail", is_connected=False, is_expired=False),
    ]
    heard, heard_too = (
        TaskApp(integration_id=app, name=app, is_connected=False, is_expired=False)
        for app in ("asana", "github")
    )
    assert await tasks.apps(ME, [task]) == {task: own}
    assert await tasks.apps(ME, [task, other], with_heard=True) == {
        task: [*own, heard, heard_too],
        other: [heard],
    }
    assert [each.id for each in await tasks.using_app(ME, "slack")] == [task]
    assert await tasks.using_app(OTHER, "slack") == []
    await tasks.replace_apps(task, [])
    assert await tasks.apps(ME, [task]) == {}


async def test_what_a_task_builds_on_is_kept_in_the_order_it_was_named(
    pg_engine: AsyncEngine,
) -> None:
    task, other = await _make(), await _make()
    first, second, third = [await _make(title=name) for name in ("Z first", "Y second", "X third")]
    await tasks.add_links(ME, task, [])
    await tasks.add_links(ME, task, [second, first, second])
    await tasks.add_links(ME, task, [third])
    await tasks.add_links(ME, other, [third])
    assert await tasks.related(ME, task) == [
        TaskLink(id=second, title="Y second"),
        TaskLink(id=first, title="Z first"),
        TaskLink(id=third, title="X third"),
    ]
    assert await tasks.related(OTHER, task) == []
    async with pg_engine.connect() as connection:
        places = await connection.scalars(
            text("SELECT position FROM task_links WHERE task_id = :id ORDER BY 1"), {"id": task}
        )
        assert list(places) == [0, 1, 2]


async def test_a_task_that_is_being_changed_can_still_be_written_about(
    pg_engine: AsyncEngine,
) -> None:
    """A run's event names its task: it must not wait for the page's edit of that task to end."""
    task = await _make()

    @unit_of_work
    async def _change_it_meanwhile() -> None:
        assert await tasks.lock(task, user_id=ME) is not None
        async with pg_engine.begin() as connection:
            await connection.execute(text("SET LOCAL lock_timeout = '1s'"))
            await connection.execute(
                text(
                    "INSERT INTO task_events (id, task_id, user_id, event_key, payload, ready_at)"
                    " VALUES ('e', :task, :me, 'k', '{}', now())"
                ),
                {"task": task, "me": ME},
            )

    await _change_it_meanwhile()


async def _canvas(task_id: str) -> TaskNote | None:
    kept = {note.kind: note for note in await tasks.notes(task_id)}
    return kept.get(TaskDocumentKind.CANVAS)


async def test_a_file_is_replaced_only_as_it_was_read() -> None:
    task, other = await _make(), await _make()
    canvas = TaskDocumentKind.CANVAS
    for each in (task, other):
        await tasks.write_note(each, TaskDocumentKind.ACTIVITY, "- made")
    assert await tasks.replace_note(task, None, canvas, "one")
    assert not await tasks.replace_note(task, None, canvas, "someone else's")
    read = await _canvas(task)
    assert read is not None and read.body == "one"
    assert await tasks.replace_note(task, read, canvas, "two")
    assert not await tasks.replace_note(task, read, canvas, "from an old reading")
    assert not await tasks.replace_note(task, read, canvas, " ")
    read = await _canvas(task)
    assert read is not None and read.body == "two"

    await tasks.write_note(other, canvas, "other")
    assert await tasks.notes_of([task, other], canvas) == {task: "two", other: "other"}
    assert await tasks.notes_of([task], canvas) == {task: "two"}
    assert await tasks.replace_note(task, read, canvas, " ")
    assert [note.body for note in await tasks.notes(task)] == ["- made"]
    assert (await _canvas(other)) is not None


async def test_writing_a_file_takes_its_place_and_nothing_takes_it_away() -> None:
    task, other = await _make(), await _make()
    for each in (task, other):
        for kind in (TaskDocumentKind.CANVAS, TaskDocumentKind.ACTIVITY):
            await tasks.write_note(each, kind, "one")
    await tasks.write_note(task, TaskDocumentKind.CANVAS, "two")
    # Its files come by name, whatever was written last.
    assert [note.body for note in await tasks.notes(task)] == ["one", "two"]
    await tasks.write_note(task, TaskDocumentKind.CANVAS, "\n")
    assert [note.kind for note in await tasks.notes(task)] == [TaskDocumentKind.ACTIVITY]
    assert len(await tasks.notes(other)) == 2


async def test_when_a_tasks_files_last_changed() -> None:
    task, other, none = await _make(), await _make(), await _make()
    for kind in (TaskDocumentKind.CANVAS, TaskDocumentKind.ACTIVITY):
        await tasks.write_note(task, kind, "one")
    await tasks.write_note(other, TaskDocumentKind.CANVAS, "one")
    last = max(note.updated_at for note in await tasks.notes(task))
    assert await tasks.notes_changed_at([task, none]) == {task: last}


async def test_mail_threads_are_counted_on_the_days_they_came_and_went() -> None:
    days = [NOW + n * DAY for n in range(4)]
    for number, (came, went) in enumerate(((0, 2), (0, None), (2, 2), (-1, 0))):
        await _make(
            **{**THREAD, "external_ref_id": f"t{number}"},
            created_at=NOW + came * DAY,
            completed_at=None if went is None else NOW + went * DAY,
        )
    await _make(created_at=NOW, completed_at=NOW)
    await _make(**THREAD, **MINE_ONLY, created_at=NOW)
    counted = await tasks.threads_by_day(ME, days)
    assert (counted.taken, counted.closed) == ([2, 0, 1], [1, 0, 2])


async def test_the_desk_never_reads_mail_twice_or_asks_twice() -> None:
    desk, other = await _make(**GAIAS), await _make(**GAIAS)
    day = date(2027, 1, 4)
    assert await tasks.desk_progress(desk) == DeskProgress()
    await tasks.note_desk_progress(desk, DeskProgress())
    await tasks.note_desk_progress(
        desk, DeskProgress(processed_at={"a": 10, "b": 10}, asked={InboxDeskAsk.TODOS: day})
    )
    await tasks.note_desk_progress(
        desk, DeskProgress(processed_at={"a": 20, "b": 5}, asked={InboxDeskAsk.TODOS: day + DAY})
    )
    assert await tasks.desk_progress(desk) == DeskProgress(
        processed_at={"a": 20, "b": 10}, asked={InboxDeskAsk.TODOS: day}
    )
    assert await tasks.desk_progress(other) == DeskProgress()
