"""Two creators publishing the same integration name at once end up on two different marketplace slugs."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.integrations import IntegrationsRepository
from app.models.integration_models import Integration
from app.models.mcp_config import MCPConfig
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

repo = IntegrationsRepository()


def _custom(integration_id: str, created_by: str) -> Integration:
    return Integration.model_validate(
        {
            "integration_id": integration_id,
            "name": "Same Name",
            "description": "desc",
            "category": "custom",
            "managed_by": "mcp",
            "source": "custom",
            "created_by": created_by,
            "mcp_config": MCPConfig(server_url="https://mcp.example.com", requires_auth=False),
        }
    )


@pytest.mark.regression
async def test_concurrent_publishes_of_one_name_get_distinct_slugs(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    creators = [await make_user(new_object_id()) for _ in range(2)]
    ids = ["race-a", "race-b"]
    for integration_id, creator in zip(ids, creators, strict=True):
        await repo.create(_custom(integration_id, creator))

    await asyncio.gather(
        *(
            repo.publish(
                integration_id,
                created_by=creator,
                category="dev",
                name="Same Name",
                content=None,
                clone_count=0,
            )
            for integration_id, creator in zip(ids, creators, strict=True)
        )
    )

    async with pg_engine.connect() as connection:
        slugs = (
            (await connection.execute(text("SELECT slug FROM integrations WHERE is_public")))
            .scalars()
            .all()
        )
    assert len(slugs) == 2
    assert len(set(slugs)) == 2
