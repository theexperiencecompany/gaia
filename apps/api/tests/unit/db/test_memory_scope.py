"""The span of days a memory search is held to."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy.dialects import postgresql

from app.db.memory_scope import TimeWindow


@pytest.mark.unit
def test_a_window_covers_whole_utc_days_from_the_first_to_the_last() -> None:
    window = TimeWindow(date(2026, 3, 1), date(2026, 3, 31))

    bound = window.covers_memory().compile(dialect=postgresql.dialect()).params

    assert set(bound.values()) == {
        datetime(2026, 3, 1, tzinfo=UTC),
        datetime(2026, 4, 1, tzinfo=UTC),
    }
