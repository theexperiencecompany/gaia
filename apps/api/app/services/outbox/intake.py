"""Intake: how a report enters the outbox, and what happens to it before anyone is told.

submit is durable: it enqueues an ARQ job keyed by the report id and raises when the
enqueue fails, so a producer never believes a report it lost. The job body is
process_report: insert the item once (a second submit of the same report finds it),
let the latest report of a replace subject stand, have the Judge read what it means for
the user (unless the Rails decide it without one), apply the policy, and send what is to
be told. The verdict is kept on the item either way. A report that waits for its user's
other reports is handed back to the queue deferred by the batch window, so no worker sleeps.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.constants.log_tags import LogTag
from app.constants.outbox import (
    OUTBOX_BATCHED_JOB_ID_SUFFIX,
    OUTBOX_INTAKE_TASK,
    OUTBOX_ITEM_RETENTION_SECONDS,
    OUTBOX_JOB_ID_PREFIX,
    OUTBOX_JOB_QUEUE,
    OUTBOX_RECOVERY_AFTER_SECONDS,
    OUTBOX_RECOVERY_MAX_ATTEMPTS,
)
from app.constants.outbox_attention import FLUSH_MAX_ITEMS_PER_RUN, HoldReason
from app.constants.outbox_judge import (
    JUDGE_BATCH_WINDOW_SECONDS,
    JUDGE_INTERRUPT_CAP_WINDOW_SECONDS,
)
from app.constants.websocket import ReportSettledOutcome
from app.db.repositories.outbox_items import outbox_items_repository
from app.models.outbox_models import OutboxItemDocument
from app.services.analytics_service import capture
from app.services.outbox.attention import place_item
from app.services.outbox.deliver import flush_items, flush_subject, user_outbox_turn
from app.services.outbox.flush_queue import schedule_flush
from app.services.outbox.holds import Hold, Placement, Record, Tell
from app.services.outbox.judge import judge_report
from app.services.outbox.judge_models import PRIVATE_SENSITIVITIES, ItemJudgement, Moment
from app.services.outbox.judge_verdict import with_fact_key
from app.services.outbox.metrics import (
    OUTBOX_ITEMS_DROPPED,
    OUTBOX_ITEMS_HELD,
    OUTBOX_JUDGE_INTERRUPT_CAPPED,
)
from app.services.outbox.models import (
    Initiative,
    ItemHold,
    ItemState,
    OutboxReport,
    SubjectKind,
    SubjectMerge,
)
from app.services.outbox.policy import (
    Decision,
    DecisionKind,
    decide,
    is_judge_free,
    is_progress,
    waits_for_batch,
)
from app.services.outbox.settled import announce_settled, fail_exhausted
from app.services.outbox.watching import is_watched_live
from app.utils import clock
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.analytics import Dedupe, UserId
from shared.py.analytics.catalog.delivery import DeliveryItemHeld
from shared.py.wide_events import log


async def submit(report: OutboxReport) -> None:
    """Hand a report to the outbox: durable once this returns, and raises when it cannot be."""
    await _enqueue(report, batched=False)


async def _enqueue(report: OutboxReport, *, batched: bool) -> None:
    pool = await RedisPoolManager.get_pool()
    suffix = OUTBOX_BATCHED_JOB_ID_SUFFIX if batched else ""
    await enqueue_worker_job(
        pool,
        OUTBOX_INTAKE_TASK,
        report.model_dump(mode="json"),
        batched,
        _job_id=f"{OUTBOX_JOB_ID_PREFIX}{report.report_id}{suffix}",
        _queue_name=OUTBOX_JOB_QUEUE,
        _defer_by=JUDGE_BATCH_WINDOW_SECONDS if batched else None,
    )


async def _judge_and_decide(
    report: OutboxReport, *, watched_live: bool
) -> tuple[Decision, ItemJudgement | None]:
    """Have the Judge read the report unless the policy needs no one to, and decide with the Rails."""
    if is_judge_free(report, watched_live=watched_live):
        return decide(report, None, watched_live=watched_live), None
    judged = await judge_report(report)
    verdict = with_fact_key(judged, report) if judged is not None else None
    raised = await outbox_items_repository.count_raised_interrupts_since(
        report.recipient, clock.now() - timedelta(seconds=JUDGE_INTERRUPT_CAP_WINDOW_SECONDS)
    )
    told_before = verdict is not None and await outbox_items_repository.has_sent_covering(
        report.recipient, report, same_fact_key=verdict.same_fact_key
    )
    decision = decide(
        report,
        verdict,
        watched_live=watched_live,
        interrupts_raised_today=raised,
        told_before=told_before,
    )
    if decision.interrupt_capped:
        OUTBOX_JUDGE_INTERRUPT_CAPPED.inc()
        log.error(
            f"{LogTag.NOTIFICATION} Judge asked for more interrupts than the daily cap allows",
            report_id=report.report_id,
        )
    return decision, ItemJudgement(
        verdict=verdict,
        judge_unavailable=verdict is None,
        raised_interrupt=decision.raised_interrupt,
        sensitivity=decision.sensitivity,
    )


async def settle_report(
    report: OutboxReport,
    *,
    prior_hold: ItemHold | None = None,
    released: bool = False,
) -> ItemState | None:
    """Judge a report, decide and place it; return the state it was left in, None when another worker settled it first.

    QUEUED means it is to be told now, HELD that it waits for an instant (a flush is scheduled),
    DROPPED that it is recorded and never alerted. released says it already waited out a hold.
    """
    watched_live = is_progress(report) and await is_watched_live(report)
    decision, judgement = await _judge_and_decide(report, watched_live=watched_live)
    verdict = judgement.verdict if judgement is not None else None
    drop_reason = decision.drop_reason if decision.kind is DecisionKind.RECORD_ONLY else None
    placement: Placement = Tell()
    if drop_reason is None:
        placement = await place_item(
            report, decision.urgency, verdict, prior_hold=prior_hold, released=released
        )
        if isinstance(placement, Record):
            drop_reason = placement.reason
    if drop_reason is not None:
        dropped = await outbox_items_repository.drop(
            report.recipient, report.report_id, drop_reason, judgement=judgement
        )
        if dropped is None:
            return None
        OUTBOX_ITEMS_DROPPED.labels(reason=drop_reason.value).inc()
        await announce_settled(report, ReportSettledOutcome.RECORDED)
        log.info(
            f"{LogTag.NOTIFICATION} Outbox report recorded, not alerted",
            drop_reason=drop_reason.value,
        )
        return ItemState.DROPPED
    if isinstance(placement, Hold):
        return await _hold(report, decision, judgement, placement, prior_hold)
    queued = await outbox_items_repository.queue(
        report.recipient,
        report.report_id,
        urgency=decision.urgency,
        mode=decision.mode,
        judgement=judgement,
    )
    return ItemState.QUEUED if queued is not None else None


async def _hold(
    report: OutboxReport,
    decision: Decision,
    judgement: ItemJudgement | None,
    placement: Hold,
    prior_hold: ItemHold | None,
) -> ItemState | None:
    now = clock.now()
    deferrals = prior_hold.deferrals if prior_hold is not None else 0
    hold = ItemHold(
        reason=placement.reason,
        until=placement.until,
        since=prior_hold.since if prior_hold is not None else now,
        deferrals=deferrals + (1 if placement.reason is HoldReason.WAIT_FOR_RUN else 0),
    )
    held = await outbox_items_repository.hold(
        report.recipient,
        report.report_id,
        hold,
        urgency=decision.urgency,
        mode=decision.mode,
        judgement=judgement,
    )
    if held is None:
        return None
    await schedule_flush(report.recipient, placement.until)
    OUTBOX_ITEMS_HELD.labels(reason=placement.reason.value).inc()
    capture(
        UserId(report.recipient),
        DeliveryItemHeld(reason=placement.reason.value, max_class=decision.urgency.name.lower()),
        Dedupe(key=f"{report.report_id}:{int(placement.until.timestamp())}", occurred_at=now),
    )
    log.info(
        f"{LogTag.NOTIFICATION} Outbox report held",
        hold_reason=placement.reason.value,
        hold_until=placement.until.isoformat(),
    )
    return ItemState.HELD


async def _queue_if_to_be_told(report: OutboxReport, *, batched: bool) -> bool:
    """Run a received report through supersede, the Judge and the policy; True when it is queued to be told.

    False also when it was handed back to the queue to wait for its user's other reports,
    and when it was held or recorded.
    """
    if (
        report.subject.merge is SubjectMerge.REPLACE
        and not await outbox_items_repository.apply_replace(report)
    ):
        log.info(f"{LogTag.NOTIFICATION} Outbox report superseded by a newer one")
        return False
    watched_live = is_progress(report) and await is_watched_live(report)
    if (
        not batched
        and waits_for_batch(report)
        and not is_judge_free(report, watched_live=watched_live)
    ):
        await _enqueue(report, batched=True)
        return False
    return await settle_report(report) is ItemState.QUEUED


async def process_report(report: OutboxReport, *, batched: bool = False) -> None:
    """Take a submitted report in and, when it is to be told, tell it.

    Idempotent on (recipient, report_id): a report already settled is left alone, and
    one a crashed attempt left received or queued is carried on from where it stopped.
    batched says the report already waited for its user's other reports.

    Everything from the Judge to the send runs in the user's turn, so the Judge reads a ledger that
    holds every message told before; the user's earlier reports still received are taken in first,
    so a later report of the same fact never overtakes the one it repeats.
    """
    log.set_ns(
        "outbox",
        report_id=report.report_id,
        producer=report.producer.value,
        subject_kind=report.subject.kind.value,
    )
    stored = await outbox_items_repository.insert_if_new(
        report, expires_at=clock.now() + timedelta(seconds=OUTBOX_ITEM_RETENTION_SECONDS)
    )
    async with user_outbox_turn(report.recipient):
        item = (
            await outbox_items_repository.get_by_report(report.recipient, report.report_id)
            or stored.item
        )
        if item.state not in (ItemState.RECEIVED, ItemState.QUEUED):
            log.info(
                f"{LogTag.NOTIFICATION} Outbox report already taken in",
                created=stored.created,
                item_state=item.state.value,
            )
            return
        if item.created_at is None:
            raise ValueError(f"outbox item {report.report_id} was stored without created_at")
        await _tell_earlier_reports(report, item.created_at)
        if item.state is ItemState.RECEIVED and not await _take_in(report, batched=batched):
            return
        series = report.subject.series
        if series is not None:
            await _take_in_the_rest_of_its_series(report, series)
        absorbed = await _absorb_due_holds(report)
        await flush_subject(
            report.recipient,
            report.subject.id,
            series=series,
            also=absorbed.released,
        )
    if absorbed.failures:
        raise ExceptionGroup("outbox intake could not settle every held item", absorbed.failures)


async def _tell_earlier_reports(report: OutboxReport, received_before: datetime) -> None:
    """Take in and tell the user's reports that arrived before this one and are still received, so this one is judged after them."""
    queued = [
        earlier.report_id
        for earlier in await outbox_items_repository.list_received_before(
            report.recipient, received_before, excluding=report.report_id
        )
        if await _take_in(earlier.report, batched=True)
    ]
    if queued:
        await flush_items(report.recipient, queued)


async def _take_in(report: OutboxReport, *, batched: bool) -> bool:
    """Take a received report in; True when it is queued to be told now."""
    if report.subject.kind is SubjectKind.ASK:
        await outbox_items_repository.settle_answered_asks(report)
    return await _queue_if_to_be_told(report, batched=batched)


async def _take_in_the_rest_of_its_series(report: OutboxReport, series: str) -> None:
    """Judge now what of the series still waits out the batch window, so it is told in this message.

    Told apart, a late run waiting the window went out after the next run's answer that did not.
    """
    for waiting in await outbox_items_repository.list_received_of_series(
        report.recipient, series, excluding=report.report_id
    ):
        await _take_in(waiting.report, batched=True)


@dataclass(frozen=True, slots=True)
class DueHoldsSettled:
    """What settling due held items came to: the ones now queued to be told, and the errors of those that could not be settled."""

    released: list[str]
    failures: list[Exception]


def _held_for_call(item: OutboxItemDocument) -> bool:
    """Whether the item waited for a call to end, which is no hold of its own kind: it is placed as new."""
    return item.hold is not None and item.hold.reason is HoldReason.IN_CALL


async def _queue_as_placed(item: OutboxItemDocument) -> ItemState | None:
    """Queue a held item to be told as it was placed, without judging it again."""
    if item.urgency is None or item.mode is None:
        raise ValueError(f"held outbox item {item.report_id} was stored without urgency or mode")
    queued = await outbox_items_repository.queue(
        item.user_id, item.report_id, urgency=item.urgency, mode=item.mode
    )
    return ItemState.QUEUED if queued is not None else None


async def _settle_due(item: OutboxItemDocument) -> ItemState | None:
    """Settle a held item whose hold ended: a time the user chose ends by telling it, any other hold by placing it again."""
    if item.hold is None or item.hold.reason is not HoldReason.USER_SET:
        return await settle_report(
            item.report, prior_hold=item.hold, released=not _held_for_call(item)
        )
    return await _queue_as_placed(item)


async def settle_due_held(
    items: list[OutboxItemDocument],
    now: datetime,
    settle: Callable[[OutboxItemDocument], Awaitable[ItemState | None]] = _settle_due,
) -> DueHoldsSettled:
    """Settle held items whose hold ended; an item that cannot be settled stays held, is counted toward giving up, and its error is returned."""
    released: list[str] = []
    failures: list[Exception] = []
    for item in items:
        try:
            state = await settle(item)
        except Exception as error:
            log.error(
                f"{LogTag.NOTIFICATION} Outbox could not settle a held item",
                user_id=item.user_id,
                report_id=item.report_id,
                error=str(error),
                error_type=type(error).__name__,
            )
            failures.append(error)
            counted = await outbox_items_repository.count_failed_settle(
                item.user_id,
                item.report_id,
                now,
                now - timedelta(seconds=OUTBOX_RECOVERY_AFTER_SECONDS),
            )
            if counted is not None and counted.recovery_attempts > OUTBOX_RECOVERY_MAX_ATTEMPTS:
                await fail_exhausted(counted)
            continue
        if state is ItemState.QUEUED:
            released.append(item.report_id)
    return DueHoldsSettled(released, failures)


def _is_bad_moment(item: OutboxItemDocument) -> bool:
    """Whether the Judge found now a bad moment for the item, or it was held for one."""
    verdict = item.judgement.verdict if item.judgement is not None else None
    return (item.hold is not None and item.hold.reason is HoldReason.BAD_MOMENT) or (
        verdict is not None and verdict.moment is not Moment.OK
    )


def _is_private(item: OutboxItemDocument) -> bool:
    return item.judgement is not None and item.judgement.sensitivity in PRIVATE_SENSITIVITIES


def _joins_message_of(item: OutboxItemDocument, carrier: OutboxReport) -> bool:
    """Whether a held item may ride in the carrier's message.

    It must ask for the same chat app and not wait for a dormant user's digest. A bad-moment item
    keeps its own telling, and a private one rides only in the user's own scheduled digest.
    """
    hold = item.hold
    return (
        item.report.delivery_policy.channel == carrier.delivery_policy.channel
        and not (hold is not None and hold.reason is HoldReason.DORMANT)
        and not _is_bad_moment(item)
        and (carrier.initiative is Initiative.USER_SCHEDULED or not _is_private(item))
    )


def _waits_for_run(item: OutboxItemDocument, now: datetime) -> bool:
    """Whether the item still waits for a run to report, which the message about to go out is."""
    return (
        item.hold is not None
        and item.hold.reason is HoldReason.WAIT_FOR_RUN
        and item.hold.until > now
    )


async def _absorb_due_holds(carrier: OutboxReport) -> DueHoldsSettled:
    """Settle the user's held items whose hold has ended, or that wait for a run, so the message about to go out carries them: one ping, not two."""
    now = clock.now()
    held = [
        item
        for item in await outbox_items_repository.list_held_for_message(
            carrier.recipient, now, limit=FLUSH_MAX_ITEMS_PER_RUN
        )
        if item.report_id != carrier.report_id and _joins_message_of(item, carrier)
    ]
    waiting = [item for item in held if _waits_for_run(item, now)]
    settled = await settle_due_held([item for item in held if item not in waiting], now)
    carried = await settle_due_held(waiting, now, _queue_as_placed)
    return DueHoldsSettled(settled.released + carried.released, settled.failures + carried.failures)
