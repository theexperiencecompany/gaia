"""Every background job, for an account being deleted: not one of them runs, spends or writes to the person."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from arq.cron import CronJob
from arq.worker import Function
import pytest

from app.models.user_models import AccountDeletionState, UserDocument
from app.services import usage_activity
from app.worker import TASK_FUNCTIONS, WorkerSettings
from app.workers.brief_workers import build_brief_worker, build_scout_worker
from app.workers.task_envelope import OWNER_LEAVING_RESULT, arq_task
from app.workers.tasks import (
    device_tasks,
    memory_pattern_tasks,
    proactive_delivery_tasks,
    task_run_tasks,
    tell_tasks,
)
from tests.helpers import WideEventRecorder

UID = "507f1f77bcf86cd799439011"
LEAVING = UserDocument(
    id=UID,
    email="mira@example.com",
    name="Mira",
    timezone="UTC",
    deletion=AccountDeletionState(erase_after=datetime(2026, 12, 7, 9, tzinfo=UTC)),
)

SKIPS = "asks about the lock itself"
QUEUES = "only queues jobs that ask"
CLEANS = "only deletes, expires or repairs rows; acts for nobody"
SETTLES = "closes out work the deletion already stopped; its message reaches the inbox alone"
ENGINE = "the task engine asks when it starts, rings, hears and looks (test_tasks_owner_leaving)"
OPS = "tells the team, never a user"
NO_PHONES = "reads the person's phones when it runs, and the deletion removed them"

#: What each job that is not handed a user_id does about an account being deleted. The ones that
#: are handed one never start: the task envelope asks for them.
WITHOUT_A_USER_ID = {
    "start_due_tasks": ENGINE,
    "execute_task_run": ENGINE,
    "hear_app_event": ENGINE,
    "check_watches": ENGINE,
    "close_what_ended": ENGINE,
    "tell_what_is_unseen": ENGINE,
    "look_after_mail_threads": ENGINE,
    "learn_playbook": SKIPS,
    "tell_user_job": SKIPS,
    "deliver_deferred_chat_message": SKIPS,
    "warm_device_servers": SKIPS,
    "check_inactive_users": SKIPS,
    "learn_memory_patterns": SKIPS,
    "run_nurture_sequence_task": SKIPS,
    "promote_usage_badges": SKIPS,
    "backfill_active_users": QUEUES,
    "cleanup_stuck_personalization": QUEUES,
    "renew_mcp_grants": QUEUES,
    "sweep_undelivered_signup_emails": QUEUES,
    "continue_executor_run": SETTLES,
    "continue_task_run": SETTLES,
    "sweep_step_conversations": SETTLES,
    "send_push": NO_PHONES,
    "ring_for_reply": NO_PHONES,
    "ring_for_approval": NO_PHONES,
    "check_push_receipts": SETTLES,
    "sweep_abandoned_imessage_registrations": CLEANS,
    "sweep_expired_memories": CLEANS,
    "sweep_expired_briefings": CLEANS,
    "fill_missing_vectors": CLEANS,
    "purge_expired_rows": CLEANS,
    "drop_expired_tool_outputs": CLEANS,
    "prune_inactive_sessions": CLEANS,
    "prune_checkpoint_versions": CLEANS,
    "sweep_idle_sandboxes": CLEANS,
    "refresh_lab_sandboxes": "keeps a live run's sandbox; the deletion stopped every run",
    "replay_missed_apple_notifications": "records what Apple already said about a purchase",
    "reconcile_integrations": "reads whether each app is still connected; writes only that",
    "record_delivery_failure": OPS,
    "refresh_delivery_incident_task": OPS,
    "drain_outbox_task": "runs the deletion's own work",
    "erase_deleted_accounts": "erases the account",
    "count_product_totals": "counts, and names nobody",
    "run_broadcasts_task": "skips their copy",
}

pytestmark = pytest.mark.unit


def _registered() -> dict[str, Callable[..., Awaitable[object]]]:
    """Every coroutine any of GAIA's queues or crons can run, by its own name."""
    workers = (build_brief_worker(), build_scout_worker())
    jobs = [
        *TASK_FUNCTIONS,
        *(WorkerSettings.cron_jobs or []),
        *(task for worker in workers for task in worker.functions.values()),
    ]
    coroutines = [job.coroutine if isinstance(job, (Function, CronJob)) else job for job in jobs]
    return {inspect.unwrap(coroutine).__name__: coroutine for coroutine in coroutines}


def _takes_a_user(coroutine: Callable[..., object]) -> bool:
    return "user_id" in inspect.signature(coroutine).parameters


@pytest.fixture
def leaving(account_owner: AsyncMock) -> AsyncMock:
    account_owner.side_effect = {UID: LEAVING}.get
    return account_owner


@pytest.mark.usefixtures("leaving")
async def test_no_job_handed_a_user_id_starts_for_them() -> None:
    started: list[str] = []
    jobs = {name: job for name, job in _registered().items() if _takes_a_user(job)}
    assert len(jobs) > 12
    for name, job in jobs.items():
        parameters = list(inspect.signature(job).parameters)[1:]
        given = {parameter: UID if parameter == "user_id" else None for parameter in parameters}
        if name == "forget_scout_task":  # drops what a disconnected app left behind
            continue
        if await job({}, **given) != OWNER_LEAVING_RESULT:
            started.append(name)
    assert started == []


async def test_every_other_job_says_what_it_does_about_them() -> None:
    others = {name for name, job in _registered().items() if not _takes_a_user(job)}
    assert others == set(WITHOUT_A_USER_ID)


async def test_a_job_runs_for_everyone_else_and_when_it_only_cleans_up(
    account_owner: AsyncMock,
) -> None:
    ran = AsyncMock(return_value="ran")

    async def job(_ctx: object, note: str, user_id: str | None) -> str:
        return str(await ran(note, user_id))

    assert await arq_task(job)({}, "n", UID) == "ran"
    assert await arq_task(job)({}, "n", None) == "ran"
    account_owner.assert_awaited_once_with(UID)

    account_owner.return_value = LEAVING
    recorder = WideEventRecorder()
    with patch("shared.py.wide_events._loguru", recorder):
        assert await arq_task(job)({}, "n", user_id=UID) == OWNER_LEAVING_RESULT
    event = recorder.event("job")
    assert (event["skipped"], event["user"]) == (True, {"id": UID})
    assert await arq_task(job, runs_for_leaving_owner=True)({}, "n", UID) == "ran"
    assert ran.await_count == 3


@pytest.mark.usefixtures("leaving")
async def test_no_message_is_written_or_posted() -> None:
    tell = MagicMock(id="t1", user_id=UID)
    held = MagicMock(user_id=UID)
    with (
        patch.object(tell_tasks, "write_and_send", AsyncMock()) as write,
        patch.object(proactive_delivery_tasks, "post_to_platform_chat", AsyncMock()) as post,
    ):
        assert await tell_tasks.tell_user_job({}, tell) == "skipped:t1 (account being deleted)"
        assert (
            await proactive_delivery_tasks.deliver_deferred_chat_message({}, held)
            == "account_being_deleted"
        )
    write.assert_not_awaited()
    post.assert_not_awaited()


@pytest.mark.usefixtures("leaving")
async def test_the_persons_own_computer_is_not_reached() -> None:
    device = SimpleNamespace(user_id=UID)
    with (
        patch.object(device_tasks, "get_active_device", AsyncMock(return_value=device)),
        patch.object(device_tasks, "get_mcp_client", AsyncMock()) as client,
        patch.object(device_tasks, "list_device_servers", AsyncMock()),
    ):
        assert await device_tasks.warm_device_servers({}, "d1") == "account being deleted"
    client.assert_not_awaited()


@pytest.mark.usefixtures("leaving")
async def test_no_playbook_is_written_from_their_runs() -> None:
    run = AsyncMock(return_value=MagicMock(user_id=UID))
    with (
        patch.object(task_run_tasks.task_run_repository, "get_any", run),
        patch.object(task_run_tasks, "learn_from", AsyncMock()) as learn,
    ):
        assert await task_run_tasks.learn_playbook({}, "r1") == "account being deleted"
    learn.assert_not_awaited()


async def test_nothing_is_learned_from_their_memories() -> None:
    patterns = memory_pattern_tasks
    staying = LEAVING.model_copy(update={"id": "b" * 24, "deletion": None})
    people = {UID: LEAVING, staying.id: staying}
    with (
        patch.object(
            patterns.memory_patterns, "users_with_new_memories", AsyncMock(return_value=[*people])
        ),
        patch.object(patterns.user_repository, "get", AsyncMock(side_effect=people.get)),
        patch.object(patterns, "learn_patterns", AsyncMock(return_value=2)) as learn,
    ):
        assert await patterns.learn_memory_patterns({}) == "users=2 patterns=2 failed=0"
    learn.assert_awaited_once_with(staying.id, "Mira")


async def test_no_badge_email_goes_out() -> None:
    with (
        patch.object(usage_activity, "_percentile_thresholds", AsyncMock(return_value={"x": 1.0})),
        patch.object(
            usage_activity.llm_calls_repository,
            "user_window_totals",
            AsyncMock(return_value=[(UID, 9)]),
        ),
        patch.object(usage_activity, "_tier_for_total", return_value="gold"),
        patch.object(usage_activity, "_record_tier", AsyncMock(return_value=LEAVING)),
        patch.object(usage_activity, "send_badge_earned_email", AsyncMock()) as send,
    ):
        stats = await usage_activity.sync_activity_tiers()
    assert (stats["promoted"], stats["emailed"]) == (1, 0)
    send.assert_not_awaited()
