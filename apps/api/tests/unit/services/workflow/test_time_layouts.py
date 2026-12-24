"""time_layouts: a recorded argument's layout, told apart by example."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.services.workflow.playbook.evaluator import PlaybookUser, RunContext, resolve_value
from app.services.workflow.playbook.placeholders import PLACEHOLDER_TOKEN
from app.services.workflow.playbook.time_layouts import (
    ISO_DATE_LAYOUT,
    ISO_DATETIME_LAYOUT,
    KNOWN_TIME_LAYOUTS,
    detect_layout,
    render_iso,
    renders_inside,
    slot_layout,
    time_slot_layout,
    with_layouts,
)


@pytest.mark.unit
class TestDetectLayout:
    @pytest.mark.parametrize(
        ("value", "layout"),
        [
            ("2026-09-06 09:00:00", "%Y-%m-%d %H:%M:%S"),
            ("2026-09-06T09:00:00+00:00", "%Y-%m-%dT%H:%M:%S%:z"),
            ("2026-09-06T09:00:00+0000", "%Y-%m-%dT%H:%M:%S%z"),
            ("2026-09-06T09:00:00Z", "%Y-%m-%dT%H:%M:%SZ"),
            ("2026-09-06T09:00:00", "%Y-%m-%dT%H:%M:%S"),
            ("2026-09-06 09:00", "%Y-%m-%d %H:%M"),
            ("2026-09-06", "%Y-%m-%d"),
            ("06/09/2026", "%d/%m/%Y"),
        ],
    )
    def test_each_known_layout_is_told_apart(self, value: str, layout: str) -> None:
        assert detect_layout(value) == layout
        assert layout.replace("%:z", "%z") in KNOWN_TIME_LAYOUTS

    @pytest.mark.parametrize(
        "value",
        ["2026-09-06T09:00:00+00:00", "2026-09-06T09:00:00+0530", "2026-09-06 09:00:00-07:00"],
    )
    def test_an_offset_renders_back_as_it_was_written(self, value: str) -> None:
        """Offsets read alike with or without a colon, but are written differently; a replay sends what the run sent."""
        layout = detect_layout(value)
        assert layout is not None
        moment = datetime.strptime(value, layout.replace("%:z", "%z"))
        assert moment.strftime(layout) == value

    def test_the_most_specific_layout_wins(self) -> None:
        """A value with seconds must not be read as the minutes-only layout, which is what a table in the wrong order would do."""
        assert detect_layout("2026-09-06 09:00:00") != "%Y-%m-%d %H:%M"
        assert detect_layout("2026-09-06T09:00:00+00:00") != "%Y-%m-%dT%H:%M:%S"

    def test_surrounding_whitespace_is_not_part_of_the_layout(self) -> None:
        assert detect_layout("  2026-09-06  ") == "%Y-%m-%d"

    @pytest.mark.parametrize(
        "value", ["", "   ", "tomorrow at nine", 20260906, None, ["2026-09-06"]]
    )
    def test_anything_that_is_not_a_dated_string_has_no_layout(self, value: object) -> None:
        assert detect_layout(value) is None


@pytest.mark.unit
class TestDetectLayoutInProse:
    """Seen live (D4): the run titled a todo "Plan for September 5, 2026"; a bare-date hint had the model drop the words."""

    @pytest.mark.parametrize(
        ("value", "layout"),
        [
            ("Plan for September 5, 2026", "Plan for %B %d, %Y"),
            ("Due 2026-09-06 09:00:00 sharp", "Due %Y-%m-%d %H:%M:%S sharp"),
            ("100% by 2026-09-06", "100%% by %Y-%m-%d"),
            ("2026-09-06 at 100%", "%Y-%m-%d at 100%%"),
            ("6 September 2026", "%d %B %Y"),
        ],
    )
    def test_the_text_around_a_date_is_kept_as_literal_layout(
        self, value: str, layout: str
    ) -> None:
        assert detect_layout(value) == layout
        # The layout renders: the words come back around a date of that shape.
        rendered = datetime(2026, 9, 6, 9, 0, 0, tzinfo=UTC).strftime(layout)
        assert rendered.startswith(value.split("2026")[0].split("September")[0].split("6 ")[0])

    def test_prose_without_a_date_has_no_layout(self) -> None:
        assert detect_layout("Plan for tomorrow morning") is None


class TestRenderIso:
    MOMENT = datetime(2026, 3, 14, 9, 30, 7, 624690, tzinfo=timezone(timedelta(hours=1)))

    def test_a_date_is_the_date_alone(self) -> None:
        assert render_iso(self.MOMENT, date_only=True) == "2026-03-14"
        assert self.MOMENT.strftime(ISO_DATE_LAYOUT) == "2026-03-14"

    def test_a_datetime_is_to_the_second_with_its_offset(self) -> None:
        assert render_iso(self.MOMENT, date_only=False) == "2026-03-14T09:30:07+01:00"
        # The layout a bare placeholder renders as, so a recorded value in it needs no slot.
        assert self.MOMENT.strftime(ISO_DATETIME_LAYOUT) == render_iso(self.MOMENT, date_only=False)


@pytest.mark.unit
class TestRendersInside:
    """A time placeholder inside text renders as ISO 8601 there."""

    @pytest.mark.parametrize(
        ("placeholder", "example", "renders"),
        [
            ("$today", "Run at 2026-01-01 for someone", True),
            ("$now", "Sent 2026-01-01T09:00:00+00:00 by Dana", True),
            ("$now", "Sent 2026-01-01T09:00:00Z by Dana", True),
            ("$today", "Plan for September 5, 2026", False),
            ("$today", "Due 2026-01-01 09:00:00", False),
            ("$today", "a title with no date", True),
            ("$today{%d.%m.%Y}", "Plan for September 5, 2026", True),
        ],
    )
    def test_it_holds_only_where_the_recorded_date_was_iso(
        self, placeholder: str, example: str, renders: bool
    ) -> None:
        match = PLACEHOLDER_TOKEN.fullmatch(placeholder)
        assert match is not None
        assert renders_inside(match, example) is renders


@pytest.mark.unit
class TestTimeSlotLayout:
    """When a whole time placeholder must carry a layout to render as the recorded value."""

    @pytest.mark.parametrize(
        ("placeholder", "example", "layout"),
        [
            ("$now", "2026-09-06T09:00:00+00:00", None),
            ("$today", "2026-09-06", None),
            ("$now", "2026-09-06T09:00:00+0000", "%Y-%m-%dT%H:%M:%S%z"),
            ("$today", "2026-09-06 09:00:00", "%Y-%m-%d %H:%M:%S"),
            ("$today + 1d 09:00", "2026-09-06", "%Y-%m-%d"),
            ("$now", "soon", None),
        ],
    )
    def test_a_slot_is_needed_only_where_iso_would_not_match(
        self, placeholder: str, example: str, layout: str | None
    ) -> None:
        match = PLACEHOLDER_TOKEN.fullmatch(placeholder)
        assert match is not None
        assert time_slot_layout(match, example) == layout


@pytest.mark.parametrize(
    ("value", "named", "layout"),
    [
        ("2026-10-08T14:50:20Z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ"),
        ("2026-09-10T14:50:00-04:00", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S%:z"),
        ("03/11/2026", "%m/%d/%Y", "%m/%d/%Y"),
        ("10/09/2026 14:50 -04:00", "%d/%m/%Y %H:%M %:z", "%d/%m/%Y %H:%M %:z"),
        ("2026-11-20", None, "%Y-%m-%d"),
        ("Plan for September 5, 2026", "Plan for %B %d, %Y", "Plan for %B %d, %Y"),
        ("soon", "%Y", None),
        ("soon", None, None),
    ],
)
def test_a_slot_renders_in_the_named_layout_only_when_it_writes_the_value_back(
    value: str, named: str | None, layout: str | None
) -> None:
    assert slot_layout(value, named) == layout


@pytest.mark.parametrize(
    ("text", "example", "told"),
    [
        ("after:$today - 1d", "after:2026/12/21", "after:$today - 1d{%Y/%m/%d}"),
        (
            "from:a after:$today - 7d before:$today",
            "from:a after:2026/12/14 before:2026/12/21",
            "from:a after:$today - 7d{%Y/%m/%d} before:$today{%Y/%m/%d}",
        ),
        ("Report for $today", "Report for December 21, 2026", "Report for $today{%B %d, %Y}"),
        # ISO is how a time is written anyway, and these words are not the call's.
        ("Run at $today", "Run at 2026-12-21", "Run at $today"),
        ("since:$today", "after:2026/12/21", "since:$today"),
        ("$item.name on $today", "Dana on 21/12/2026", "$item.name on $today{%d/%m/%Y}"),
        ("after:$today{%d.%m.%Y}", "after:2026/12/21", "after:$today{%d.%m.%Y}"),
        ("at $now sharp", "at 2026-12-21 09:00 sharp", "at $now{%Y-%m-%d %H:%M} sharp"),
        ("$item.text due $today", "Two\nlines due 2026/12/21", "$item.text due $today{%Y/%m/%d}"),
        ("after:$today", None, "after:$today"),
    ],
)
def test_a_time_inside_text_is_written_as_the_recorded_call_wrote_it(
    text: str, example: str | None, told: str
) -> None:
    assert with_layouts(text, example) == told


def test_a_layout_beside_a_placeholder_is_what_the_replay_writes() -> None:
    """Regression: Gmail was sent after:2026-12-21 where the runs had sent after:2026/12/21."""
    now = datetime(2026, 12, 22, 9, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    context = RunContext(user=PlaybookUser("", "", "Asia/Kolkata"), now=now, trigger={})
    assert resolve_value("after:$today - 1d{%Y/%m/%d} is:unread", context) == (
        "after:2026/12/21 is:unread"
    )
    assert resolve_value("$today 09:00{%H:%M:%SZ} sharp", context) == "03:30:00Z sharp"


@pytest.mark.parametrize(
    ("placeholder", "written"),
    [
        ("$today", "2026-12-22T00:00:00+05:30"),
        ("$today + 1d", "2026-12-23T00:00:00+05:30"),
        ("$today + 2h", "2026-12-22T02:00:00+05:30"),
        ("$today 23:59:59", "2026-12-22T23:59:59+05:30"),
        ("$now", "2026-12-22T09:14:00+05:30"),
        ("$now - 1d", "2026-12-21T09:14:00+05:30"),
    ],
)
def test_today_is_the_start_of_the_day_and_now_is_the_moment(
    placeholder: str, written: str
) -> None:
    """Regression: a day's window written from $today began at the minute the run did."""
    now = datetime(2026, 12, 22, 9, 14, tzinfo=ZoneInfo("Asia/Kolkata"))
    context = RunContext(user=PlaybookUser("", "", "Asia/Kolkata"), now=now, trigger={})
    slot = {"$time": placeholder, "format": ISO_DATETIME_LAYOUT}
    assert resolve_value(slot, context) == written


def test_the_day_starts_on_the_dot() -> None:
    now = datetime(2026, 12, 22, 9, 14, 31, 250, tzinfo=ZoneInfo("Asia/Kolkata"))
    context = RunContext(user=PlaybookUser("", "", "Asia/Kolkata"), now=now, trigger={})

    assert resolve_value("$today{%H:%M:%S.%f}", context) == "00:00:00.000000"
