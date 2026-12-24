"""How a due time said in chat is read: a day, a clock time, or how long from now."""

from datetime import UTC, date, datetime, time
from typing import Annotated

from pydantic import TypeAdapter
import pytest
import time_machine

from app.agents.tools.task_inputs import read_due, read_time, words_of
from app.constants.tasks import TaskFlag
from app.schemas.tasks import DueInput
from app.utils.errors import AppError

ZONE = "Asia/Kolkata"

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("said", "due"),
    [
        ("2026-10-02", DueInput(on=date(2026, 10, 2))),
        ("2026-10-02T17:00:41.5", DueInput(on=date(2026, 10, 2), time=time(17))),
        ("20m", DueInput(on=date(2026, 3, 9), time=time(23, 51))),
        (" 40m ", DueInput(on=date(2026, 3, 10), time=time(0, 11))),
        ("2h", DueInput(on=date(2026, 3, 10), time=time(1, 31))),
        ("0m", DueInput(on=date(2026, 3, 9), time=time(23, 31))),
        ("3d", DueInput(on=date(2026, 3, 12), time=time(23, 31))),
    ],
)
def test_a_due_time_is_on_the_users_clock_and_never_sooner_than_they_said(
    said: str, due: DueInput
) -> None:
    # 23:30:05 in Kolkata: twenty minutes on is 23:50:05, so 23:50 would be early.
    with time_machine.travel("2026-03-09T18:00:05Z", tick=False):
        assert read_due(said, ZONE) == due


def test_twenty_minutes_on_the_minute_is_twenty_minutes() -> None:
    with time_machine.travel("2026-03-09T18:00:00Z", tick=False):
        assert read_due("20m", ZONE).time == time(23, 50)


@pytest.mark.parametrize("said", ["tomorrow", "20 minutes", "m", "2026-13-40", "", "9999999999w"])
def test_anything_else_is_refused_with_how_to_say_it(said: str) -> None:
    with pytest.raises(AppError, match="30m"):
        read_due(said, ZONE)


NOW = datetime(2026, 3, 9, 18, 0, 5, tzinfo=UTC)


@pytest.mark.parametrize(
    ("said", "moment"),
    [
        ("2026-03-10T09:00", datetime(2026, 3, 10, 3, 30, tzinfo=UTC)),
        (" 2026-03-10T09:00+01:00 ", datetime(2026, 3, 10, 8, 0, tzinfo=UTC)),
        ("2h", datetime(2026, 3, 9, 20, 0, 5, tzinfo=UTC)),
        ("2026-03-09T18:00:06Z", datetime(2026, 3, 9, 18, 0, 6, tzinfo=UTC)),
    ],
    ids=["their clock", "another clock", "from now", "a second from now"],
)
def test_a_time_to_come_is_read_on_their_clock(said: str, moment: datetime) -> None:
    with time_machine.travel(NOW, tick=False):
        assert read_time(said, "worth_until", ZONE) == moment


@pytest.mark.parametrize("said", ["2026-03-09T18:00:05Z", "2026-03-09T23:30", "0m"])
def test_a_time_that_has_come_is_refused_by_the_name_of_its_field(said: str) -> None:
    with time_machine.travel(NOW, tick=False), pytest.raises(AppError) as refused:
        read_time(said, "worth_until", ZONE)
    assert refused.value.message == "worth_until has already passed; give a time in the future"


def test_what_is_no_time_says_which_field_and_how_to_write_one() -> None:
    with pytest.raises(AppError, match="^worth_until 'soon' is not a time. .*'4h'"):
        read_time("soon", "worth_until", ZONE)


def test_the_model_sees_the_words_of_an_enum_and_nothing_else() -> None:
    shown = TypeAdapter(Annotated[TaskFlag, words_of(TaskFlag)]).json_schema()
    assert shown == {"type": "string", "enum": [flag.value for flag in TaskFlag]}
