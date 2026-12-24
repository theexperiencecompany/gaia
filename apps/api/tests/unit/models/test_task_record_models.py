"""How a moment said in a record or in chat is read."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from app.models.task_record_models import from_now, moment_of

pytestmark = pytest.mark.unit

NOW = datetime(2026, 3, 9, 18, tzinfo=UTC)
KOLKATA = ZoneInfo("Asia/Kolkata")


@pytest.mark.parametrize(
    ("said", "moment"),
    [
        (" 2h ", datetime(2026, 3, 9, 20, tzinfo=UTC)),
        ("2026-03-10T09:00", datetime(2026, 3, 10, 3, 30, tzinfo=UTC)),
        (" 2026-03-10T09:00+01:00", datetime(2026, 3, 10, 8, tzinfo=UTC)),
    ],
    ids=["from now", "on their clock", "on another clock"],
)
def test_a_moment_is_read_on_the_users_clock(said: str, moment: datetime) -> None:
    assert moment_of(said, NOW, KOLKATA) == moment


def test_only_a_length_of_time_is_from_now() -> None:
    assert [from_now(said, NOW) for said in ("soon", "2026-03-10", "")] == [None] * 3


@pytest.mark.parametrize("read", [from_now, lambda said, now: moment_of(said, now, KOLKATA)])
def test_one_further_off_than_any_date_is_refused_in_its_own_words(read: object) -> None:
    assert callable(read)
    with pytest.raises(ValueError, match=r"^'9999999999w' is further off than any date$"):
        read("9999999999w", NOW)
