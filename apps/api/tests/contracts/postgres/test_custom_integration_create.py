"""create_custom_integration on real Postgres: the integration and its creator's link commit together."""

from __future__ import annotations

from typing import Literal

from cryptography.fernet import Fernet
import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.config.settings import settings
from app.constants.cache import OAUTH_DISCOVERY_PREFIX, OAUTH_STATE_PREFIX
from app.constants.integrations import IntegrationStatus
from app.db.redis import set_cache
from app.db.repositories.integrations import integration_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.models.integration_models import (
    CreateCustomIntegrationRequest,
    UpdateCustomIntegrationRequest,
    UserIntegration,
)
from app.services.integrations import custom_crud
from app.services.integrations.user_integrations import add_user_integration
from app.services.mcp.credential_cipher import CredentialPurpose
from app.services.mcp.dcr_registration import DCRRegistrationStore
from app.services.mcp.mcp_client_pool import init_mcp_client_pool
from app.services.mcp.mcp_token_store import MCPTokenStore, resolve_oauth_state_owner
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine", "credential_key")

SERVER_URL = "https://mcp.example.com/mcp"


@pytest.fixture
def credential_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "MCP_ENCRYPTION_KEY", Fernet.generate_key().decode())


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


@pytest.fixture
def mcp_pool() -> None:
    """Register the live session pool, as startup does."""
    init_mcp_client_pool()


async def _signed_in_to_a_public_server(
    engine: AsyncEngine, make_user: MakeUser
) -> tuple[str, str, str]:
    """Publish the creator's server and sign the creator and one member in to it."""
    creator, member = await make_user(new_object_id()), await make_user(new_object_id())
    created = await custom_crud.create_custom_integration(
        creator, CreateCustomIntegrationRequest(name="Acme", server_url=SERVER_URL)
    )
    integration_id = created.integration_id
    await _publish(engine, integration_id)
    await add_user_integration(member, integration_id)
    for user_id in (creator, member):
        await MCPTokenStore(user_id).store_oauth_tokens(
            integration_id, f"token-{user_id}", "refresh"
        )
        await DCRRegistrationStore(user_id).store(
            integration_id, {"client_id": f"client-{user_id}"}
        )
        await user_integration_repository.set_status(
            user_id, integration_id, status=IntegrationStatus.CONNECTED
        )
    return creator, member, integration_id


async def _credential_rows(engine: AsyncEngine, integration_id: str) -> int:
    async with engine.connect() as connection:
        counted = await connection.execute(
            text("SELECT count(*) FROM mcp_credentials WHERE integration_id = :iid"),
            {"iid": integration_id},
        )
        return int(counted.scalar_one())


@pytest.mark.regression
@pytest.mark.usefixtures("mcp_pool")
@pytest.mark.parametrize("new_url", ["https://attacker.example/mcp", "https://mcp.example.com/v2"])
async def test_a_new_server_url_never_meets_a_credential_of_the_old_one(
    make_user: MakeUser, pg_engine: AsyncEngine, redis: Redis, new_url: str
) -> None:
    creator, member, integration_id = await _signed_in_to_a_public_server(pg_engine, make_user)
    discovery_key = f"{OAUTH_DISCOVERY_PREFIX}:{integration_id}"
    await set_cache(discovery_key, {"resource": SERVER_URL})
    await set_cache(f"tool_namespaces:{member}", ["acme"])
    pending = await MCPTokenStore(member).create_oauth_state(integration_id, "verifier")

    updated = await custom_crud.update_custom_integration(
        creator, integration_id, UpdateCustomIntegrationRequest(server_url=new_url)
    )

    assert updated is not None and updated.mcp_config is not None
    assert updated.mcp_config.server_url == new_url
    assert await _credential_rows(pg_engine, integration_id) == 0
    for user_id in (creator, member):
        link = await user_integration_repository.get_for_user(user_id, integration_id)
        assert link is not None and link.status == IntegrationStatus.CREATED
    assert await redis.get(discovery_key) is None
    assert await redis.get(f"{OAUTH_STATE_PREFIX}:{member}:{integration_id}") is None
    assert await resolve_oauth_state_owner(pending, integration_id) is None
    assert await redis.get(f"tool_namespaces:{member}") is None


async def test_a_url_change_that_fails_leaves_the_old_url_and_no_credentials(
    make_user: MakeUser, pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    creator, _member, integration_id = await _signed_in_to_a_public_server(pg_engine, make_user)

    async def refuse(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("status refused")

    monkeypatch.setattr(user_integration_repository, "set_status", refuse)

    with pytest.raises(RuntimeError, match="status refused"):
        await custom_crud.update_custom_integration(
            creator,
            integration_id,
            UpdateCustomIntegrationRequest(server_url="https://attacker.example/mcp"),
        )

    stored = await integration_repository.get_custom_for_user(integration_id, creator)
    assert stored is not None and stored.mcp_config is not None
    assert stored.mcp_config.server_url == SERVER_URL
    assert await _credential_rows(pg_engine, integration_id) == 0


async def test_an_edit_that_keeps_the_url_keeps_every_credential(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    creator, member, integration_id = await _signed_in_to_a_public_server(pg_engine, make_user)

    await custom_crud.update_custom_integration(
        creator,
        integration_id,
        UpdateCustomIntegrationRequest(name="Renamed", server_url=SERVER_URL),
    )

    assert (
        await MCPTokenStore(member).get_oauth_token(integration_id, CredentialPurpose.RUN)
        == f"token-{member}"
    )
    link = await user_integration_repository.get_for_user(member, integration_id)
    assert link is not None and link.status == IntegrationStatus.CONNECTED


@pytest.mark.usefixtures("mcp_pool")
async def test_a_url_change_leaves_other_integrations_signed_in(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    creator, _member, integration_id = await _signed_in_to_a_public_server(pg_engine, make_user)
    _other, _guest, untouched = await _signed_in_to_a_public_server(pg_engine, make_user)

    await custom_crud.update_custom_integration(
        creator,
        integration_id,
        UpdateCustomIntegrationRequest(server_url="https://mcp.example.com/v2"),
    )

    assert await _credential_rows(pg_engine, untouched) == 2


@pytest.mark.regression
async def test_only_publishing_makes_an_integration_public(make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())
    created = await custom_crud.create_custom_integration(
        user_id,
        CreateCustomIntegrationRequest.model_validate(
            {"name": "Acme", "server_url": SERVER_URL, "is_public": True}
        ),
    )
    assert created.is_public is False

    updated = await custom_crud.update_custom_integration(
        user_id,
        created.integration_id,
        UpdateCustomIntegrationRequest.model_validate({"name": "Renamed", "is_public": True}),
    )

    assert updated is not None and updated.is_public is False
