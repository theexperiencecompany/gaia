"""How a due time said in chat is read: a day, a clock time, or how long from now."""

from datetime import date, datetime, time
from typing import Annotated

from pydantic import TypeAdapter
import pytest
import time_machine

from app.agents.tools.task_inputs import read_due, read_time, words_of
from app.constants.task_work import FUTURE_TIME_FORMAT_HINT
from app.constants.tasks import TaskFlag
from app.schemas.tasks import DueInput
from app.utils.errors import AppError

ZONE = "Asia/Kolkata"

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("said", "due"),
    [
        ("2026-10-02", DueInput(on=date(2026, 10, 2))),
        ("2026-10-02T17:00:41", DueInput(on=date(2026, 10, 2), time=time(17))),
        ("20m", DueInput(on=date(2026, 3, 9), time=time(23, 51))),
        (" 40m ", DueInput(on=date(2026, 3, 10), time=time(0, 11))),
        ("2h", DueInput(on=date(2026, 3, 10), time=time(1, 31))),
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


@pytest.mark.parametrize("said", ["tomorrow", "20 minutes", "m", "2026-13-40", ""])
def test_anything_else_is_refused_with_how_to_say_it(said: str) -> None:
    with pytest.raises(AppError, match="30m"):
        read_due(said, ZONE)


@pytest.mark.parametrize(
    ("said", "moment"),
    [
        # Six in the evening where they are.
        ("2026-03-09T18:00", "2026-03-09T12:30:00+00:00"),
        ("2026-03-09T18:00+02:00", "2026-03-09T16:00:00+00:00"),
        ("3d", "2026-03-12T09:00:00+00:00"),
    ],
)
def test_a_moment_without_an_offset_is_on_the_users_clock(said: str, moment: str) -> None:
    with time_machine.travel("2026-03-09T09:00:00Z", tick=False):
        assert read_time(said, "until", ZONE) == datetime.fromisoformat(moment)


def test_a_moment_that_cannot_be_used_says_which_field_and_why() -> None:
    with time_machine.travel("2026-03-09T09:00:00Z", tick=False):
        with pytest.raises(AppError) as unreadable:
            read_time("someday", "until", ZONE)
        with pytest.raises(AppError) as past:
            read_time("2026-03-09T14:30", "until", ZONE)
    assert unreadable.value.message == f"until 'someday' is not a time. {FUTURE_TIME_FORMAT_HINT}"
    assert past.value.message == "until has already passed; give a time in the future"


def test_the_model_sees_the_words_of_an_enum_and_nothing_else() -> None:
    shown = TypeAdapter(Annotated[TaskFlag, words_of(TaskFlag)]).json_schema()
    assert shown == {"type": "string", "enum": [flag.value for flag in TaskFlag]}
