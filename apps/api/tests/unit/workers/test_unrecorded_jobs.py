"""The jobs whose own runs a user is never told about, and why each may stay silent."""

from collections.abc import Callable

from arq.cron import CronJob
import pytest

from app.constants.conversation import SWEEP_SECONDS
from app.constants.product_totals import TOTALS_HOUR, TOTALS_MINUTE
from app.db.timeline_rules import UPKEEP, NotRecorded
from app.workers.brief_workers import build_scout_worker
from app.workers.task_envelope import TIMELINE_ATTRIBUTE
from app.workers.tasks.account_deletion_tasks import account_erasure_cron
from app.workers.tasks.broadcast_tasks import broadcasts_cron
from app.workers.tasks.conversation_sweep_tasks import conversation_sweep_cron
from app.workers.tasks.outbox_tasks import outbox_drain_cron
from app.workers.tasks.product_total_tasks import product_totals_cron
from app.workers.tasks.timeline_tasks import timeline_crons


@pytest.mark.parametrize(
    "cron",
    [
        account_erasure_cron,
        broadcasts_cron,
        outbox_drain_cron,
        product_totals_cron,
        conversation_sweep_cron,
    ],
)
def test_upkeep_is_no_news(cron: Callable[[], CronJob]) -> None:
    assert getattr(cron().coroutine, TIMELINE_ATTRIBUTE) is UPKEEP


def test_the_sweep_and_the_nightly_count_run_when_they_should() -> None:
    assert conversation_sweep_cron().second == set(SWEEP_SECONDS)
    count = product_totals_cron()
    assert (count.hour, count.minute) == (TOTALS_HOUR, TOTALS_MINUTE)


async def test_reading_ahead_of_a_brief_is_told_by_the_brief() -> None:
    [refresh] = build_scout_worker().functions.values()
    assert getattr(refresh.coroutine, TIMELINE_ATTRIBUTE) == NotRecorded(
        "reads the apps ahead of a brief; the brief is recorded"
    )


def test_the_timelines_own_crons_run_every_five_minutes_and_nightly_and_tell_nothing() -> None:
    sweep, fold = timeline_crons()
    assert sweep.minute == set(range(2, 60, 5))
    assert (fold.hour, fold.minute) == (3, 50)
    for cron in (sweep, fold):
        assert getattr(cron.coroutine, TIMELINE_ATTRIBUTE) == NotRecorded(
            "it keeps the timeline itself"
        )
