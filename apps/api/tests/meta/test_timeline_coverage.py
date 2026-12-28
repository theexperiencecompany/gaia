"""Nothing can be added to GAIA that the timeline silently misses: every table, job, status and reason is walked.

A table with no declaration and a job registered without one already fail to load or to
type-check; these find what loads and is still wrong.
"""

from __future__ import annotations

from arq.cron import CronJob
from arq.worker import Function
import pytest
from sqlalchemy import Table

from app.constants.timeline import KIND_MEANINGS, Kind
from app.db.tables import Base
from app.db.tables.columns import closed_sets
from app.db.timeline_rules import ANY_VALUE, NotRecorded, Records, RecordsWork
from app.services.outbox.effects import EFFECTS
from app.services.timeline.job import NoProof, Work
from app.utils.callables import callable_name
from app.worker import TASK_FUNCTIONS
from app.workers.brief_workers import build_brief_worker, build_scout_worker
from app.workers.composio_webhook_worker import build_composio_webhook_worker
from app.workers.config.worker_settings import WorkerSettings
from app.workers.task_envelope import TIMELINE_ATTRIBUTE


def _rules() -> list[tuple[Table, Records | RecordsWork | NotRecorded]]:
    return [
        (mapper.local_table, mapper.class_.timeline)
        for mapper in Base.registry.mappers
        if isinstance(mapper.local_table, Table)
    ]


def _jobs() -> dict[str, object]:
    """Every job any queue or cron can run, by name, with what it declared; arq needs a running loop."""
    workers = (build_brief_worker(), build_scout_worker(), build_composio_webhook_worker())
    jobs = [
        *TASK_FUNCTIONS,
        *(WorkerSettings.cron_jobs or []),
        *(task for worker in workers for task in worker.functions.values()),
    ]
    coroutines = [job.coroutine if isinstance(job, Function | CronJob) else job for job in jobs]
    return {callable_name(job): getattr(job, TIMELINE_ATTRIBUTE, None) for job in coroutines}


async def test_every_job_says_what_it_tells_the_user() -> None:
    silent = [name for name, told in _jobs().items() if not isinstance(told, Work | NotRecorded)]
    assert silent == [], "registered past arq_task, so nothing it does or fails at is told"


async def test_every_reason_for_silence_is_a_reason() -> None:
    reasons = [rule.reason for _, rule in _rules() if isinstance(rule, NotRecorded)]
    reasons += [told.reason for told in _jobs().values() if isinstance(told, NotRecorded)]
    reasons += [
        told.proof.reason
        for told in _jobs().values()
        if isinstance(told, Work) and isinstance(told.proof, NoProof)
    ]
    assert [reason for reason in reasons if len(reason.split()) < 3] == []


@pytest.mark.parametrize(
    ("table", "rule"),
    [(table, rule) for table, rule in _rules() if isinstance(rule, RecordsWork)],
    ids=lambda value: value.name if isinstance(value, Table) else "",
)
def test_every_status_and_reason_a_table_can_hold_is_read(table: Table, rule: RecordsWork) -> None:
    closed = {found.column: found.values for found in closed_sets(table)}
    unread = [
        f"{column}={value}"
        for column in rule.state
        for value in closed.get(column, frozenset())
        if value not in rule.results and ANY_VALUE not in rule.results
    ]
    if rule.reason is not None:
        unread += [
            f"{rule.reason}={value}" for value in closed[rule.reason] if value not in rule.reasons
        ]
    assert unread == [], f"map them in app/db/tables/timeline_reasons.py for {rule.what}"


def test_every_outbox_effect_says_what_it_tells_the_user() -> None:
    silent = [
        effect
        for effect, run in EFFECTS.items()
        if not isinstance(run.timeline, Work | NotRecorded)
    ]
    assert silent == []


def test_two_tables_never_tell_the_same_thing() -> None:
    kinds = [
        kind
        for _, rule in _rules()
        if isinstance(rule, Records | RecordsWork)
        for kind in rule.kinds
    ]
    assert sorted(kinds) == sorted(set(kinds))


def test_every_kind_is_explained_to_its_reader() -> None:
    assert set(KIND_MEANINGS) == set(Kind)
