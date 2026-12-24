"""The outbox drain's backoff schedule, and when it stops trying."""

from collections import Counter
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.outbox import OUTBOX_MAX_ATTEMPTS, OUTBOX_RETRY_MAX, OutboxEffect, OutboxOutcome
from app.models.outbox_models import OutboxDocument
from app.services.outbox.drain import drain_outbox, retry_delay
from app.services.outbox.errors import EffectGivenUpError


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


def test_an_email_that_cannot_be_sent_is_dropped_within_a_few_hours() -> None:
    """A brief or a reminder that arrives a day late is worse than none."""
    waits = [retry_delay(attempt) for attempt in range(1, OUTBOX_MAX_ATTEMPTS)]

    assert timedelta(hours=4) < sum(waits, timedelta()) < timedelta(hours=5)


@pytest.mark.parametrize(
    ("error", "outcome", "retry_in"),
    [
        (RuntimeError("provider down"), OutboxOutcome.RETRIED, timedelta(seconds=30)),
        (EffectGivenUpError("it may have gone out"), OutboxOutcome.FAILED, None),
    ],
)
async def test_an_effect_that_gave_up_is_not_run_again(
    error: Exception, outcome: OutboxOutcome, retry_in: timedelta | None
) -> None:
    row = OutboxDocument(
        id="6ac74a19fa5dfaf1f5770471", effect=OutboxEffect.EMAIL, key="k", payload={}, attempts=1
    )
    effects = {OutboxEffect.EMAIL: AsyncMock(side_effect=error)}
    with (
        patch("app.services.outbox.drain.outbox_repository") as repository,
        patch("app.services.outbox.drain.EFFECTS", effects),
    ):
        repository.claim_due = AsyncMock(return_value=[row])
        repository.settle_failure = AsyncMock(return_value=True)
        assert await drain_outbox() == Counter({outcome: 1})

    reason = f"{type(error).__name__}: {error}"
    repository.settle_failure.assert_awaited_once_with(row.id, 1, reason, retry_in)
