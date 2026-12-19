"""Unit tests for the one-second occurrence identity shared by the schedulers."""

from datetime import UTC, datetime, timedelta

import pytest

from app.utils.occurrence import (
    OCCURRENCE_RESOLUTION,
    occurrence_bounds,
    occurrence_stamp,
    parse_occurrence_stamp,
)

_ARMED = datetime(2026, 8, 30, 10, 53, 56, 465296, tzinfo=UTC)


class TestOccurrenceRoundTrip:
    def test_bounds_contain_the_instant_the_stamp_was_built_from(self):
        """The encode floors to the second; the bounds are that floor's inverse."""
        parsed = parse_occurrence_stamp(occurrence_stamp(_ARMED), "task_1")
        assert parsed is not None

        start, end = occurrence_bounds(parsed)

        assert start <= _ARMED < end

    def test_bounds_floor_a_sub_second_moment(self):
        """An unfloored instant must not produce bounds starting above the stored instant."""
        start, end = occurrence_bounds(_ARMED)

        assert start <= _ARMED < end

    def test_bounds_exclude_the_neighbouring_seconds(self):
        start, end = occurrence_bounds(_ARMED)

        assert not start <= _ARMED - OCCURRENCE_RESOLUTION < end
        assert not start <= _ARMED + OCCURRENCE_RESOLUTION < end

    def test_bounds_are_exactly_one_second_wide(self):
        start, end = occurrence_bounds(_ARMED)

        assert end - start == timedelta(seconds=1)

    def test_bounds_are_half_open_at_the_upper_bound(self):
        """A fire on the next whole second belongs to the next occurrence."""
        _, end = occurrence_bounds(_ARMED)

        assert occurrence_bounds(end)[0] == end


class TestOccurrenceStampParsing:
    def test_unstamped_job_is_ungated(self):
        assert parse_occurrence_stamp(None, "task_1") is None

    @pytest.mark.parametrize("raw", ["not-a-number", True, [], {}])
    def test_non_numeric_stamp_degrades_to_ungated(self, raw):
        """A hand-built "run now" context must not crash the fire."""
        assert parse_occurrence_stamp(raw, "task_1") is None

    def test_out_of_range_stamp_degrades_to_ungated(self):
        assert parse_occurrence_stamp(10**20, "task_1") is None

    def test_parsed_stamp_is_utc_aware(self):
        parsed = parse_occurrence_stamp(occurrence_stamp(_ARMED), "task_1")

        assert parsed is not None and parsed.tzinfo is not None
        assert parsed == _ARMED.replace(microsecond=0)
