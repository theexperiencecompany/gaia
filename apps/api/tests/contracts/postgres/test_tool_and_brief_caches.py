"""The keyed caches on real Postgres: HIL verdicts, tool output shapes, email verdicts and signal memory.

Each is one row per business key. A HIL risk verdict keeps the first write; the others are written by
INSERT ... ON CONFLICT DO UPDATE, so a second write replaces the first in place. Racing writes converge
on one row.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.desk_buckets import DeskBucket, Judgment
from app.constants.trigger_gates import UrgentChoice
from app.db.postgresql import Base
from app.db.repositories.email_verdicts import EmailVerdictsRepository
from app.db.repositories.hil import HilToolRiskRepository, ToolReadOnlyVerdictRepository
from app.db.repositories.signal_memory import SignalMemoryRepository
from app.db.repositories.tool_shapes import ToolShapesRepository
from app.db.tables.automation import HilToolRiskRow, ToolOutputShapeRow, ToolReadOnlyVerdictRow
from app.db.tables.briefings import EmailVerdictRow
from app.models.email_verdict_models import EmailVerdictDocument
from app.models.hil_models import HILToolRiskRecord, ToolReadOnlyVerdict
from app.models.scout_models import Signal
from app.services.quiet_hours_urgency import Urgency

USER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91cd"
START = datetime(2026, 10, 20, 7, 0, tzinfo=UTC)
CLASSIFIER = f"openai:gpt-test:{'a' * 64}"
OTHER_CLASSIFIER = f"openai:gpt-test:{'b' * 64}"
SCHEMA_V1: dict[str, object] = {"type": "object", "properties": {"a": {"type": "string"}}}
SCHEMA_V2: dict[str, object] = {
    "type": "object",
    "properties": {"a": {"type": "string"}, "b": {"type": "integer"}},
}

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture(autouse=True)
async def _users(make_user: MakeUser) -> None:
    for user in (USER, OTHER):
        await make_user(user)


async def _count(engine: AsyncEngine, table: type[Base]) -> int:
    async with engine.begin() as connection:
        return int((await connection.execute(select(func.count()).select_from(table))).scalar_one())


class TestHilCaches:
    async def test_the_first_risk_verdict_for_a_tool_and_description_stays(self, pg_engine):
        repo = HilToolRiskRepository()
        first = await repo.store_first_classification(
            HILToolRiskRecord(tool_name="t", description_hash="h1", is_destructive=True)
        )
        second = await repo.store_first_classification(
            HILToolRiskRecord(
                tool_name="t", description_hash="h1", is_destructive=False, rationale="reads only"
            )
        )

        got = await repo.find_classification("t", "h1")

        assert (first, second) == (True, True)
        assert got is not None and got.is_destructive is True
        assert await repo.find_classification("t", "other-hash") is None
        assert await repo.find_classification("other-tool", "h1") is None
        assert await _count(pg_engine, HilToolRiskRow) == 1

    async def test_racing_risk_verdicts_all_return_the_one_stored(self, pg_engine):
        repo = HilToolRiskRepository()

        returned = await asyncio.gather(
            *(
                repo.store_first_classification(
                    HILToolRiskRecord(
                        tool_name="t", description_hash="h1", is_destructive=index % 2 == 0
                    )
                )
                for index in range(4)
            )
        )

        got = await repo.find_classification("t", "h1")
        assert got is not None and set(returned) == {got.is_destructive}
        assert await _count(pg_engine, HilToolRiskRow) == 1

    async def test_a_read_only_verdict_is_keyed_by_tool_hash_and_classifier(self, pg_engine):
        repo = ToolReadOnlyVerdictRepository()
        await repo.upsert_verdict(
            ToolReadOnlyVerdict(
                tool_hash="h1", classifier=CLASSIFIER, tool_name="t", read_only=True
            )
        )
        await asyncio.gather(
            *(
                repo.upsert_verdict(
                    ToolReadOnlyVerdict(
                        tool_hash="h1", classifier=CLASSIFIER, tool_name="t", read_only=False
                    )
                )
                for _ in range(4)
            )
        )

        got = await repo.find_verdict("h1", CLASSIFIER)

        assert got is not None and got.read_only is False
        assert await repo.find_verdict("h1", OTHER_CLASSIFIER) is None
        assert await repo.find_verdict("other-hash", CLASSIFIER) is None
        assert await _count(pg_engine, ToolReadOnlyVerdictRow) == 1


class TestToolShapes:
    async def test_each_observation_replaces_the_schema_and_counts_once(self, pg_engine):
        repo = ToolShapesRepository()
        await repo.record(None, "TOOL_A", SCHEMA_V1)
        await asyncio.gather(*(repo.record(None, "TOOL_A", SCHEMA_V2) for _ in range(4)))

        shape = await repo.get_shape(None, "TOOL_A")

        assert shape is not None
        assert (shape.output_schema, shape.call_count) == (SCHEMA_V2, 5)
        assert shape.last_seen.tzinfo is not None
        assert await _count(pg_engine, ToolOutputShapeRow) == 1

    async def test_an_integrations_shape_is_kept_apart_from_the_catalog_tool_of_one_name(
        self, make_integration
    ):
        mine, other = await make_integration("mcp-one"), await make_integration("mcp-two")
        repo = ToolShapesRepository()
        await repo.record(None, "TOOL_A", SCHEMA_V1)
        await repo.record(mine, "TOOL_A", SCHEMA_V2)

        catalog_shape = await repo.get_shape(None, "TOOL_A")
        private_shape = await repo.get_shape(mine, "TOOL_A")

        assert catalog_shape is not None and catalog_shape.output_schema == SCHEMA_V1
        assert private_shape is not None and private_shape.output_schema == SCHEMA_V2
        assert await repo.get_shape(other, "TOOL_A") is None


def _verdict(
    user_id: str = USER, bucket: DeskBucket | None = DeskBucket.ACT, message_id: str = "m1"
) -> EmailVerdictDocument:
    return EmailVerdictDocument(
        user_id=user_id,
        message_id=message_id,
        answers={Judgment.REPORTS_ISSUE: 0.9, Judgment.IS_PERSON: 0.1},
        bucket=bucket,
    )


class TestEmailVerdicts:
    async def test_keeping_again_replaces_the_verdict_and_restarts_its_clock(self, pg_engine):
        repo = EmailVerdictsRepository()
        before = datetime.now(UTC)
        await repo.keep(_verdict())
        await repo.keep(_verdict(bucket=None))

        kept = await repo.get("m1", user_id=USER)

        assert kept is not None
        assert (kept.bucket, kept.urgency) == (None, None)
        assert kept.answers == {Judgment.REPORTS_ISSUE: 0.9, Judgment.IS_PERSON: 0.1}
        assert kept.created_at is not None and kept.created_at >= before
        assert await _count(pg_engine, EmailVerdictRow) == 1

    async def test_a_kept_verdict_reads_back_with_its_urgency(self):
        repo = EmailVerdictsRepository()
        urgent = _verdict().model_copy(
            update={"urgency": Urgency(probability=0.8, choice=UrgentChoice.INCIDENT)}
        )

        await repo.keep(urgent)

        kept = await repo.get("m1", user_id=USER)
        assert kept is not None and kept.urgency == urgent.urgency

    async def test_a_verdict_last_asked_exactly_at_since_is_counted(self, pg_engine):
        repo = EmailVerdictsRepository()
        await repo.keep(_verdict())
        async with pg_engine.begin() as connection:
            created_at = (
                await connection.execute(text("SELECT created_at FROM email_verdicts"))
            ).scalar_one()

        assert await repo.count_by_bucket_since(USER, since=created_at) == {DeskBucket.ACT: 1}

    async def test_verdicts_are_counted_per_bucket_for_one_user_since_a_time(self):
        repo = EmailVerdictsRepository()
        await repo.keep(_verdict(message_id="a", bucket=DeskBucket.JUNK))
        await repo.keep(_verdict(message_id="b", bucket=DeskBucket.JUNK))
        await repo.keep(_verdict(message_id="c", bucket=DeskBucket.REPLY))
        await repo.keep(_verdict(message_id="d", bucket=None))
        await repo.keep(_verdict(user_id=OTHER, message_id="e", bucket=DeskBucket.JUNK))

        assert await repo.count_by_bucket_since(USER, since=START) == {
            DeskBucket.JUNK: 2,
            DeskBucket.REPLY: 1,
        }
        assert (
            await repo.count_by_bucket_since(USER, since=datetime.now(UTC) + timedelta(hours=1))
            == {}
        )


def _signal(external_id: str, state: str | None, integration_id: str = "linear") -> Signal:
    return Signal(
        integration_id=integration_id,
        app="Linear",
        external_id=external_id,
        kind="issue",
        title=f"Issue {external_id}",
        state=state,
    )


class TestSignalMemory:
    @pytest.fixture
    def memory(self) -> SignalMemoryRepository:
        return SignalMemoryRepository()

    async def test_a_sighting_keeps_first_seen_and_tracks_the_latest_state(self, memory):
        await memory.record_seen(USER, [_signal("1", "Todo")], START)
        await memory.record_seen(USER, [_signal("1", "Done")], START + timedelta(days=2))

        [remembered] = await memory.find_for(USER, [_signal("1", None)])

        assert (
            remembered.first_seen,
            remembered.last_seen,
            remembered.last_state,
            remembered.times_shown,
        ) == (START, START + timedelta(days=2), "Done", 0)

    async def test_one_brief_records_all_its_sightings_and_a_repeat_keeps_its_last_state(
        self, memory
    ):
        signals = [_signal(str(n), "Todo") for n in range(5)]

        await memory.record_seen(USER, [*signals, _signal("0", "Done")], START)

        remembered = {m.external_id: m.last_state for m in await memory.find_for(USER, signals)}
        assert remembered == {"0": "Done", "1": "Todo", "2": "Todo", "3": "Todo", "4": "Todo"}

    async def test_marking_shown_counts_each_delivery_for_that_user_only(self, memory):
        signals = [_signal("1", "Todo"), _signal("2", "Todo")]
        await memory.record_seen(USER, signals, START)
        await memory.record_seen(OTHER, signals, START)

        await memory.mark_shown(USER, signals[:1], START + timedelta(days=1))
        await memory.mark_shown(USER, signals[:1], START + timedelta(days=2))

        owned = {m.external_id: m for m in await memory.find_for(USER, signals)}
        assert (owned["1"].times_shown, owned["1"].last_shown) == (2, START + timedelta(days=2))
        assert (owned["2"].times_shown, owned["2"].last_shown) == (0, None)
        assert all(m.times_shown == 0 for m in await memory.find_for(OTHER, signals))

    async def test_forgetting_an_integration_leaves_the_others(self, memory):
        await memory.record_seen(
            USER, [_signal("1", "Todo"), _signal("9", "Open", "github")], START
        )

        assert await memory.delete_for_integration(USER, "linear") == 1
        assert [m.integration_id for m in await memory.list_for_user(USER)] == ["github"]

    async def test_empty_batches_write_nothing(self, memory):
        await memory.record_seen(USER, [], START)
        await memory.mark_shown(USER, [], START)

        assert await memory.find_for(USER, []) == []
        assert await memory.list_for_user(USER) == []
