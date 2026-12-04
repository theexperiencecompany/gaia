"""Contract tests for ComposioToolkitsRepository against real Mongo: one definition per slug."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from motor.motor_asyncio import AsyncIOMotorCollection
import pytest

from app.db.repositories.composio_toolkits import ComposioToolkitsRepository
from app.models.composio_toolkit_models import ComposioToolkitDoc


@pytest.fixture
async def repo(raw_collection: AsyncIOMotorCollection) -> ComposioToolkitsRepository:
    await raw_collection.create_index("slug", unique=True)
    return ComposioToolkitsRepository()


def _doc(slug: str, auth_config_id: str, created_by: str = "u1") -> ComposioToolkitDoc:
    return ComposioToolkitDoc(
        slug=slug,
        name=slug.title(),
        description=f"{slug} toolkit",
        auth_scheme="OAUTH2",
        auth_config_id=auth_config_id,
        created_by=created_by,
        created_at=datetime.now(UTC),
    )


async def test_the_first_insert_creates_and_the_second_returns_the_winner(
    repo: ComposioToolkitsRepository, raw_collection: AsyncIOMotorCollection
) -> None:
    first = await repo.insert_if_absent(_doc("attio", "ac_first", "u1"))
    second = await repo.insert_if_absent(_doc("attio", "ac_second", "u2"))

    assert first.created is True
    assert second.created is False
    assert second.doc.auth_config_id == "ac_first"
    assert second.doc.created_by == "u1"
    assert await raw_collection.count_documents({"slug": "attio"}) == 1


async def test_concurrent_adders_converge_on_one_definition(
    repo: ComposioToolkitsRepository, raw_collection: AsyncIOMotorCollection
) -> None:
    outcomes = await asyncio.gather(
        *(repo.insert_if_absent(_doc("attio", f"ac_{n}", f"u{n}")) for n in range(8))
    )

    assert sum(o.created for o in outcomes) == 1
    assert len({o.doc.auth_config_id for o in outcomes}) == 1
    assert await raw_collection.count_documents({}) == 1


async def test_list_get_and_delete_round_trip_by_slug(repo: ComposioToolkitsRepository) -> None:
    await repo.insert_if_absent(_doc("zoho", "ac_z"))
    await repo.insert_if_absent(_doc("attio", "ac_a"))

    assert [d.slug for d in await repo.list_all()] == ["attio", "zoho"]
    stored = await repo.get("attio")
    assert stored is not None and stored.auth_config_id == "ac_a"
    assert await repo.delete("attio") is True
    assert await repo.get("attio") is None
    assert await repo.delete("attio") is False
