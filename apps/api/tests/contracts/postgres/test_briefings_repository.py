"""BriefingsRepository on real Postgres: one brief per user, date and kind, its delivery plan as columns."""

from __future__ import annotations

import datetime as dt
from datetime import UTC, datetime, timedelta
import hashlib
import re

import pytest
from sqlalchemy import ARRAY, Text, cast, select, update
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.briefing_factories import make_briefing_payload
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import local_timezone

from app.constants.briefing import BriefChannel, BriefForm, BriefingBag, BriefingKind
from app.constants.notifications import DeliveryChannelType, NotificationChannel, NotificationKind
from app.db.repositories.briefings import BriefingsRepository
from app.db.repositories.errors import AlreadyExistsError
from app.db.tables.briefings import BriefingRow
from app.models.brief_document_models import (
    BriefCardRecord,
    BriefDelivery,
    BriefingModel,
    BriefSettlement,
    DeliveryStep,
    EditionRender,
)
from app.models.brief_item_models import ItemState
from app.models.brief_payload_models import BriefingItem, BriefingPayload, BriefingSection
from app.models.briefing_state_models import BagDraw, ShuffleBag
from app.models.scout_models import Sighting

_EDITION = EditionRender(key="edition-key")
_PLAN = BriefDelivery(push=True, notification_kind=NotificationKind.BRIEFING_DAILY, held_ids=["h1"])
_FRESH = timedelta(minutes=1)


def _is_now(stamp: datetime | None) -> bool:
    return stamp is not None and abs(datetime.now(UTC) - stamp) < _FRESH


async def _upsert(
    repo: BriefingsRepository,
    user_id: str,
    date: dt.date,
    kind: BriefingKind,
    payload: BriefingPayload,
    *,
    edition: EditionRender | None,
) -> BriefingModel:
    """Store the brief the way store_brief does: under the id briefing_id_for gives.

    Every edition image has a key of its own (UNIQUE), so the shared _EDITION gets the brief's.
    """
    if edition == _EDITION:
        edition = EditionRender(key=_edition_key(user_id, date, kind))
    return await repo.upsert_briefing(
        BriefingModel(
            id=await repo.briefing_id_for(user_id, date, kind),
            user_id=user_id,
            date=date,
            kind=kind,
            payload=payload,
            edition=edition,
            delivery=_PLAN,
        )
    )


def _edition_key(user_id: str, date: dt.date, kind: BriefingKind) -> str:
    return f"edition-{user_id}-{date}-{kind}"


async def _delivered(
    repo: BriefingsRepository,
    user_id: str,
    date: dt.date,
    kind: BriefingKind,
    payload: BriefingPayload,
    *,
    edition: EditionRender | None,
) -> BriefingModel:
    """Store the brief, then deliver it in-app."""
    stored = await _upsert(repo, user_id, date, kind, payload, edition=edition)
    await _deliver(repo, user_id, date, kind, [NotificationChannel.INAPP])
    return stored


async def _deliver(
    repo: BriefingsRepository,
    user_id: str,
    date: dt.date,
    kind: BriefingKind,
    channels: list[DeliveryChannelType],
) -> None:
    """Record the brief's notification as reaching channels, then complete its delivery."""
    brief = await repo.find_for_date(user_id, date, kind)
    assert brief is not None
    await repo.record_step(user_id, brief.id, DeliveryStep.NOTIFICATION, channels)
    await repo.complete_delivery(user_id, brief.id)


def _user(name: str) -> str:
    """Return the users-row id a test's named user is stored under."""
    return hashlib.sha256(name.encode()).hexdigest()[:24]


_USERS = (
    "u-plan",
    "attacker",
    "other-user",
    "owner",
    "u-backfilled",
    "u-before",
    "u-before-any",
    "u-before-date-first",
    "u-before-latest",
    "u-card",
    "u-channels",
    "u-complete",
    "u-delivered",
    "u-distinct",
    "u-fold",
    "u-has-daily",
    "u-id",
    "u-image",
    "u-link",
    "u-mint",
    "u-old",
    "u-opened",
    "u-owner",
    "u-paged",
    "u-preserve",
    "u-quiet",
    "u-race",
    "u-recent",
    "u-recent-kind",
    "u-replan",
    "u-stamped",
    "u-stamped-order",
    "u-undelivered",
    "u-upsert",
    "u-weekly-first",
)


@pytest.fixture
async def repo(make_user: MakeUser) -> BriefingsRepository:
    for name in _USERS:
        await make_user(_user(name))
    return BriefingsRepository()


async def _backdate(engine: AsyncEngine, briefing_id: str, created_at: datetime) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            update(BriefingRow).where(BriefingRow.id == briefing_id).values(created_at=created_at)
        )


class TestBriefingsCore:
    async def test_upsert_then_get_roundtrips(self, repo):
        created = await _upsert(
            repo,
            _user("owner"),
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        fetched = await repo.get(created.id, user_id=_user("owner"))
        assert fetched == created

    async def test_get_is_scoped_to_user(self, repo):
        created = await _upsert(
            repo,
            _user("owner"),
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        assert await repo.get(created.id, user_id=_user("attacker")) is None
        assert await repo.get(created.id, user_id=_user("owner")) is not None

    async def test_delete(self, repo):
        created = await _upsert(
            repo,
            _user("owner"),
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        assert await repo.delete(created.id, user_id=_user("owner")) is True
        assert await repo.get(created.id, user_id=_user("owner")) is None


class TestBriefingsUpsert:
    async def test_upsert_records_the_stored_edition_and_finds_its_owner_by_its_key(self, repo):
        stored = await _upsert(
            repo,
            _user("u-image"),
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        fetched = await repo.get(stored.id, user_id=_user("u-image"))
        key = _edition_key(_user("u-image"), dt.date(2026, 8, 6), BriefingKind.DAILY)
        assert fetched is not None and fetched.edition == EditionRender(key=key)
        assert await repo.owner_of_edition(key) == _user("u-image")
        assert await repo.owner_of_edition("another-key") is None

    async def test_the_edition_key_is_a_column_no_two_briefs_share(self, repo, pg_engine):
        stored = await _upsert(
            repo,
            _user("u-image"),
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        key = _edition_key(_user("u-image"), dt.date(2026, 8, 6), BriefingKind.DAILY)
        async with pg_engine.connect() as connection:
            stored_key = await connection.scalar(
                select(BriefingRow.edition_key).where(BriefingRow.id == stored.id)
            )
        assert stored_key == key
        with pytest.raises(AlreadyExistsError):
            await repo.upsert_briefing(
                BriefingModel(
                    user_id=_user("u-image"),
                    date=dt.date(2026, 8, 7),
                    payload=make_briefing_payload(),
                    edition=EditionRender(key=key),
                    delivery=_PLAN,
                )
            )

    async def test_upsert_records_the_link_its_edition_encodes(self, repo):
        link = "https://heygaia.link/abcdefghijk"
        stored = await repo.upsert_briefing(
            BriefingModel(
                user_id=_user("u-link"),
                date=dt.date(2026, 8, 6),
                payload=make_briefing_payload(),
                link=link,
                edition=_EDITION,
                delivery=_PLAN,
            )
        )
        fetched = await repo.get(stored.id, user_id=_user("u-link"))
        assert fetched is not None and (stored.link, fetched.link) == (link, link)

    async def test_upsert_records_where_the_edition_folds_and_where_its_paper_sits(self, repo):
        edition = EditionRender(key="fold-key", fold=0.4, paper=[0.1, 0.2, 0.9, 0.8])
        stored = await _upsert(
            repo,
            _user("u-fold"),
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=edition,
        )

        fetched = await repo.get(stored.id, user_id=_user("u-fold"))

        assert fetched is not None
        assert fetched.edition == edition

    async def test_a_new_brief_is_minted_unopened_undelivered_and_stamped_now(
        self, repo, pg_engine
    ):
        with local_timezone("Asia/Kolkata"):
            stored = await _upsert(
                repo,
                _user("u-mint"),
                dt.date(2026, 8, 6),
                BriefingKind.DAILY,
                make_briefing_payload(),
                edition=_EDITION,
            )

        assert re.fullmatch(r"brief_[0-9a-f]{12}", stored.id)
        assert _is_now(stored.created_at)
        fetched = await repo.get(stored.id, user_id=_user("u-mint"))
        assert fetched is not None
        assert (fetched.delivered_channels, fetched.opened_at) == ([], None)

    async def test_upsert_creates_then_updates_payload_in_place(self, repo, pg_engine):
        user_id = _user("u-upsert")
        first = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        assert first.payload.headline == make_briefing_payload().headline
        second = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(headline="Busy day"),
            edition=_EDITION,
        )
        assert second.id == first.id  # same doc, not a duplicate
        assert second.payload.headline == "Busy day"
        assert len(await repo.list_for_user(user_id)) == 1

    async def test_upsert_preserves_opened_at_across_rerun(self, repo):
        user_id = _user("u-preserve")
        briefing = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        assert briefing.opened_at is None
        opened = await repo.mark_opened(user_id, briefing.id)
        assert opened is not None and opened.opened_at is not None

        rerun = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(headline="rerun"),
            edition=_EDITION,
        )
        assert rerun.opened_at == opened.opened_at  # untouched by the rerun
        assert rerun.payload.headline == "rerun"

    async def test_a_rerun_is_given_the_id_the_brief_already_has(self, repo):
        stored = await _upsert(
            repo,
            _user("u-id"),
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )

        assert (
            await repo.briefing_id_for(_user("u-id"), dt.date(2026, 8, 6), BriefingKind.DAILY)
            == stored.id
        )
        assert (
            await repo.briefing_id_for(_user("u-id"), dt.date(2026, 8, 7), BriefingKind.DAILY)
            != stored.id
        )

    async def test_a_brief_stored_first_under_another_id_refuses_the_late_upsert(
        self, repo, pg_engine
    ):
        """The late run's edition encodes its own id's link, so it must not overwrite the stored brief."""
        stored = await _upsert(
            repo,
            _user("u-race"),
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )

        with pytest.raises(AlreadyExistsError):
            await repo.upsert_briefing(
                stored.model_copy(
                    update={
                        "id": "brief_000000000000",
                        "payload": make_briefing_payload(headline="late"),
                    }
                )
            )
        assert await repo.get(stored.id, user_id=_user("u-race")) == stored

    async def test_upsert_distinguishes_by_date_and_kind(self, repo, pg_engine):
        user_id = _user("u-distinct")
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 7),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.WEEKLY,
            make_briefing_payload(mood="weekly"),
            edition=_EDITION,
        )
        assert len(await repo.list_for_user(user_id)) == 3


class TestBriefingsReads:
    async def test_get_before_date_excludes_same_day_and_orders_lexically(self, repo):
        user_id = _user("u-before")
        earlier = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 4),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 5),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        result = await repo.get_before_date(
            user_id, kind=BriefingKind.DAILY, before_date=dt.date(2026, 8, 5)
        )
        assert result is not None and result.id == earlier.id

    async def test_get_before_date_returns_the_latest_earlier_brief_of_that_kind(self, repo):
        user_id = _user("u-before-latest")
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 3),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        latest = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 4),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 4),
            BriefingKind.WEEKLY,
            make_briefing_payload(mood="weekly"),
            edition=_EDITION,
        )

        result = await repo.get_before_date(
            user_id, kind=BriefingKind.DAILY, before_date=dt.date(2026, 8, 6)
        )

        assert result is not None and result.id == latest.id
        assert (
            await repo.get_before_date(
                user_id, kind=BriefingKind.DAILY, before_date=dt.date(2026, 8, 3)
            )
            is None
        )

    async def test_get_before_date_of_any_kind_returns_the_newest_made(self, repo):
        user_id = _user("u-before-any")
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 3),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 4),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        digest = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 4),
            BriefingKind.WEEKLY,
            make_briefing_payload(mood="weekly"),
            edition=_EDITION,
        )

        result = await repo.get_before_date(user_id, kind=None, before_date=dt.date(2026, 8, 5))

        assert result is not None and result.id == digest.id
        assert (
            await repo.get_before_date(user_id, kind=None, before_date=dt.date(2026, 8, 3)) is None
        )

    async def test_get_before_date_orders_by_date_before_when_each_was_made(self, repo):
        """A brief re-run for an earlier date is made later, and is still not the latest."""
        user_id = _user("u-before-date-first")
        later_date = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 4),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 2),
            BriefingKind.WEEKLY,
            make_briefing_payload(),
            edition=_EDITION,
        )

        result = await repo.get_before_date(user_id, kind=None, before_date=dt.date(2026, 8, 5))

        assert result is not None and result.id == later_date.id

    async def test_list_recent_reads_only_briefs_whose_delivery_completed(self, repo):
        """A brief stored but never delivered, or delivered part-way, is not one the user received."""
        user_id = _user("u-undelivered")
        delivered = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 5),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        await _deliver(
            repo, user_id, dt.date(2026, 8, 5), BriefingKind.DAILY, [NotificationChannel.INAPP]
        )
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        part_way = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 7),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        await repo.record_step(
            user_id, part_way.id, DeliveryStep.NOTIFICATION, [NotificationChannel.INAPP]
        )

        assert [b.id for b in await repo.list_recent(user_id, limit=10)] == [delivered.id]

    async def test_list_recent_is_newest_first_and_scoped(self, repo):
        user_id = _user("u-recent")
        await _delivered(
            repo,
            user_id,
            dt.date(2026, 8, 5),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        newest = await _delivered(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        await _delivered(
            repo,
            _user("other-user"),
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        recent = await repo.list_recent(user_id, limit=10)
        assert [b.user_id for b in recent] == [user_id, user_id]
        assert recent[0].id == newest.id

    async def test_the_archive_lists_editions_and_leaves_quiet_notes_out(self, repo):
        """A quiet day's note has no edition to show: the archive is editions only."""
        user_id = _user("u-quiet")
        edition = await _delivered(
            repo,
            user_id,
            dt.date(2026, 8, 5),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        note = await _delivered(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(form=BriefForm.QUIET_NOTE),
            edition=None,
        )

        assert [b.id for b in await repo.list_recent(user_id, limit=10, editions_only=True)] == [
            edition.id
        ]
        assert [b.id for b in await repo.list_cards(user_id, limit=10)] == [edition.id]
        assert [b.id for b in await repo.list_recent(user_id, limit=10)] == [note.id, edition.id]
        assert note.edition is None

    async def test_a_card_reads_the_fields_it_shows_off_the_stored_brief(self, repo):
        """The projection carries every field a card is built from, so it folds as the whole brief does."""
        user_id = _user("u-card")
        section = BriefingSection(
            numeral="I",
            title="Needs you",
            items=[BriefingItem(text="Sign", action="approve", kind=ItemState.YOU)],
        )
        stored = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(template_family="postal", stamp_city="tokyo", sections=[section]),
            edition=EditionRender(key="k", fold=0.3, paper=[0.1, 0.1, 0.9, 0.9]),
        )
        whole = BriefCardRecord.model_validate(stored, from_attributes=True)

        assert await repo.list_cards(user_id, limit=10) == [whole]
        assert await repo.get_card(stored.id, user_id=user_id) == whole
        assert await repo.get_card(stored.id, user_id=_user("attacker")) is None

    async def test_list_recent_orders_by_brief_date_not_write_time(self, repo, pg_engine):
        """A backfilled brief is written after newer days but still lists by its own date."""
        user_id = _user("u-backfilled")
        later_day = await _delivered(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        earlier_day = await _delivered(
            repo,
            user_id,
            dt.date(2026, 8, 5),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        weekly_same_day = await _delivered(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.WEEKLY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        for hour, brief in enumerate([weekly_same_day, later_day, earlier_day]):
            await _backdate(pg_engine, brief.id, datetime(2026, 8, 7, hour, tzinfo=UTC))

        recent = await repo.list_recent(user_id, limit=10)

        assert [b.id for b in recent] == [weekly_same_day.id, later_day.id, earlier_day.id]

    async def test_list_cards_before_a_brief_continues_the_listing_after_it(self, repo):
        """The archive's next page starts right after the last brief of the one before it."""
        user_id = _user("u-paged")
        older = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 5),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        same_day = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        weekly = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.WEEKLY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        newest = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 7),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        await _upsert(
            repo,
            _user("other-user"),
            dt.date(2026, 8, 4),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )

        first = await repo.list_cards(user_id, limit=2)
        second = await repo.list_cards(user_id, limit=2, before=first[-1])
        last = await repo.list_cards(user_id, limit=2, before=second[-1])

        assert [b.id for b in first] == [newest.id, weekly.id]
        assert [b.id for b in second] == [same_day.id, older.id]
        assert last == []

    async def test_list_cards_puts_a_weekly_ahead_of_the_daily_on_its_day_whichever_was_stored_first(
        self, repo
    ):
        user_id = _user("u-weekly-first")
        stored: dict[tuple[dt.date, BriefingKind], str] = {}
        for date, kinds in [
            (dt.date(2026, 8, 6), (BriefingKind.DAILY, BriefingKind.WEEKLY)),
            (dt.date(2026, 8, 5), (BriefingKind.WEEKLY, BriefingKind.DAILY)),
        ]:
            for kind in kinds:
                brief = await _upsert(
                    repo, user_id, date, kind, make_briefing_payload(), edition=_EDITION
                )
                stored[(date, kind)] = brief.id

        cards = await repo.list_cards(user_id, limit=10)

        assert [c.id for c in cards] == [
            stored[(dt.date(2026, 8, 6), BriefingKind.WEEKLY)],
            stored[(dt.date(2026, 8, 6), BriefingKind.DAILY)],
            stored[(dt.date(2026, 8, 5), BriefingKind.WEEKLY)],
            stored[(dt.date(2026, 8, 5), BriefingKind.DAILY)],
        ]

    async def test_list_stamped_orders_its_cities_by_the_day_each_arrived_not_by_city(self, repo):
        user_id = _user("u-stamped-order")
        # DISTINCT ON emits by city; with 20 cities a match with arrival order by chance is ~1/20!.
        arrived = [
            "oslo",
            "accra",
            "zurich",
            "dakar",
            "lima",
            "kyiv",
            "hanoi",
            "bern",
            "quito",
            "riga",
            "cairo",
            "tunis",
            "minsk",
            "doha",
            "baku",
            "sofia",
            "lagos",
            "perth",
            "vigo",
            "nice",
        ]
        for day, city in reversed(list(zip(range(1, 21), arrived, strict=True))):
            date = dt.date(2026, 8, day)
            await _upsert(
                repo,
                user_id,
                date,
                BriefingKind.DAILY,
                make_briefing_payload(stamp_city=city),
                edition=_EDITION,
            )
            await _deliver(repo, user_id, date, BriefingKind.DAILY, [NotificationChannel.INAPP])

        stamped = await repo.list_stamped(user_id)

        assert [s.payload.stamp_city for s in stamped] == arrived

    async def test_list_stamped_reads_each_citys_first_delivered_brief_of_the_users_oldest_first(
        self, repo
    ):
        user_id = _user("u-stamped")
        later = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 7),
            BriefingKind.DAILY,
            make_briefing_payload(stamp_city="lima"),
            edition=_EDITION,
        )
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        # Tokyo again, after it first arrived: the city counts once, on its first day.
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 9),
            BriefingKind.DAILY,
            make_briefing_payload(stamp_city="tokyo"),
            edition=_EDITION,
        )
        earlier = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 5),
            BriefingKind.DAILY,
            make_briefing_payload(stamp_city="tokyo"),
            edition=_EDITION,
        )
        await _upsert(
            repo,
            _user("other-user"),
            dt.date(2026, 8, 4),
            BriefingKind.DAILY,
            make_briefing_payload(stamp_city="paris"),
            edition=_EDITION,
        )
        # Stamped but delivered nowhere: the user never received this city.
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 8),
            BriefingKind.DAILY,
            make_briefing_payload(stamp_city="oslo"),
            edition=_EDITION,
        )
        for owner, date in [
            (user_id, dt.date(2026, 8, 5)),
            (user_id, dt.date(2026, 8, 6)),
            (user_id, dt.date(2026, 8, 7)),
            (user_id, dt.date(2026, 8, 9)),
            (_user("other-user"), dt.date(2026, 8, 4)),
        ]:
            await _deliver(repo, owner, date, BriefingKind.DAILY, [NotificationChannel.INAPP])

        stamped = await repo.list_stamped(user_id)

        assert [b.id for b in stamped] == [earlier.id, later.id]

    async def test_list_recent_honours_the_limit_and_the_kind(self, repo, pg_engine):
        user_id = _user("u-recent-kind")
        oldest = await _delivered(
            repo,
            user_id,
            dt.date(2026, 8, 5),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        newest_daily = await _delivered(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        weekly = await _delivered(
            repo,
            user_id,
            dt.date(2026, 8, 7),
            BriefingKind.WEEKLY,
            make_briefing_payload(mood="weekly"),
            edition=_EDITION,
        )
        # Writes inside one millisecond tie on created_at; pin a strict order.
        for hour, brief in enumerate([oldest, newest_daily, weekly]):
            await _backdate(pg_engine, brief.id, datetime(2026, 8, 7, hour, tzinfo=UTC))

        assert [b.id for b in await repo.list_recent(user_id, limit=1)] == [weekly.id]
        dailies = await repo.list_recent(user_id, limit=1, kind=BriefingKind.DAILY)
        assert [b.id for b in dailies] == [newest_daily.id]

    async def test_has_daily_briefing(self, repo):
        user_id = _user("u-has-daily")
        assert await repo.has_daily_briefing(user_id) is False
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.WEEKLY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        assert await repo.has_daily_briefing(user_id) is False  # weekly doesn't count
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        assert await repo.has_daily_briefing(user_id) is True

    async def test_was_delivered_needs_its_delivery_completed_on_that_date_and_kind(self, repo):
        user_id = _user("u-delivered")
        assert await repo.was_delivered(user_id, dt.date(2026, 8, 6), BriefingKind.DAILY) is False
        stored = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        # Stored, then delivered part-way: a retry still finishes it.
        assert await repo.was_delivered(user_id, dt.date(2026, 8, 6), BriefingKind.DAILY) is False
        await repo.record_step(
            user_id, stored.id, DeliveryStep.NOTIFICATION, [NotificationChannel.INAPP]
        )
        assert await repo.was_delivered(user_id, dt.date(2026, 8, 6), BriefingKind.DAILY) is False

        await repo.complete_delivery(user_id, stored.id)

        assert await repo.was_delivered(user_id, dt.date(2026, 8, 6), BriefingKind.DAILY) is True
        assert await repo.was_delivered(user_id, dt.date(2026, 8, 7), BriefingKind.DAILY) is False
        assert await repo.was_delivered(user_id, dt.date(2026, 8, 6), BriefingKind.WEEKLY) is False


class TestBriefingsMarkOpened:
    async def test_mark_opened_is_idempotent(self, repo):
        user_id = _user("u-opened")
        briefing = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        with local_timezone("Asia/Kolkata"):
            first = await repo.mark_opened(user_id, briefing.id)
        assert first is not None and _is_now(first.opened_at)
        second = await repo.mark_opened(user_id, briefing.id)
        assert second is None  # already opened — no flip, no overwrite

    async def test_mark_opened_missing_or_wrong_user_returns_none(self, repo):
        user_id = _user("u-owner")
        briefing = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        assert await repo.mark_opened(_user("attacker"), briefing.id) is None
        assert await repo.mark_opened(user_id, "brief_missing") is None


class TestBriefingsRetention:
    async def test_expired_briefs_are_listed_oldest_first_up_to_the_limit(self, repo, pg_engine):
        now = datetime.now(UTC)
        ages = {
            dt.date(2026, 8, 1): 3,
            dt.date(2026, 8, 2): 5,
            dt.date(2026, 8, 3): 4,
            dt.date(2026, 8, 4): 0,
        }
        ids: dict[dt.date, str] = {}
        for date, days in ages.items():
            stored = await _upsert(
                repo,
                _user("u-old"),
                date,
                BriefingKind.DAILY,
                make_briefing_payload(),
                edition=_EDITION,
            )
            await _backdate(pg_engine, stored.id, now - timedelta(days=days))
            ids[date] = stored.id

        expired = await repo.list_expired(now - timedelta(days=1), limit=2)

        assert [(b.id, b.user_id, b.edition_key) for b in expired] == [
            (ids[d], _user("u-old"), _edition_key(_user("u-old"), d, BriefingKind.DAILY))
            for d in (dt.date(2026, 8, 2), dt.date(2026, 8, 3))
        ]


class TestBriefingsDeliverySteps:
    async def test_each_step_and_each_channel_it_reached_is_recorded_once(self, repo):
        user_id = _user("u-channels")
        stored = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        await repo.record_step(user_id, stored.id, DeliveryStep.NOTIFICATION, ["inapp", "email"])
        await repo.record_step(user_id, stored.id, DeliveryStep.CHAT, ["telegram"])
        await repo.record_step(user_id, stored.id, DeliveryStep.CHAT, ["telegram"])
        await repo.record_step(
            _user("attacker"), stored.id, DeliveryStep.CONVERSATION, [NotificationChannel.INAPP]
        )

        fetched = await repo.get(stored.id, user_id=user_id)

        assert fetched is not None and fetched.delivery is not None
        assert fetched.delivered_channels == ["inapp", "email", "telegram"]
        assert fetched.delivery.done == [DeliveryStep.NOTIFICATION, DeliveryStep.CHAT]
        assert (fetched.delivery.held_ids, fetched.delivery.completed_at) == (["h1"], None)

    async def test_completing_delivery_stamps_the_utc_instant_whatever_the_local_zone(self, repo):
        user_id = _user("u-complete")
        stored = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=None,
        )

        with local_timezone("Asia/Kolkata"):
            await repo.complete_delivery(user_id, stored.id)

        fetched = await repo.get(stored.id, user_id=user_id)
        assert fetched is not None and fetched.delivery is not None
        assert _is_now(fetched.delivery.completed_at)

    async def test_a_rerun_before_any_step_replans_its_delivery(self, repo):
        stored = await _upsert(
            repo,
            _user("u-replan"),
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        replanned = await repo.upsert_briefing(
            stored.model_copy(update={"delivery": _PLAN.model_copy(update={"held_ids": ["h2"]})})
        )

        assert replanned.delivery is not None and replanned.delivery.held_ids == ["h2"]


_WHOLE_PLAN = BriefDelivery(
    push=False,
    channels=[BriefChannel.EMAIL],
    notification_kind=NotificationKind.BRIEFING_WEEKLY,
    held_ids=["h1", "h2"],
    draws=[
        BagDraw(
            bag=BriefingBag.STAMP_CITY,
            member="oslo",
            next_state=ShuffleBag(order=["oslo", "lima"], index=1),
        )
    ],
    shown=[Sighting("linear", "LIN-1", "Todo"), Sighting(None, "t1", None)],
    settlement=BriefSettlement(asked_goal=True, winds_down=True),
    done=[DeliveryStep.CHAT],
    completed_at=datetime(2026, 8, 6, 7, tzinfo=UTC),
)


class TestTheDeliveryPlanColumns:
    async def test_every_member_of_a_plan_reads_back(self, repo):
        stored = await _upsert(
            repo,
            _user("u-plan"),
            dt.date(2026, 8, 6),
            BriefingKind.WEEKLY,
            make_briefing_payload(),
            edition=None,
        )
        replanned = await repo.upsert_briefing(stored.model_copy(update={"delivery": _WHOLE_PLAN}))

        assert replanned.delivery == _WHOLE_PLAN
        assert await repo.get(stored.id, user_id=_user("u-plan")) == replanned

    async def test_a_brief_with_no_plan_reads_none_and_is_never_delivered(self, repo, pg_engine):
        stored = await repo.upsert_briefing(
            BriefingModel(
                user_id=_user("u-plan"), date=dt.date(2026, 8, 6), payload=make_briefing_payload()
            )
        )

        assert stored.delivery is None
        async with pg_engine.connect() as connection:
            draws_unset = await connection.scalar(
                select(BriefingRow.delivery_draws.is_(None)).where(BriefingRow.id == stored.id)
            )
        assert draws_unset is True
        assert (
            await repo.was_delivered(_user("u-plan"), dt.date(2026, 8, 6), BriefingKind.DAILY)
            is False
        )

    async def test_an_id_another_brief_holds_is_refused(self, repo):
        stored = await _upsert(
            repo,
            _user("u-race"),
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )

        with pytest.raises(AlreadyExistsError):
            await repo.upsert_briefing(stored.model_copy(update={"date": dt.date(2026, 8, 7)}))
        assert await repo.get(stored.id, user_id=_user("u-race")) == stored
        assert (
            await repo.find_for_date(_user("u-race"), dt.date(2026, 8, 7), BriefingKind.DAILY)
            is None
        )


class TestEditionKeys:
    async def test_the_keys_of_a_users_editions_are_listed_once_each(self, repo):
        for date, key in [(dt.date(2026, 8, 5), "k1"), (dt.date(2026, 8, 6), "k2")]:
            await _upsert(
                repo,
                _user("u-image"),
                date,
                BriefingKind.DAILY,
                make_briefing_payload(),
                edition=EditionRender(key=key),
            )
        await _upsert(
            repo,
            _user("u-image"),
            dt.date(2026, 8, 7),
            BriefingKind.DAILY,
            make_briefing_payload(form=BriefForm.QUIET_NOTE),
            edition=None,
        )
        await _upsert(
            repo,
            _user("other-user"),
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=EditionRender(key="theirs"),
        )

        assert sorted(await repo.edition_keys_of(_user("u-image"))) == ["k1", "k2"]
        assert await repo.edition_keys_of(_user("u-card")) == []


class TestCardsOfOlderPayloads:
    async def test_an_item_stored_without_a_kind_reads_as_a_note(self, repo, pg_engine):
        section = BriefingSection(
            numeral="I", title="Needs you", items=[BriefingItem(text="Sign", action="approve")]
        )
        stored = await _upsert(
            repo,
            _user("u-card"),
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(sections=[section]),
            edition=_EDITION,
        )
        kind_path = cast(["sections", "0", "items", "0", "kind"], ARRAY(Text))
        async with pg_engine.begin() as connection:
            await connection.execute(
                update(BriefingRow)
                .where(BriefingRow.id == stored.id)
                .values(payload=BriefingRow.payload.op("#-")(kind_path))
            )

        card = await repo.get_card(stored.id, user_id=_user("u-card"))

        assert card is not None
        assert [[item.kind for item in s.items] for s in card.payload.sections] == [
            [ItemState.NOTE]
        ]


class TestBriefsBelongToTheirUser:
    async def test_another_users_brief_is_not_the_one_before_a_date(self, repo):
        await _upsert(
            repo,
            _user("other-user"),
            dt.date(2026, 8, 1),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )

        assert (
            await repo.get_before_date(
                _user("u-before"), kind=None, before_date=dt.date(2026, 8, 5)
            )
            is None
        )

    async def test_another_users_daily_is_not_a_first_briefing_gate_pass(self, repo):
        await _upsert(
            repo,
            _user("other-user"),
            dt.date(2026, 8, 1),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )

        assert await repo.has_daily_briefing(_user("u-has-daily")) is False

    async def test_a_card_is_the_brief_asked_for_not_the_newest(self, repo):
        user_id = _user("u-card")
        older = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 5),
            BriefingKind.DAILY,
            make_briefing_payload(headline="Older"),
            edition=_EDITION,
        )
        await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(headline="Newer"),
            edition=_EDITION,
        )

        card = await repo.get_card(older.id, user_id=user_id)

        assert card is not None
        assert (card.id, card.payload.headline) == (older.id, "Older")


class TestRetentionAndStampEdges:
    async def test_a_brief_made_at_the_cutoff_is_not_yet_expired(self, repo, pg_engine):
        cutoff = datetime(2026, 5, 1, tzinfo=UTC)
        stored = await _upsert(
            repo,
            _user("u-old"),
            dt.date(2026, 8, 1),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        await _backdate(pg_engine, stored.id, cutoff)

        assert await repo.list_expired(cutoff, limit=10) == []
        assert [b.id for b in await repo.list_expired(cutoff + timedelta(seconds=1), 10)] == [
            stored.id
        ]

    async def test_a_city_first_arrives_with_the_brief_made_first_that_day(self, repo, pg_engine):
        user_id = _user("u-stamped")
        date = dt.date(2026, 8, 5)
        made_second = await _upsert(
            repo,
            user_id,
            date,
            BriefingKind.DAILY,
            make_briefing_payload(stamp_city="tokyo"),
            edition=_EDITION,
        )
        made_first = await _upsert(
            repo,
            user_id,
            date,
            BriefingKind.WEEKLY,
            make_briefing_payload(stamp_city="tokyo"),
            edition=_EDITION,
        )
        now = datetime.now(UTC)
        await _backdate(pg_engine, made_second.id, now)
        await _backdate(pg_engine, made_first.id, now - timedelta(hours=1))
        for kind in (BriefingKind.DAILY, BriefingKind.WEEKLY):
            await _deliver(repo, user_id, date, kind, [NotificationChannel.INAPP])

        assert [b.id for b in await repo.list_stamped(user_id)] == [made_first.id]


class TestCardsCarryEverySectionAndItem:
    async def test_item_states_keep_their_order_and_an_empty_section_is_an_empty_list(self, repo):
        user_id = _user("u-card")
        sections = [
            BriefingSection(
                numeral="I",
                title="Needs you",
                items=[
                    BriefingItem(text="Sign", action="approve", kind=ItemState.YOU),
                    BriefingItem(text="Sent", action="read", kind=ItemState.GAIA),
                    BriefingItem(text="Missed", action="read", kind=ItemState.FAILED),
                ],
            ),
            BriefingSection(numeral="II", title="Nothing yet", items=[]),
        ]
        stored = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(sections=sections),
            edition=_EDITION,
        )

        card = await repo.get_card(stored.id, user_id=user_id)

        assert card is not None
        assert [[item.kind for item in section.items] for section in card.payload.sections] == [
            [ItemState.YOU, ItemState.GAIA, ItemState.FAILED],
            [],
        ]

    async def test_a_brief_with_no_sections_has_an_empty_list_of_them(self, repo):
        user_id = _user("u-card")
        stored = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(sections=[]),
            edition=_EDITION,
        )

        card = await repo.get_card(stored.id, user_id=user_id)

        assert card is not None
        assert card.payload.sections == []


class TestAStoredBriefIsMintedAndGuarded:
    async def test_a_brief_arriving_with_a_history_is_stored_as_new(self, repo):
        user_id = _user("u-mint")
        carried = BriefingModel(
            user_id=user_id,
            date=dt.date(2026, 8, 6),
            payload=make_briefing_payload(),
            created_at=datetime(2020, 1, 1, tzinfo=UTC),
            delivered_channels=[NotificationChannel.INAPP],
            opened_at=datetime(2020, 1, 2, tzinfo=UTC),
        )

        with local_timezone("Asia/Kolkata"):
            stored = await repo.upsert_briefing(carried)

        assert _is_now(stored.created_at)
        assert (stored.delivered_channels, stored.opened_at) == ([], None)

    async def test_an_id_held_by_another_user_or_kind_is_refused_with_its_reason(self, repo):
        held = await _upsert(
            repo,
            _user("u-race"),
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )

        for taken in (
            held.model_copy(update={"user_id": _user("other-user")}),
            held.model_copy(update={"kind": BriefingKind.WEEKLY}),
        ):
            with pytest.raises(
                AlreadyExistsError, match=f"^briefing id {held.id} belongs to another brief$"
            ):
                await repo.upsert_briefing(taken)
        assert await repo.get(held.id, user_id=_user("u-race")) == held

    async def test_a_delivery_step_marks_only_its_own_brief(self, repo):
        user_id = _user("u-channels")
        first = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 5),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )
        second = await _upsert(
            repo,
            user_id,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=_EDITION,
        )

        await repo.record_step(
            user_id, first.id, DeliveryStep.NOTIFICATION, [NotificationChannel.INAPP]
        )

        untouched = await repo.get(second.id, user_id=user_id)
        assert untouched is not None and untouched.delivery is not None
        assert (untouched.delivery.done, untouched.delivered_channels) == ([], [])

    async def test_only_the_owner_completes_a_delivery(self, repo):
        owner = _user("u-complete")
        stored = await _upsert(
            repo,
            owner,
            dt.date(2026, 8, 6),
            BriefingKind.DAILY,
            make_briefing_payload(),
            edition=None,
        )

        await repo.complete_delivery(_user("attacker"), stored.id)

        fetched = await repo.get(stored.id, user_id=owner)
        assert fetched is not None and fetched.delivery is not None
        assert fetched.delivery.completed_at is None
