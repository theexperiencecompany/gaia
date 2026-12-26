"""UserMascotRepository on real Postgres: a GAIA is stored whole, and the table refuses what the API would."""

from __future__ import annotations

import pytest
from sqlalchemy import text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.mascot import (
    MascotCompanion,
    MascotEyeColour,
    MascotEyeStyle,
    MascotHeadwear,
    MascotSkin,
)
from app.db.repositories.user_mascots import UserMascotRepository
from app.db.tables.identity import UserMascotRow
from app.models.mascot_models import Mascot

OWNER = "6812f0b3c9a14e2b7d5a9401"
SOMEONE_ELSE = "6812f0b3c9a14e2b7d5a9402"

RONIN = Mascot(
    name="Momo",
    skin=MascotSkin.SAMURAI,
    eye_style=MascotEyeStyle.PIXEL,
    eye_colour=MascotEyeColour.PINK,
    headwear=MascotHeadwear.BERET,
    companion=MascotCompanion.KATANA,
)


@pytest.fixture
async def mascots(make_user: MakeUser) -> UserMascotRepository:
    for user_id in (OWNER, SOMEONE_ELSE):
        await make_user(user_id)
    return UserMascotRepository()


async def _look(mascots: UserMascotRepository, user_id: str) -> Mascot | None:
    stored = await mascots.get(user_id)
    return None if stored is None else Mascot(**stored.model_dump(include=set(Mascot.model_fields)))


async def test_a_saved_gaia_reads_back_and_belongs_to_one_user(
    mascots: UserMascotRepository,
) -> None:
    await mascots.save(OWNER, RONIN)

    assert await _look(mascots, OWNER) == RONIN
    assert await _look(mascots, SOMEONE_ELSE) is None


async def test_saving_again_clears_what_it_no_longer_wears(mascots: UserMascotRepository) -> None:
    await mascots.save(OWNER, RONIN)
    plain = Mascot(name="Momo", skin=MascotSkin.GAIA, eye_style=MascotEyeStyle.SMOOTH)

    await mascots.save(OWNER, plain)

    assert await _look(mascots, OWNER) == plain


@pytest.mark.parametrize("headwear", MascotHeadwear)
async def test_every_hat_the_app_offers_can_be_saved(
    mascots: UserMascotRepository, headwear: MascotHeadwear
) -> None:
    hatted = RONIN.model_copy(update={"headwear": headwear})

    await mascots.save(OWNER, hatted)

    assert await _look(mascots, OWNER) == hatted


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("skin", "tartan"),
        ("headwear", "aviators"),
        ("eye_style", "round"),
        ("eye_colour", "beige"),
        ("name", ""),
        ("name", " Momo"),
        ("name", "M" * 25),
    ],
)
async def test_the_table_refuses_a_look_or_name_outside_its_rules(
    mascots: UserMascotRepository, pg_engine: AsyncEngine, column: str, value: str
) -> None:
    await mascots.save(OWNER, RONIN)

    with pytest.raises(IntegrityError):
        async with pg_engine.begin() as connection:
            await connection.execute(update(UserMascotRow).values({column: value}))


async def test_deleting_the_user_deletes_their_gaia(
    mascots: UserMascotRepository, pg_engine: AsyncEngine
) -> None:
    await mascots.save(OWNER, RONIN)

    async with pg_engine.begin() as connection:
        await connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": OWNER})

    assert await mascots.get(OWNER) is None
