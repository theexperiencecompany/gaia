"""What a summary is written from, on real Postgres: one person's use, and the crowd an answer hides in."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
import json

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.helpers import ensure_postgres_conversation

from app.constants.account_deletion import USAGE_TREND_WINDOW, SummaryFeature
from app.constants.chat import ConversationSource
from app.db.repositories.deleted_account_summaries import (
    deleted_account_summary_repository as summaries,
)
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.deleted_account_models import FeatureUse, SharedAnswers
from app.models.user_models import BioStatus, OnboardingPhase, OnboardingPreferences, UserDocument
from shared.py.analytics.catalog.onboarding import HeardFrom
from shared.py.ids import new_object_id

LEFT = datetime(2026, 12, 20, 15, tzinfo=UTC)
FIRST = datetime(2026, 10, 1, 9, tzinfo=UTC)
#: Each feature's own insert; :id, :u and :at are the row's id, owner and creation.
_FEATURE_ROWS = {
    SummaryFeature.TODOS: "INSERT INTO todos (id, user_id, title, created_at)"
    " VALUES (:id, :u, 't', :at)",
    SummaryFeature.WORKFLOWS: "INSERT INTO workflows"
    " (id, user_id, title, trigger_type, delivery, created_at)"
    " VALUES (:id, :u, 'wf', 'manual', 'now', :at)",
    SummaryFeature.BRIEFS: "INSERT INTO briefings (id, user_id, date, payload, created_at)"
    """ VALUES (:id, :u, CAST(CAST(:at AS timestamptz) AS date), '{"form": "edition"}', :at)""",
}
_SNAPSHOT = (
    "INSERT INTO usage_snapshots (id, user_id, plan_type, features, snapshot_date)"
    " VALUES (:id, :u, 'free', CAST(:f AS jsonb), now())"
)
_LLM_CALL = (
    "INSERT INTO llm_calls (id, user_id, agent_name, background, charge_to_budget,"
    " model_requested, cost_usd, cost_source)"
    " VALUES (:id, :u, 'comms', false, true, 'm', :usd, 'provider')"
)

pytestmark = pytest.mark.usefixtures("pg_engine")


async def _insert(engine: AsyncEngine, statement: str, *rows: Mapping[str, object]) -> None:
    async with engine.begin() as connection:
        await connection.execute(text(statement), [dict(row) for row in rows])


async def _person(**answers: object) -> str:
    user = await user_repository.create(
        UserDocument(
            email=f"{new_object_id()}@gaia.dev",
            name="U",
            timezone=str(answers.pop("timezone", "Asia/Kolkata")),
        )
    )
    if answers:
        await user_repository.complete_onboarding(
            user.id,
            phase=OnboardingPhase.COMPLETED,
            bio_status=BioStatus.PENDING,
            preferences=OnboardingPreferences.model_validate(answers),
        )
    return user.id


async def _chat(
    engine: AsyncEngine,
    user_id: str,
    *moments: datetime,
    source: ConversationSource = ConversationSource.WEB,
    kind: str = "user_message",
) -> None:
    conversation_id = new_object_id()
    await ensure_postgres_conversation(engine, conversation_id, user_id)
    await _insert(
        engine,
        "UPDATE conversations SET source = :source WHERE conversation_id = :id",
        {"source": source.value, "id": conversation_id},
    )
    if moments:
        await _insert(
            engine,
            "INSERT INTO conversation_entries"
            " (id, conversation_id, user_id, seq, entry_id, at, kind)"
            " VALUES (:id, :c, :u, :seq, :entry, :at, :kind)",
            *(
                {
                    "id": new_object_id(),
                    "c": conversation_id,
                    "u": user_id,
                    "seq": seq,
                    "entry": f"e{seq}",
                    "at": at,
                    "kind": kind,
                }
                for seq, at in enumerate(moments, start=1)
            ),
        )


async def _snapshot(engine: AsyncEngine, user_id: str, *features: Mapping[str, object]) -> None:
    await _insert(
        engine, _SNAPSHOT, {"id": new_object_id(), "u": user_id, "f": json.dumps(features)}
    )


async def _spend(engine: AsyncEngine, user_id: str, *dollars: float) -> None:
    await _insert(
        engine, _LLM_CALL, *({"id": new_object_id(), "u": user_id, "usd": usd} for usd in dollars)
    )


async def test_someone_who_never_used_gaia_reads_as_nothing(pg_engine: AsyncEngine) -> None:
    someone_else = await _person()
    await _chat(pg_engine, someone_else, LEFT)
    await _spend(pg_engine, someone_else, 4.0)

    usage = await summaries.usage_of(await _person(), LEFT)

    assert [(use.count, use.first_at) for use in usage.features] == [(0, None)] * 8
    assert (usage.active_days, usage.recent_active_days, usage.earlier_active_days) == (0, 0, 0)
    assert (usage.surfaces, usage.hit_limit, usage.ai_cost_usd) == ([], False, 0.0)


async def test_every_feature_counts_the_persons_own_rows(pg_engine: AsyncEngine) -> None:
    person, someone_else = await _person(), await _person()
    for statement in _FEATURE_ROWS.values():
        await _insert(
            pg_engine,
            statement,
            {"id": new_object_id(), "u": person, "at": FIRST + timedelta(days=2)},
            {"id": new_object_id(), "u": person, "at": FIRST},
            {"id": new_object_id(), "u": someone_else, "at": FIRST - timedelta(days=9)},
        )

    used = {use.feature: use for use in (await summaries.usage_of(person, LEFT)).features}

    assert set(used) == set(SummaryFeature) - {SummaryFeature.NONE}
    for feature in _FEATURE_ROWS:
        assert used[feature] == FeatureUse(feature=feature, count=2, first_at=FIRST)


async def test_images_gaia_made_are_not_counted_as_the_persons_files(
    pg_engine: AsyncEngine,
) -> None:
    person = await _person()
    await _insert(
        pg_engine,
        "INSERT INTO files (file_id, kind, filename, type, size, url, public_id, user_id, created_at)"
        " VALUES (:id, :kind, 'logo.png', 'image/png', 1, 'u', :id, :u, :at)",
        *(
            {"id": new_object_id(), "kind": kind, "u": person, "at": FIRST}
            for kind in ("chat_upload", "generated_image")
        ),
    )

    used = {use.feature: use for use in (await summaries.usage_of(person, LEFT)).features}

    assert used[SummaryFeature.FILES].count == 1


async def test_days_are_counted_ever_and_in_the_two_fortnights_before_leaving(
    pg_engine: AsyncEngine,
) -> None:
    person = await _person()
    recent, earlier = LEFT - USAGE_TREND_WINDOW, LEFT - 2 * USAGE_TREND_WINDOW
    before = earlier - timedelta(days=1)
    await _chat(
        pg_engine,
        person,
        before,
        earlier,  # the earlier window's first moment
        earlier + timedelta(days=1),
        earlier + timedelta(days=1, hours=1),
        recent,  # the recent window's first moment, so never the earlier one's
        LEFT - timedelta(hours=2),
        LEFT - timedelta(hours=1),  # one day, however many messages
    )
    await _chat(pg_engine, person, LEFT - timedelta(days=3), kind="stop_requested")

    usage = await summaries.usage_of(person, LEFT)

    [chat] = [use for use in usage.features if use.feature is SummaryFeature.CHAT]
    assert (chat.count, chat.first_at) == (7, before)
    assert (usage.active_days, usage.recent_active_days, usage.earlier_active_days) == (5, 2, 2)


async def test_a_day_is_a_utc_day_whatever_the_sessions_timezone(pg_engine: AsyncEngine) -> None:
    person = await _person()
    evening = LEFT.replace(hour=18)
    # Two days in India, one in UTC.
    await _chat(pg_engine, person, evening, evening + timedelta(hours=1))

    @unit_of_work
    async def read_in_india() -> int:
        await summaries._rows(text("SELECT set_config('TimeZone', 'Asia/Kolkata', true)"))
        return (await summaries.usage_of(person, LEFT)).active_days

    assert await read_in_india() == 1


async def test_surfaces_are_the_apps_they_talked_in_and_never_gaias_own_chats(
    pg_engine: AsyncEngine,
) -> None:
    person = await _person()
    for source in (
        ConversationSource.WEB,
        ConversationSource.TELEGRAM,
        ConversationSource.TELEGRAM,
        ConversationSource.WORKFLOW_SYSTEM,
        ConversationSource.BACKGROUND,
    ):
        await _chat(pg_engine, person, source=source)

    usage = await summaries.usage_of(person, LEFT)

    assert usage.surfaces == [ConversationSource.TELEGRAM, ConversationSource.WEB]


async def test_ai_cost_is_the_sum_of_their_calls(pg_engine: AsyncEngine) -> None:
    person, someone_else = await _person(), await _person()
    await _spend(pg_engine, person, 1.25, 0.5)
    await _spend(pg_engine, someone_else, 90.0)
    assert (await summaries.usage_of(person, LEFT)).ai_cost_usd == pytest.approx(1.75)


@pytest.mark.parametrize(
    ("used", "limit", "hit"), [(4, 5, False), (5, 5, True), (6, 5, True), (0, 0, False)]
)
async def test_a_limit_is_hit_when_reached_and_never_by_a_feature_the_plan_lacks(
    used: int, limit: int, hit: bool, pg_engine: AsyncEngine
) -> None:
    person, someone_else = await _person(), await _person()
    await _snapshot(pg_engine, person, {"used": 0, "limit": 9}, {"used": used, "limit": limit})
    await _snapshot(pg_engine, someone_else, {"used": 9, "limit": 9})
    assert (await summaries.usage_of(person, LEFT)).hit_limit is hit


async def test_each_answer_is_counted_over_everyone_who_gives_it() -> None:
    before = await summaries.accounts_sharing(
        profession="founder", region="europe", heard_from=HeardFrom.PODCAST
    )
    await _person(timezone="Europe/Paris", profession="Founder", heard_from="podcast")
    await _person(timezone="Europe/Berlin", profession="founder")
    await _person(timezone="Europe/London")
    await _person(timezone="America/New_York", profession="student", heard_from="podcast")

    after = await summaries.accounts_sharing(
        profession="founder", region="europe", heard_from=HeardFrom.PODCAST
    )

    assert after == SharedAnswers(
        profession=before.profession + 2,
        region=before.region + 3,
        heard_from=before.heard_from + 2,
    )
