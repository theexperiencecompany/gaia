"""The outbox drain's backoff schedule, and when it stops trying."""

from collections import Counter
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.outbox import OUTBOX_MAX_ATTEMPTS, OUTBOX_RETRY_MAX, OutboxEffect, OutboxOutcome
from app.constants.timeline import Kind, Who, Why
from app.db.timeline_context import current_cause
from app.db.timeline_rules import NotRecorded
from app.models.outbox_models import OutboxDocument, SubscriptionWelcomeEmail
from app.models.timeline_models import Outcome, done, failed
from app.services.outbox.drain import _NEVER_REPORTED, drain_outbox, retry_delay
from app.services.outbox.effects import EFFECTS, Effect, _effect
from app.services.outbox.errors import EffectGivenUpError
from app.services.timeline.job import NoProof, Work
from tests._harness.timeline import RecordedTimeline, Told

_SILENT = NotRecorded("a test effect")


def test_an_effect_keeps_what_it_declared() -> None:
    kind, run = _effect(SubscriptionWelcomeEmail, AsyncMock(), _SILENT)
    assert (kind, run.timeline) == (OutboxEffect.SUBSCRIPTION_WELCOME_EMAIL, _SILENT)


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
    effects = {OutboxEffect.EMAIL: Effect(AsyncMock(side_effect=error), _SILENT)}
    with (
        patch("app.services.outbox.drain.outbox_repository") as repository,
        patch("app.services.outbox.drain.EFFECTS", effects),
    ):
        repository.claim_due = AsyncMock(return_value=[row])
        repository.settle_failure = AsyncMock(return_value=True)
        assert await drain_outbox() == Counter({outcome: 1})

    reason = f"{type(error).__name__}: {error}"
    repository.settle_failure.assert_awaited_once_with(row.id, 1, reason, retry_in)


@pytest.mark.parametrize(
    ("effect", "owner", "waiting", "runs"),
    [
        (OutboxEffect.EMAIL, "locked", True, 0),
        (OutboxEffect.EMAIL, "staying", False, 1),
        # To the support team, or to a visitor: no account's.
        (OutboxEffect.EMAIL, None, True, 1),
        (OutboxEffect.ACCOUNT_DELETION_EMAIL, "locked", True, 1),
        (OutboxEffect.PAID_PERSON_SYNC, "locked", True, 1),
    ],
)
async def test_only_a_deletions_own_email_reaches_an_account_waiting_to_be_erased(
    effect: OutboxEffect, owner: str | None, waiting: bool, runs: int
) -> None:
    row = OutboxDocument(
        id="6ac74a19fa5dfaf1f5770471", effect=effect, key="k", payload={}, attempts=1, user_id=owner
    )
    run = AsyncMock(return_value=None)
    with (
        patch("app.services.outbox.drain.outbox_repository") as repository,
        patch("app.services.outbox.drain.account_deletion_repository") as deletions,
        patch("app.services.outbox.drain.EFFECTS", {effect: Effect(run, _SILENT)}),
        patch("app.services.outbox.drain.log") as log,
    ):
        repository.claim_due = AsyncMock(return_value=[row])
        repository.complete = AsyncMock(return_value=True)
        deletions.get = AsyncMock(return_value=object() if waiting else None)
        # Settled either way, so a restore does not send it days late.
        assert await drain_outbox() == Counter({OutboxOutcome.DONE: 1})

    assert run.await_count == runs
    repository.complete.assert_awaited_once_with(row.id, 1)
    assert {call.args for call in deletions.get.await_args_list} <= {(owner,)}
    assert [call.kwargs for call in log.info.call_args_list] == [{"outbox_id": row.id}] * (1 - runs)


_TOLD = Work(Kind.EMAIL_SENT, proof=NoProof("a test"))


async def _attempted(
    row: OutboxDocument, run: AsyncMock, timeline: RecordedTimeline
) -> tuple[Told, AsyncMock]:
    with (
        patch("app.services.outbox.drain.outbox_repository") as repository,
        patch("app.services.outbox.drain.EFFECTS", {row.effect: Effect(run, _TOLD)}),
    ):
        repository.claim_due = AsyncMock(return_value=[row])
        repository.settle_failure = AsyncMock(return_value=True)
        repository.complete = AsyncMock(return_value=True)
        await drain_outbox()
    [told] = timeline.told
    return told, repository.settle_failure


def _owed(**changes: object) -> OutboxDocument:
    return OutboxDocument.model_validate(
        {
            "id": "6ac74a19fa5dfaf1f5770471",
            "effect": OutboxEffect.PROVIDER_ACCOUNT_REVOKE,
            "key": "k",
            "payload": {"user_id": "someone-else"},
            "attempts": 1,
            "user_id": "507f1f77bcf86cd799439011",
            "cause": "log:m1",
            "started_by": Who.USER,
            **changes,
        }
    )


@pytest.mark.parametrize("started_by", [Who.USER, None])
async def test_an_effect_worth_telling_opens_with_its_row_and_runs_as_its_cause(
    timeline: RecordedTimeline, started_by: Who | None
) -> None:
    causes: list[str | None] = []

    async def run(_payload: object) -> Outcome:
        causes.append(current_cause())
        return done(sent=1)

    told, _ = await _attempted(_owed(started_by=started_by), AsyncMock(side_effect=run), timeline)
    assert (told.user_id, told.attempt.key, told.attempt.who, told.attempt.cause) == (
        "507f1f77bcf86cd799439011",
        "email.sent:6ac74a19fa5dfaf1f5770471",
        started_by or Who.SYSTEM,
        "log:m1",
    )
    assert causes == ["email.sent:6ac74a19fa5dfaf1f5770471"]
    assert told.outcome == done(sent=1)


async def test_an_effect_of_no_row_owner_is_told_to_the_one_its_payload_names(
    timeline: RecordedTimeline,
) -> None:
    told, _ = await _attempted(_owed(user_id=None), AsyncMock(return_value=done()), timeline)
    assert told.user_id == "someone-else"


async def test_a_silent_effect_still_passes_on_what_caused_it() -> None:
    causes: list[str | None] = []

    async def run(_payload: object) -> None:
        causes.append(current_cause())

    row = _owed()
    with (
        patch("app.services.outbox.drain.outbox_repository") as repository,
        patch("app.services.outbox.drain.EFFECTS", {row.effect: Effect(run, _SILENT)}),
    ):
        repository.claim_due = AsyncMock(return_value=[row])
        repository.complete = AsyncMock(return_value=True)
        await drain_outbox()
    assert causes == ["log:m1"]


@pytest.mark.parametrize(
    ("attempts", "error", "words", "ended"),
    [
        (
            OUTBOX_MAX_ATTEMPTS,
            TimeoutError("slow"),
            "TimeoutError: slow",
            failed(Why.TIMED_OUT, "TimeoutError: slow"),
        ),
        (
            OUTBOX_MAX_ATTEMPTS + 1,
            AssertionError("must not run"),
            _NEVER_REPORTED,
            failed(Why.OUR_ERROR, f"EffectGivenUpError: {_NEVER_REPORTED}"),
        ),
    ],
    ids=["the last try failed", "the drainer died on every try"],
)
async def test_an_effect_given_up_on_ends_its_entry_with_the_reason(
    timeline: RecordedTimeline, attempts: int, error: Exception, words: str, ended: Outcome
) -> None:
    told, settled = await _attempted(
        _owed(attempts=attempts), AsyncMock(side_effect=error), timeline
    )
    settled.assert_awaited_once_with("6ac74a19fa5dfaf1f5770471", attempts, words, None)
    assert told.outcome == ended


def test_every_effect_carries_its_own_declaration() -> None:
    assert EFFECTS[OutboxEffect.PROVIDER_ACCOUNT_REVOKE].timeline == NotRecorded(
        "clean-up after an app was reconnected, which is recorded"
    )
