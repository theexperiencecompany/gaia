"""purge_expired on real Postgres: each table keeps a row exactly as long as its retention says."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import ensure_postgres_conversation

from app.constants.payments import CLAIMED_STATUS, PROCESSED_WEBHOOK_RETENTION, ClaimedStatus
from app.db import retention
from app.db.repositories.bot_sessions import BotSessionsRepository
from app.db.repositories.processed_webhooks import ProcessedWebhooksRepository
from app.db.retention import RETENTIONS, Retention, purge_expired
from app.db.tables.billing import ProcessedWebhookRow
from app.db.tables.conversations import BotSessionRow
from app.models.payment_models import ProcessedWebhookDocument
from app.models.webhook_models import WebhookProcessingStatus

pytestmark = pytest.mark.usefixtures("pg_engine")

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
EVENT_TYPE = "subscription.active"
webhooks = ProcessedWebhooksRepository()


async def _webhook(
    webhook_id: str, *, age: timedelta, status: WebhookProcessingStatus | ClaimedStatus
) -> None:
    await webhooks.create(
        ProcessedWebhookDocument(
            webhook_id=webhook_id, event_type=EVENT_TYPE, status=status, processed_at=NOW - age
        )
    )


async def test_a_webhook_record_is_kept_thirty_days_and_a_stuck_claim_two() -> None:
    await _webhook("old", age=timedelta(days=31), status=WebhookProcessingStatus.PROCESSED)
    await _webhook("recent", age=timedelta(days=29), status=WebhookProcessingStatus.PROCESSED)
    await _webhook("stuck", age=timedelta(days=3), status=CLAIMED_STATUS)
    await _webhook("claiming", age=timedelta(hours=1), status=CLAIMED_STATUS)

    purged = await purge_expired(NOW)

    assert purged["processed_webhooks"] == 2
    assert await webhooks.get("old") is None
    assert await webhooks.get("stuck") is None
    assert await webhooks.get("recent") is not None
    assert await webhooks.get("claiming") is not None


async def test_a_record_exactly_as_old_as_its_retention_is_kept() -> None:
    await _webhook(
        "edge", age=PROCESSED_WEBHOOK_RETENTION, status=WebhookProcessingStatus.PROCESSED
    )

    assert (await purge_expired(NOW))["processed_webhooks"] == 0
    assert await webhooks.get("edge") is not None


@pytest.mark.regression
async def test_a_table_that_cannot_be_purged_stops_no_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _webhook("old", age=timedelta(days=31), status=WebhookProcessingStatus.PROCESSED)
    broken = Retention(BotSessionRow, "updated_at", timedelta(0))
    works = Retention(ProcessedWebhookRow, "processed_at", PROCESSED_WEBHOOK_RETENTION)
    monkeypatch.setattr(retention, "RETENTIONS", (broken, works))
    purge = retention._purge

    async def lock_timeout_on_the_first(rule: Retention, now: datetime) -> int:
        if rule is broken:
            raise TimeoutError("lock timeout")
        return await purge(rule, now)

    monkeypatch.setattr(retention, "_purge", lock_timeout_on_the_first)

    with pytest.raises(ExceptionGroup, match="1 retention rules failed") as failed:
        await purge_expired(NOW)

    assert failed.value.exceptions[0].__notes__ == ["while purging bot_sessions by updated_at"]
    assert await webhooks.get("old") is None


async def test_a_bot_session_quiet_past_its_retention_is_purged(pg_engine: AsyncEngine) -> None:
    sessions = BotSessionsRepository()
    for key, age in (("quiet", timedelta(days=31)), ("live", timedelta(days=1))):
        await ensure_postgres_conversation(pg_engine, key, "6812f0b3c9a14e2b7d5a9c01")
        await sessions.claim_session(
            session_key=key,
            platform="telegram",
            platform_user_id=key,
            channel_id=None,
            candidate_conversation_id=key,
        )
        async with pg_engine.begin() as connection:
            await connection.execute(
                text("UPDATE bot_sessions SET updated_at = :at WHERE session_key = :key"),
                {"at": NOW - age, "key": key},
            )

    assert (await purge_expired(NOW))["bot_sessions"] == 1
    assert await sessions.get_by_session_key("quiet") is None
    assert await sessions.get_by_session_key("live") is not None


async def test_a_run_loses_its_details_after_ninety_days_and_keeps_its_summary(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    await make_user("6812f0b3c9a14e2b7d5a9c02")
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO tasks (id, user_id, assignee, title) VALUES ('t', :me, 'gaia', 't')"),
            {"me": "6812f0b3c9a14e2b7d5a9c02"},
        )
        for run, days in (("old", 91), ("recent", 89)):
            await connection.execute(
                text(
                    "INSERT INTO task_runs (id, task_id, user_id, cause, status, started_at,"
                    " completed_at, summary, trace) VALUES (:id, 't', :me, 'manual', 'success',"
                    " :at, :at, 'Sent it', '[{\"tool\": \"x\"}]')"
                ),
                {"id": run, "me": "6812f0b3c9a14e2b7d5a9c02", "at": NOW - timedelta(days=days)},
            )

    assert (await purge_expired(NOW))["task_runs"] == 1
    assert (await purge_expired(NOW))["task_runs"] == 0

    async with pg_engine.connect() as connection:
        rows = await connection.execute(
            text("SELECT id, summary, jsonb_array_length(trace) FROM task_runs ORDER BY id")
        )
        assert [tuple(row) for row in rows] == [("old", "Sent it", 0), ("recent", "Sent it", 1)]


async def test_every_declared_table_is_purged_and_reported() -> None:
    purged = await purge_expired(NOW)

    assert set(purged) == {rule.table.__tablename__ for rule in RETENTIONS}
    assert set(purged.values()) == {0}
