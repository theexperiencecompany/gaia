"""create_custom_integration on real Postgres: the integration and its creator's link commit together."""

from __future__ import annotations

from typing import Literal

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.integrations import IntegrationStatus
from app.db.redis import set_cache
from app.db.repositories.user_integrations import user_integration_repository
from app.models.integration_models import (
    CreateCustomIntegrationRequest,
    UpdateCustomIntegrationRequest,
    UserIntegration,
)
from app.services.integrations import custom_crud
from app.services.integrations.user_integrations import add_user_integration
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

SERVER_URL = "https://mcp.example.com/mcp"


async def _custom_integration_rows(engine: AsyncEngine) -> int:
    async with engine.connect() as connection:
        counted = await connection.execute(
            text("SELECT count(*) FROM integrations WHERE source = 'custom'")
        )
        return int(counted.scalar_one())


async def _publish(engine: AsyncEngine, integration_id: str) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE integrations SET is_public = true WHERE integration_id = :iid"),
            {"iid": integration_id},
        )


async def test_a_created_integration_is_linked_to_its_creator(make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())

    created = await custom_crud.create_custom_integration(
        user_id, CreateCustomIntegrationRequest(name="Acme", server_url=SERVER_URL)
    )

    record = await user_integration_repository.get_for_user(user_id, created.integration_id)
    assert record is not None and record.status == IntegrationStatus.CREATED


async def test_another_users_private_integration_cannot_be_added(
    make_user: MakeUser,
) -> None:
    creator, other = await make_user(new_object_id()), await make_user(new_object_id())
    created = await custom_crud.create_custom_integration(
        creator, CreateCustomIntegrationRequest(name="Acme", server_url=SERVER_URL)
    )

    with pytest.raises(ValueError, match="not found"):
        await add_user_integration(other, created.integration_id)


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

    assert await _custom_integration_rows(pg_engine) == 0


async def test_a_second_create_at_one_url_returns_the_first(make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())
    request = CreateCustomIntegrationRequest(name="Acme", server_url=SERVER_URL)
    first = await custom_crud.create_custom_integration(user_id, request)

    second = await custom_crud.create_custom_integration(
        user_id, CreateCustomIntegrationRequest(name="Acme again", server_url=f"{SERVER_URL}/")
    )

    assert second.integration_id == first.integration_id


async def test_a_cache_filled_before_the_create_commits_is_cleared_after_it(
    make_user: MakeUser, redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_id = await make_user(new_object_id())
    namespaces_key = f"tool_namespaces:{user_id}"

    async def link_then_a_reader_caches_the_old_set(
        user_id: str,
        integration_id: str,
        initial_status: Literal[IntegrationStatus.CREATED, IntegrationStatus.CONNECTED]
        | None = None,
    ) -> UserIntegration:
        linked = await add_user_integration(user_id, integration_id, initial_status)
        await set_cache(namespaces_key, ["pre-commit namespaces"])
        return linked

    monkeypatch.setattr(custom_crud, "add_user_integration", link_then_a_reader_caches_the_old_set)

    await custom_crud.create_custom_integration(
        user_id, CreateCustomIntegrationRequest(name="Acme", server_url=SERVER_URL)
    )

    assert await redis.get(namespaces_key) is None


async def test_deleting_an_integration_unlinks_every_member_and_clears_their_caches(
    make_user: MakeUser, pg_engine: AsyncEngine, redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    creator, member = await make_user(new_object_id()), await make_user(new_object_id())
    dropped: list[tuple[str, list[str]]] = []

    async def drop_local_sessions(integration_id: str, user_ids: list[str]) -> None:
        dropped.append((integration_id, sorted(user_ids)))

    monkeypatch.setattr(custom_crud, "drop_local_sessions", drop_local_sessions)
    created = await custom_crud.create_custom_integration(
        creator, CreateCustomIntegrationRequest(name="Acme", server_url=SERVER_URL)
    )
    await _publish(pg_engine, created.integration_id)
    await add_user_integration(member, created.integration_id)
    await set_cache(f"tool_namespaces:{member}", ["acme"])

    assert await custom_crud.delete_custom_integration(creator, created.integration_id) is True

    assert await user_integration_repository.get_for_user(member, created.integration_id) is None
    assert await user_integration_repository.list_for_user(member) == []
    assert await redis.get(f"tool_namespaces:{member}") is None
    assert dropped == [(created.integration_id, sorted([creator, member]))]
