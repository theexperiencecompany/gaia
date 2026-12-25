"""When a watch looks again, and how long it may go without proof before its user hears of it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.models.task_models import TaskWatch
from app.models.watch_models import WatchMemory
from app.services.tasks.watching.timing import first_note, next_look, next_try, prove_by

NOW = datetime(2027, 1, 4, 12, tzinfo=UTC)
MINUTE, HOUR, DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)


def _watch(template: str = "threshold", every: int = 60, **more: object) -> TaskWatch:
    by = more.pop("reply_by", None)
    return TaskWatch.model_validate(
        {
            "sentence": "x",
            "template": template,
            "source": {"rung": "page", "label": "x", "url": "https://x.example/"},
            "condition": {"reply_by": by},
            "every_minutes": every,
            **more,
        }
    )


@pytest.mark.parametrize(
    ("by", "looks_in"),
    [
        (None, HOUR),
        (NOW + 10 * MINUTE, 10 * MINUTE),
        (NOW + DAY, HOUR),
        (NOW, HOUR),
        (NOW - DAY, HOUR),
    ],
)
def test_a_deadline_is_never_slept_through(by: datetime | None, looks_in: timedelta) -> None:
    assert next_look(_watch(reply_by=by), NOW) == NOW + looks_in


@pytest.mark.parametrize(
    ("dark_for", "tries_in"),
    [
        (None, 5 * MINUTE),
        (MINUTE, 5 * MINUTE),
        (20 * MINUTE, 20 * MINUTE),
        (HOUR, HOUR),
        (30 * DAY, 3 * HOUR),
    ],
)
def test_a_lost_source_is_tried_soon_and_then_less_often_but_never_given_up(
    dark_for: timedelta | None, tries_in: timedelta
) -> None:
    since = None if dark_for is None else NOW - dark_for
    assert next_try(_watch(every=1440, blind_since=since), NOW) == NOW + tries_in


@pytest.mark.parametrize(
    ("losses", "lost_ago", "waits"),
    [
        (0, None, 3 * HOUR),
        (1, DAY, 6 * HOUR),
        (2, DAY, 12 * HOUR),
        (3, DAY, DAY),
        (9, DAY, DAY),
        (9, 7 * DAY, DAY),
        (9, 8 * DAY, 3 * HOUR),
    ],
)
def test_the_user_hears_three_hours_past_the_next_look_and_later_of_a_site_that_flickers(
    losses: int, lost_ago: timedelta | None, waits: timedelta
) -> None:
    lost_at = None if lost_ago is None else NOW - lost_ago
    memory = WatchMemory(lost_sight=losses, lost_sight_at=lost_at)
    assert prove_by(_watch(), memory, NOW) == NOW + HOUR + waits


def test_a_site_that_is_down_is_told_within_minutes() -> None:
    down = _watch("uptime", every=1, blind_since=NOW - DAY)
    assert next_try(down, NOW) == NOW + MINUTE
    assert prove_by(down, WatchMemory(lost_sight=5, lost_sight_at=NOW), NOW) == NOW + 3 * MINUTE


def test_a_new_watch_owes_proof_from_its_first_look_on() -> None:
    noted = first_note(_watch(), "$120", NOW)
    assert (noted.last_value, noted.last_checked_at) == ("$120", NOW)
    assert noted.prove_by == NOW + 4 * HOUR
