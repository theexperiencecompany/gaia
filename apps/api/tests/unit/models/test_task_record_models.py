"""How a moment said in a record or in chat is read."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from pydantic import ValidationError
import pytest

from app.models.task_record_models import RunRecord, from_now, moment_of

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


def test_one_further_off_than_any_date_is_refused_in_its_own_words() -> None:
    with pytest.raises(ValueError, match=r"^'9999999999w' is further off than any date$"):
        moment_of("9999999999w", NOW, KOLKATA)


@pytest.mark.parametrize("part", ["done", "ready", "learned", "check_again", "waiting_for"])
@pytest.mark.parametrize("blank", ["", "  "])
def test_a_part_the_model_leaves_blank_is_left_out(part: str, blank: str) -> None:
    """It fills in every part it is offered, and a blank must neither refuse the record nor finish the task."""
    record = RunRecord.model_validate({"log": "Looked", "now_true": "Open.", part: blank})
    assert getattr(record, part) is None


@pytest.mark.parametrize("part", ["log", "now_true"])
def test_what_a_run_must_say_is_never_blank(part: str) -> None:
    with pytest.raises(ValidationError):
        RunRecord.model_validate({"log": "Looked", "now_true": "Open.", part: ""})
