"""What the model states about a memory, as it is kept."""

from datetime import UTC, date, datetime

import pytest

from app.constants.memory import MemoryKind
from app.memory.schemas import event_day


@pytest.mark.unit
def test_only_something_that_happened_has_a_day() -> None:
    when = datetime(2026, 12, 1, 9, tzinfo=UTC)

    assert event_day(MemoryKind.EXPERIENCE, when) == date(2026, 12, 1)
    assert event_day(MemoryKind.EXPERIENCE, None) is None
    assert event_day(MemoryKind.FACT, when) is None
