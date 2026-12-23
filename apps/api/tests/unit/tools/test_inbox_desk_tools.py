"""record_inbox_desk_progress: what it refuses before any write, and whose desk it writes."""

from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from langchain_core.runnables import RunnableConfig
import time_machine

from app.agents.tools.inbox_desk_tools import record_inbox_desk_progress
from app.constants.task_work import InboxDeskAsk
from app.constants.tasks import TaskAssignee, TaskOrigin
from app.db.repositories.tasks import task_repository
from app.models.external_ref_models import ExternalRefSource
from app.models.task_models import DeskProgress, TaskDocument
from tests.helpers import last_await

USER_ID = "507f1f77bcf86cd799439011"
CONFIG = RunnableConfig(configurable={"user_id": USER_ID})
NOW = "2026-12-02T03:36:00Z"
NOW_SECONDS = 1796182560
DESK = TaskDocument(
    id="desk-1",
    user_id=USER_ID,
    title="Inbox desk",
    assignee=TaskAssignee.GAIA,
    origin=TaskOrigin.SYSTEM,
    external_ref_source=ExternalRefSource.INBOX_DESK,
    external_ref_id="inbox_desk",
    created_at=datetime(2026, 12, 1, tzinfo=UTC),
)


async def _record(
    args: dict[str, object], found: TaskDocument | None = DESK
) -> tuple[str, AsyncMock]:
    write = AsyncMock()
    with (
        patch.object(task_repository, "get", AsyncMock(return_value=found)) as get,
        patch.object(task_repository, "note_desk_progress", write),
    ):
        out = await record_inbox_desk_progress.ainvoke({"task_id": "desk-1"} | args, CONFIG)
    for call in get.await_args_list:
        assert (call.args, call.kwargs) == (("desk-1",), {"user_id": USER_ID})
    return out, write


@time_machine.travel(NOW, tick=False)
async def test_a_run_records_its_cursors_and_its_ask_on_the_callers_desk() -> None:
    out, write = await _record({"processed_at": {"acct_a": 1796182412}, "asked": "todos"})

    assert out == "Recorded the Inbox desk's progress on desk-1."
    write.assert_awaited_once_with(
        "desk-1",
        DeskProgress(
            processed_at={"acct_a": 1796182412}, asked={InboxDeskAsk.TODOS: date(2026, 12, 2)}
        ),
    )


async def test_an_account_id_that_is_not_one_is_refused_unwritten() -> None:
    out, write = await _record({"processed_at": {"a.b": 1, "$c": 1}})

    assert out == "Not recorded: a.b, $c is not a Gmail account id."
    write.assert_not_awaited()


@time_machine.travel(NOW, tick=False)
async def test_a_cursor_that_is_no_unix_second_time_yet_is_refused_unwritten() -> None:
    """A cursor only moves forward, so one past now would freeze the account for good."""
    cursors = {"acct_a": -1, "acct_b": NOW_SECONDS + 1, "acct_c": 1796182412000}
    out, write = await _record({"processed_at": cursors})

    assert out == (
        f"Not recorded: acct_a: -1, acct_b: {NOW_SECONDS + 1}, acct_c: 1796182412000 "
        "is not a past time in Unix seconds."
    )
    write.assert_not_awaited()


@time_machine.travel(NOW, tick=False)
async def test_a_cursor_at_the_epoch_or_at_now_is_recorded() -> None:
    cursors = {"acct_a": 0, "acct_b": NOW_SECONDS}
    _, write = await _record({"processed_at": cursors})

    assert write.await_args is not None
    assert last_await(write).args[1].processed_at == cursors


@time_machine.travel(datetime(2026, 12, 2, 3, 0, tzinfo=ZoneInfo("Asia/Kolkata")), tick=False)
async def test_an_ask_is_dated_by_the_utc_day_not_the_servers_own() -> None:
    _, write = await _record({"asked": "todos"})

    assert write.await_args is not None
    assert last_await(write).args[1].asked == {InboxDeskAsk.TODOS: date(2026, 12, 1)}


async def test_nothing_to_record_is_refused_unwritten() -> None:
    out, write = await _record({})

    assert out == "Not recorded: give processed_at, asked or both."
    write.assert_not_awaited()


async def test_a_task_that_is_not_the_callers_desk_is_said_so() -> None:
    another = DESK.model_copy(update={"external_ref_source": None, "external_ref_id": None})
    for found in (None, another):
        out, write = await _record({"asked": "todos"}, found)
        assert out == "Not recorded: desk-1 is not your Inbox desk."
        write.assert_not_awaited()
