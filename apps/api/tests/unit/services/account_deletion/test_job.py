"""One hourly run: how many accounts it takes, and what it keeps of one it could not erase."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

import pytest

from app.constants.account_deletion import (
    ERASE_BATCH_SIZE,
    ERASE_ERROR_MAX_CHARS,
    ERASE_LEASE,
    ERASE_MINUTE,
    ERASE_RETRY_DELAY,
    ERASE_RUN_BUDGET,
    ERASE_TIMEOUT,
    DeletionSurface,
)
from app.models.account_deletion_models import AccountDeletionDocument
from app.models.payment_models import PlanType
from app.services.account_deletion import job
from app.services.account_deletion.metrics import (
    ACCOUNT_ERASURE_TOTAL,
    ErasureOutcome,
    create_erasure_series,
)
from app.workers.tasks.account_deletion_tasks import account_erasure_cron, erase_deleted_accounts
from tests.helpers import captured_wide_event

ASKED = datetime(2026, 12, 1, 9, tzinfo=UTC)
USERS = [f"507f1f77bcf86cd7994390{n:02d}" for n in range(ERASE_BATCH_SIZE + 5)]

pytestmark = pytest.mark.unit


def _claimed(user_id: str, attempts: int = 1) -> AccountDeletionDocument:
    return AccountDeletionDocument(
        user_id=user_id,
        requested_at=ASKED,
        erase_after=ASKED,
        surface=DeletionSurface.WEB,
        plan=PlanType.FREE,
        had_subscription=False,
        attempts=attempts,
    )


@pytest.fixture
def run() -> Iterator[SimpleNamespace]:
    seams = SimpleNamespace(
        claim=AsyncMock(return_value=None),
        fail=AsyncMock(return_value=True),
        user=AsyncMock(side_effect=lambda user_id: SimpleNamespace(id=user_id)),
        erase=AsyncMock(),
        clock=[0.0],
    )
    with (
        patch.object(job.account_deletion_repository, "claim_due", seams.claim),
        patch.object(job.account_deletion_repository, "record_failure", seams.fail),
        patch.object(job.user_repository, "get", seams.user),
        patch.object(job, "erase_account", seams.erase),
        patch.object(job, "monotonic", lambda: seams.clock[0]),
        patch.object(job, "log") as seams.log,
    ):
        yield seams


def _counted(outcome: ErasureOutcome) -> float:
    return ACCOUNT_ERASURE_TOTAL.labels(outcome.value)._value.get()


def test_every_outcome_reads_zero_from_the_start() -> None:
    """The alert reads an increase, which a series born at one never shows."""
    ACCOUNT_ERASURE_TOTAL.clear()

    create_erasure_series()

    [metric] = ACCOUNT_ERASURE_TOTAL.collect()
    counted = {
        sample.labels["outcome"]: sample.value
        for sample in metric.samples
        if sample.name.endswith("_total")
    }
    assert counted == {"erased": 0, "retrying": 0, "stuck": 0}


async def test_every_due_account_is_erased_and_counted(run: SimpleNamespace) -> None:
    run.claim.side_effect = [_claimed(USERS[0]), _claimed(USERS[1], attempts=2), None]
    before = _counted(ErasureOutcome.ERASED)

    assert await job.erase_due_accounts() == {ErasureOutcome.ERASED: 2}

    assert run.claim.await_args_list == [call(ERASE_LEASE)] * 3
    assert run.user.await_args_list == [call(USERS[0]), call(USERS[1])]
    assert [done.args[0].id for done in run.erase.await_args_list] == USERS[:2]
    assert _counted(ErasureOutcome.ERASED) == before + 2
    run.fail.assert_not_awaited()
    assert run.log.audit.call_args_list == [
        call("account erased", actor=USERS[0], attempt=1),
        call("account erased", actor=USERS[1], attempt=2),
    ]


async def test_an_account_already_gone_is_done_without_erasing(run: SimpleNamespace) -> None:
    run.claim.side_effect = [_claimed(USERS[0]), None]
    run.user.side_effect = None
    run.user.return_value = None
    assert await job.erase_due_accounts() == {ErasureOutcome.ERASED: 1}
    run.erase.assert_not_awaited()


async def test_one_run_takes_at_most_a_batch(run: SimpleNamespace) -> None:
    run.claim.side_effect = [_claimed(user_id) for user_id in USERS]
    assert await job.erase_due_accounts() == {ErasureOutcome.ERASED: ERASE_BATCH_SIZE}


@pytest.mark.parametrize(("over", "erased"), [(-0.5, 2), (0, 1)])
async def test_no_account_is_claimed_once_the_run_has_used_its_time(
    over: float, erased: int, run: SimpleNamespace
) -> None:
    run.clock[0] = 100.0
    run.claim.side_effect = [_claimed(USERS[0]), _claimed(USERS[1]), None]

    async def slow(_user: object) -> None:
        run.clock[0] = 100.0 + ERASE_RUN_BUDGET.total_seconds() + over

    run.erase.side_effect = slow
    assert await job.erase_due_accounts() == {ErasureOutcome.ERASED: erased}


@pytest.mark.parametrize(
    ("attempts", "outcome", "level", "said"),
    [
        (2, ErasureOutcome.RETRYING, "warning", "retrying next run"),
        (3, ErasureOutcome.STUCK, "error", "keeps failing"),
        (4, ErasureOutcome.STUCK, "error", "keeps failing"),
    ],
)
async def test_a_failure_is_kept_on_the_account_and_the_next_one_still_goes(
    attempts: int, outcome: ErasureOutcome, level: str, said: str, run: SimpleNamespace
) -> None:
    run.claim.side_effect = [_claimed(USERS[0], attempts), _claimed(USERS[1]), None]
    run.erase.side_effect = [RuntimeError("away"), None]

    assert await job.erase_due_accounts() == {outcome: 1, ErasureOutcome.ERASED: 1}

    run.fail.assert_awaited_once_with(USERS[0], attempts, "RuntimeError: away", ERASE_RETRY_DELAY)
    [line] = getattr(run.log, level).call_args_list
    assert said in line.args[0]
    assert line.kwargs == {
        "user": {"id": USERS[0]},
        "attempt": attempts,
        "error": "RuntimeError: away",
    }


async def test_the_hourly_cron_reports_how_each_run_ended(run: SimpleNamespace) -> None:
    run.claim.side_effect = [_claimed(USERS[0]), _claimed(USERS[1]), None]
    run.erase.side_effect = [RuntimeError("away"), None]
    async with captured_wide_event() as event:
        said = await erase_deleted_accounts({})
        assert event["account_erasure"] == {"erased": 1, "retrying": 1, "stuck": 0}
    assert said == "erased=1 retrying=1 stuck=0"
    hourly = account_erasure_cron()
    assert (hourly.minute, hourly.second, hourly.hour) == (ERASE_MINUTE, 0, None)


async def test_a_long_error_is_cut_to_what_the_row_keeps(run: SimpleNamespace) -> None:
    run.claim.side_effect = [_claimed(USERS[0]), None]
    run.erase.side_effect = RuntimeError("x" * ERASE_ERROR_MAX_CHARS * 2)
    await job.erase_due_accounts()
    [failed] = run.fail.await_args_list
    assert len(failed.args[2]) == ERASE_ERROR_MAX_CHARS


async def test_an_erasure_that_hangs_is_given_up_after_its_limit(run: SimpleNamespace) -> None:
    run.claim.side_effect = [_claimed(USERS[0]), None]
    with patch.object(job.asyncio, "timeout", side_effect=TimeoutError("hung")) as limit:
        assert await job.erase_due_accounts() == {ErasureOutcome.RETRYING: 1}
    limit.assert_called_once_with(ERASE_TIMEOUT.total_seconds())
