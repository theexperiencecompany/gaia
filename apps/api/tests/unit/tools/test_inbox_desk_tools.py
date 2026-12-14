"""record_inbox_desk_progress: what it refuses before any write, and whose desk it writes."""

from datetime import datetime
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from langchain_core.runnables import RunnableConfig
import time_machine

from app.agents.tools.inbox_desk_tools import record_inbox_desk_progress
from app.constants.todos import InboxDeskAsk
from app.db.repositories.todos import todo_repository
from tests.factories import make_todo

USER_ID = "507f1f77bcf86cd799439011"
CONFIG = RunnableConfig(configurable={"user_id": USER_ID})
NOW = "2026-12-02T03:36:00Z"
NOW_SECONDS = 1796182560


async def _record(args: dict[str, object], written: object) -> tuple[str, AsyncMock]:
    write = AsyncMock(return_value=written)
    with patch.object(todo_repository, "record_inbox_desk_progress", write):
        out = await record_inbox_desk_progress.ainvoke({"todo_id": "desk-1"} | args, CONFIG)
    return out, write


@time_machine.travel("2026-12-02T03:36:00Z", tick=False)
async def test_a_run_records_its_cursors_and_its_ask_on_the_callers_desk() -> None:
    out, write = await _record(
        {"processed_at": {"acct_a": 1796182412}, "asked": "todos"},
        make_todo("97e2706ccd631e2e4d237681"),
    )

    assert out == "Recorded the Inbox desk's progress on desk-1."
    write.assert_awaited_once_with(
        "desk-1",
        user_id=USER_ID,
        processed_at={"acct_a": 1796182412},
        asked={InboxDeskAsk.TODOS: "2026-12-02"},
    )


async def test_an_account_id_that_is_not_one_is_refused_unwritten() -> None:
    out, write = await _record(
        {"processed_at": {"a.b": 1, "$c": 1}}, make_todo("97e2706ccd631e2e4d237681")
    )

    assert out == "Not recorded: a.b, $c is not a Gmail account id."
    write.assert_not_awaited()


@time_machine.travel(NOW, tick=False)
async def test_a_cursor_that_is_no_unix_second_time_yet_is_refused_unwritten() -> None:
    """A cursor only moves forward, so one past now would freeze the account for good."""
    cursors = {"acct_a": -1, "acct_b": NOW_SECONDS + 1, "acct_c": 1796182412000}
    out, write = await _record({"processed_at": cursors}, make_todo("97e2706ccd631e2e4d237681"))

    assert out == (
        f"Not recorded: acct_a: -1, acct_b: {NOW_SECONDS + 1}, acct_c: 1796182412000 "
        "is not a past time in Unix seconds."
    )
    write.assert_not_awaited()


@time_machine.travel(NOW, tick=False)
async def test_a_cursor_at_the_epoch_or_at_now_is_recorded() -> None:
    cursors = {"acct_a": 0, "acct_b": NOW_SECONDS}
    _, write = await _record({"processed_at": cursors}, make_todo("97e2706ccd631e2e4d237681"))

    assert write.await_args is not None
    assert write.await_args.kwargs["processed_at"] == cursors


@time_machine.travel(datetime(2026, 12, 2, 3, 0, tzinfo=ZoneInfo("Asia/Kolkata")), tick=False)
async def test_an_ask_is_dated_by_the_utc_day_not_the_servers_own() -> None:
    _, write = await _record({"asked": "todos"}, make_todo("97e2706ccd631e2e4d237681"))

    assert write.await_args is not None
    assert write.await_args.kwargs["asked"] == {InboxDeskAsk.TODOS: "2026-12-01"}


async def test_nothing_to_record_is_refused_unwritten() -> None:
    out, write = await _record({}, make_todo("97e2706ccd631e2e4d237681"))

    assert out == "Not recorded: give processed_at, asked or both."
    write.assert_not_awaited()


async def test_a_todo_that_is_not_the_callers_desk_is_said_so() -> None:
    out, _ = await _record({"asked": "todos"}, None)

    assert out == "Not recorded: desk-1 is not your Inbox desk."
