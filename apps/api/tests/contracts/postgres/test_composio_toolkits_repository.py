"""ComposioToolkitsRepository on real Postgres: one shared definition per slug."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.composio_toolkits import ComposioToolkitsRepository
from app.db.repositories.errors import RepositoryError
from app.db.repositories.users import user_repository
from app.models.composio_toolkit_models import ComposioToolkitDoc
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

repo = ComposioToolkitsRepository()


def _doc(slug: str, auth_config_id: str, created_by: str) -> ComposioToolkitDoc:
    return ComposioToolkitDoc(
        slug=slug,
        name=slug.title(),
        description=f"{slug} toolkit",
        auth_scheme="OAUTH2",
        auth_config_id=auth_config_id,
        created_by=created_by,
        created_at=datetime.now(UTC),
    )


async def _rows(engine: AsyncEngine) -> int:
    async with engine.connect() as connection:
        counted = await connection.execute(text("SELECT count(*) FROM composio_toolkits"))
        return int(counted.scalar_one())


async def test_the_first_insert_creates_and_the_second_returns_the_winner(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    first_adder, second_adder = await make_user(new_object_id()), await make_user(new_object_id())

    first = await repo.insert_if_absent(_doc("attio", "ac_first", first_adder))
    second = await repo.insert_if_absent(_doc("attio", "ac_second", second_adder))

    assert (first.created, second.created) == (True, False)
    assert (second.doc.auth_config_id, second.doc.created_by) == ("ac_first", first_adder)
    assert await _rows(pg_engine) == 1


async def test_concurrent_adders_converge_on_one_definition(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    adders = [await make_user(new_object_id()) for _ in range(8)]

    outcomes = await asyncio.gather(
        *(repo.insert_if_absent(_doc("attio", f"ac_{n}", user)) for n, user in enumerate(adders))
    )

    assert sum(o.created for o in outcomes) == 1
    assert len({o.doc.auth_config_id for o in outcomes}) == 1
    assert await _rows(pg_engine) == 1


async def test_list_get_and_delete_round_trip_by_slug(make_user: MakeUser) -> None:
    adder = await make_user(new_object_id())
    await repo.insert_if_absent(_doc("zoho", "ac_z", adder))
    await repo.insert_if_absent(_doc("attio", "ac_a", adder))

    assert [d.slug for d in await repo.list_all()] == ["attio", "zoho"]
    stored = await repo.get("attio")
    assert stored is not None and stored.auth_config_id == "ac_a"
    assert await repo.delete("attio") is True
    assert await repo.get("attio") is None
    assert await repo.delete("attio") is False


async def test_a_definition_outlives_the_user_who_added_it(make_user: MakeUser) -> None:
    adder = await make_user(new_object_id())
    await repo.insert_if_absent(_doc("attio", "ac_a", adder))

    assert await user_repository.delete(adder) is True

    stored = await repo.get("attio")
    assert stored is not None
    assert (stored.auth_config_id, stored.created_by) == ("ac_a", None)


async def test_a_refused_insert_whose_winner_is_gone_is_an_error(
    make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    adder = await make_user(new_object_id())
    await repo.insert_if_absent(_doc("attio", "ac_a", adder))
    monkeypatch.setattr(repo, "get", AsyncMock(return_value=None))

    with pytest.raises(RepositoryError, match="attio refused the insert but holds no row"):
        await repo.insert_if_absent(_doc("attio", "ac_b", adder))
