"""create_custom_integration on real Postgres: the integration and its creator's link commit together."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.integrations import IntegrationStatus
from app.db.repositories.user_integrations import user_integration_repository
from app.models.integration_models import CreateCustomIntegrationRequest
from app.services.integrations import custom_crud
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

SERVER_URL = "https://mcp.example.com/mcp"


async def _integration_rows(engine: AsyncEngine) -> int:
    async with engine.connect() as connection:
        counted = await connection.execute(text("SELECT count(*) FROM integrations"))
        return int(counted.scalar_one())


async def test_a_created_integration_is_linked_to_its_creator(make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())

    created = await custom_crud.create_custom_integration(
        user_id, CreateCustomIntegrationRequest(name="Acme", server_url=SERVER_URL)
    )

    record = await user_integration_repository.get_for_user(user_id, created.integration_id)
    assert record is not None and record.status == IntegrationStatus.CREATED


async def test_a_failed_link_leaves_no_integration(
    make_user: MakeUser, pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_id = await make_user(new_object_id())

    async def refuse(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("link refused")

    monkeypatch.setattr(custom_crud, "add_user_integration", refuse)

    with pytest.raises(RuntimeError, match="link refused"):
        await custom_crud.create_custom_integration(
            user_id, CreateCustomIntegrationRequest(name="Acme", server_url=SERVER_URL)
        )

    assert await _integration_rows(pg_engine) == 0


async def test_a_second_create_at_one_url_returns_the_first(make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())
    request = CreateCustomIntegrationRequest(name="Acme", server_url=SERVER_URL)
    first = await custom_crud.create_custom_integration(user_id, request)

    second = await custom_crud.create_custom_integration(
        user_id, CreateCustomIntegrationRequest(name="Acme again", server_url=f"{SERVER_URL}/")
    )

    assert second.integration_id == first.integration_id
