"""The outbox drain's backoff schedule."""

from datetime import timedelta

import pytest

from app.constants.outbox import OUTBOX_RETRY_MAX
from app.services.outbox.drain import retry_delay


@pytest.mark.parametrize(
    ("attempt", "expected"),
    [
        (1, timedelta(seconds=30)),
        (2, timedelta(minutes=1)),
        (3, timedelta(minutes=2)),
        (4, timedelta(minutes=4)),
        (30, OUTBOX_RETRY_MAX),
    ],
)
def test_the_retry_wait_doubles_per_attempt_up_to_the_cap(
    attempt: int, expected: timedelta
) -> None:
    assert retry_delay(attempt) == expected
