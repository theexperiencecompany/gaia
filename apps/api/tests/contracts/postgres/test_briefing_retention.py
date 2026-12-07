"""A brief past its year of retention is deleted with its edition image; a younger one stays.

Real seams: Postgres (the briefings table), a local-volume blob store and the edition encoders.
"""

from __future__ import annotations

import datetime as dt
from datetime import UTC, datetime, timedelta
import io
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.briefing_factories import make_briefing_payload
from tests.contracts.postgres.conftest import MakeUser
from tests.factories import make_user_id
from tests.helpers import captured_wide_event
import time_machine

from app.config.settings import settings
from app.constants.briefing import BRIEFING_RETENTION, BriefingKind
from app.constants.notifications import NotificationKind
from app.db.repositories.briefings import briefing_repository
from app.db.tables.briefings import BriefingRow
from app.models.brief_document_models import BriefDelivery, BriefingModel, EditionRender
from app.services.briefing.edition_image import store_edition
from app.workers.tasks.briefing_retention_tasks import sweep_expired_briefings

USER_ID = make_user_id()


@pytest.fixture(autouse=True)
async def _self_hosted(
    make_user: MakeUser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await make_user(USER_ID)
    monkeypatch.setattr(settings, "ENV", "selfhost")
    monkeypatch.setattr(settings, "LOCAL_FILE_STORAGE_PATH", str(tmp_path))
    monkeypatch.setattr(settings, "INSTANCE_SECRET", "s" * 48)
    monkeypatch.setattr("app.services.blob_store._is_mountpoint", lambda _p: True)


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", (40, 60), (240, 236, 228, 255)).save(out, format="PNG")
    return out.getvalue()


async def _brief(
    date: dt.date, *, with_edition: bool, age: timedelta, engine: AsyncEngine
) -> BriefingModel:
    briefing_id = await briefing_repository.briefing_id_for(USER_ID, date, BriefingKind.DAILY)
    edition = (
        EditionRender(key=await store_edition(USER_ID, briefing_id, _png()))
        if with_edition
        else None
    )
    stored = await briefing_repository.upsert_briefing(
        BriefingModel(
            id=briefing_id,
            user_id=USER_ID,
            date=date,
            kind=BriefingKind.DAILY,
            payload=make_briefing_payload(date=date),
            edition=edition,
            delivery=BriefDelivery(push=True, notification_kind=NotificationKind.BRIEFING_DAILY),
        )
    )
    async with engine.begin() as connection:
        await connection.execute(
            update(BriefingRow)
            .where(BriefingRow.id == stored.id)
            .values(created_at=datetime.now(UTC) - age)
        )
    return stored


def _images(tmp_path: Path) -> list[str]:
    owner = tmp_path / USER_ID
    return sorted(p.name for p in owner.iterdir()) if owner.exists() else []


async def test_an_expired_brief_goes_with_its_image_and_a_younger_one_stays(
    pg_engine: AsyncEngine, tmp_path: Path
) -> None:
    past = BRIEFING_RETENTION + timedelta(days=1)
    expired = await _brief(dt.date(2025, 10, 1), with_edition=True, age=past, engine=pg_engine)
    older = await _brief(dt.date(2025, 9, 30), with_edition=True, age=past, engine=pg_engine)
    note = await _brief(dt.date(2025, 10, 2), with_edition=False, age=past, engine=pg_engine)
    kept = await _brief(
        dt.date(2026, 10, 1), with_edition=True, age=timedelta(days=1), engine=pg_engine
    )
    nearly = await _brief(
        dt.date(2025, 10, 3),
        with_edition=False,
        age=BRIEFING_RETENTION - timedelta(hours=2),
        engine=pg_engine,
    )
    assert expired.edition is not None and kept.edition is not None

    async with captured_wide_event() as event:
        summary = await sweep_expired_briefings({})

    assert summary == "expired=3 images=2"
    assert event["briefing_retention"] == {"briefs_expired": 3, "edition_images_deleted": 2}
    assert await briefing_repository.get(older.id, user_id=USER_ID) is None
    assert await briefing_repository.get(expired.id, user_id=USER_ID) is None
    assert await briefing_repository.get(note.id, user_id=USER_ID) is None
    assert await briefing_repository.get(kept.id, user_id=USER_ID) is not None
    assert await briefing_repository.get(nearly.id, user_id=USER_ID) is not None
    assert _images(tmp_path) == [
        f"brief-edition-{kept.edition.key}.jpg",
        f"brief-edition-{kept.edition.key}.png",
    ]


async def test_the_cutoff_is_a_utc_instant_whatever_zone_the_worker_runs_in(
    pg_engine: AsyncEngine,
) -> None:
    with time_machine.travel(datetime(2026, 11, 19, 12, tzinfo=ZoneInfo("America/New_York"))):
        just_past = await _brief(
            dt.date(2025, 11, 18),
            with_edition=False,
            age=BRIEFING_RETENTION + timedelta(hours=1),
            engine=pg_engine,
        )

        assert await sweep_expired_briefings({}) == "expired=1 images=0"

    assert await briefing_repository.get(just_past.id, user_id=USER_ID) is None
