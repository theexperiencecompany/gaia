"""What Postgres itself guarantees about connectors: whole rows only, and no half-finished disconnect."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from sqlalchemy import insert, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.connector_factories import approval_of, make_connector_doc, make_connector_spec
from tests.contracts.postgres.conftest import MakeUser

from app.constants.integrations import IntegrationStatus
from app.db.repositories.integrations import integration_repository
from app.db.repositories.mcp_credentials import mcp_credentials_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.tables.integrations import IntegrationRow
from app.db.tables.oauth import MCPCredential
from app.models.connector_credentials import KeyCredential
from app.models.integration_models import Integration
from app.models.oauth_models import MCPAuthType, MCPCredentialStatus
from app.services.connectors.connect import disconnect_connector, verify_and_store
from app.services.connectors.runner import RunnerKind, RunOutcome
from app.services.connectors.service import ConnectorCallResult, load_connector
from app.services.integrations.custom_crud import (
    delete_custom_integration,
    insert_custom_integration,
)
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("fake_redis", "credential_key")

SPEC = make_connector_spec("cli")
CONNECT = "app.services.connectors.connect"
VERIFIED = ConnectorCallResult(
    outcome=RunOutcome.OK,
    is_write=False,
    exit_code=0,
    stdout="octocat",
    stderr="",
    failure=None,
    output_capped=False,
    duration_ms=10,
    command="gh",
    runner=RunnerKind.DOCKER,
)


async def _connector(owner: str) -> str:
    connector_id = str(uuid4())
    await insert_custom_integration(owner, make_connector_doc(connector_id, owner, SPEC))
    return connector_id


async def _connect(user_id: str, connector_id: str, publisher: str) -> None:
    await user_integration_repository.set_approved_connector(
        user_id, connector_id, approval_of(SPEC, publisher_id=publisher, name="gh")
    )
    await user_integration_repository.set_status(
        user_id, connector_id, status=IntegrationStatus.CONNECTED
    )
    await mcp_credentials_repository.store_connector_credential(user_id, connector_id, "sealed")


async def test_a_disconnect_that_fails_part_way_keeps_the_credential_and_the_record(
    make_user: MakeUser,
) -> None:
    owner = await make_user(new_object_id())
    connector_id = await _connector(owner)
    await _connect(owner, connector_id, owner)

    with (
        patch(
            f"{CONNECT}.update_user_integration_status",
            AsyncMock(side_effect=RuntimeError("pod died")),
        ),
        pytest.raises(RuntimeError, match="pod died"),
    ):
        await disconnect_connector(owner, connector_id, remove=False)

    stored = await mcp_credentials_repository.get_for_integration(owner, connector_id)
    record = await user_integration_repository.get_for_user(owner, connector_id)
    assert stored is not None and stored.credential == "sealed"
    assert record is not None and record.status == IntegrationStatus.CONNECTED


@pytest.mark.parametrize("already_connected", [False, True])
async def test_a_connect_that_fails_part_way_leaves_what_was_there_before(
    make_user: MakeUser, already_connected: bool
) -> None:
    owner = await make_user(new_object_id())
    connector_id = await _connector(owner)
    if already_connected:
        await _connect(owner, connector_id, owner)
    doc, spec = await load_connector(owner, connector_id)
    with (
        patch(f"{CONNECT}.run_with_credential", AsyncMock(return_value=VERIFIED)),
        patch(f"{CONNECT}.save_accounts", AsyncMock(side_effect=RuntimeError("pod died"))),
        pytest.raises(RuntimeError, match="pod died"),
    ):
        await verify_and_store(owner, doc, spec, KeyCredential(values={"token": "new"}))

    stored = await mcp_credentials_repository.get_for_integration(owner, connector_id)
    assert (stored.credential if stored else None) == ("sealed" if already_connected else None)


async def test_every_user_can_connect_the_same_connector(make_user: MakeUser) -> None:
    """Regression: each connect stored the connector's id as its account handle, unique across users."""
    users = [await make_user(new_object_id()), await make_user(new_object_id())]

    with (
        patch(f"{CONNECT}.run_with_credential", AsyncMock(return_value=VERIFIED)),
        patch(f"{CONNECT}.publish_connected", AsyncMock()),
        patch(f"{CONNECT}.capture"),
    ):
        for user_id in users:
            doc, spec = await load_connector(user_id, "resend-api")
            await verify_and_store(user_id, doc, spec, KeyCredential(values={"api_key": "k"}))

    for user_id in users:
        record = await user_integration_repository.get_for_user(user_id, "resend-api")
        assert record is not None and record.status == IntegrationStatus.CONNECTED
        assert len(record.accounts) == 1


async def test_a_disconnect_forgets_the_credential_and_leaves_the_connector_to_reconnect(
    make_user: MakeUser,
) -> None:
    owner = await make_user(new_object_id())
    connector_id = await _connector(owner)
    await _connect(owner, connector_id, owner)

    await disconnect_connector(owner, connector_id, remove=False)

    assert await mcp_credentials_repository.get_for_integration(owner, connector_id) is None
    record = await user_integration_repository.get_for_user(owner, connector_id)
    assert record is not None and record.status == IntegrationStatus.CREATED


@pytest.mark.parametrize("leaves_by", ["disconnect", "delete"])
async def test_a_retired_connector_goes_when_its_last_user_leaves_and_not_before(
    make_user: MakeUser, leaves_by: str
) -> None:
    owner, first, last = (
        await make_user(new_object_id()),
        await make_user(new_object_id()),
        await make_user(new_object_id()),
    )
    connector_id = await _connector(owner)
    for adopter in (first, last):
        await _connect(adopter, connector_id, owner)
    assert await delete_custom_integration(owner, connector_id)

    async def leave(user_id: str) -> None:
        if leaves_by == "disconnect":
            await disconnect_connector(user_id, connector_id, remove=True)
        else:
            await delete_custom_integration(user_id, connector_id)

    await leave(first)
    assert await integration_repository.get_custom(connector_id) is not None
    assert await mcp_credentials_repository.get_for_integration(first, connector_id) is None
    assert await mcp_credentials_repository.get_for_integration(last, connector_id) is not None

    await leave(last)
    assert await integration_repository.get_custom(connector_id) is None


async def test_leaving_a_connector_its_owner_still_has_never_deletes_it(
    make_user: MakeUser,
) -> None:
    owner, adopter = await make_user(new_object_id()), await make_user(new_object_id())
    connector_id = await _connector(owner)
    await _connect(adopter, connector_id, owner)

    await disconnect_connector(adopter, connector_id, remove=True)
    await disconnect_connector(owner, connector_id, remove=True)

    assert await integration_repository.get_custom(connector_id) is not None


@pytest.mark.parametrize(
    "row",
    [
        {"auth_type": MCPAuthType.CONNECTOR, "status": MCPCredentialStatus.CONNECTED},
        {
            "auth_type": MCPAuthType.CONNECTOR,
            "status": MCPCredentialStatus.CONNECTED,
            "credential": "sealed",
            "access_token": "also a token",
        },
        {
            "auth_type": MCPAuthType.BEARER,
            "status": MCPCredentialStatus.CONNECTED,
            "access_token": "t",
            "credential": "sealed",
        },
    ],
    ids=["connected-with-nothing", "connector-with-a-token", "bearer-with-a-connector-credential"],
)
async def test_postgres_refuses_a_half_valid_credential_row(
    pg_engine: AsyncEngine, make_user: MakeUser, row: dict[str, object]
) -> None:
    owner = await make_user(new_object_id())
    connector_id = await _connector(owner)

    with pytest.raises(IntegrityError, match="connector_credential_whole"):
        async with pg_engine.begin() as conn:
            await conn.execute(
                insert(MCPCredential).values(user_id=owner, integration_id=connector_id, **row)
            )


@pytest.mark.parametrize(
    ("change", "refused_by"),
    [
        ({"managed_by": "mcp"}, "connector_config_iff_connector"),
        ({"source": "platform"}, "connector_config_iff_connector"),
        ({"connector_config": {"kind": "cli"}}, "connector_config_has_domain"),
    ],
)
async def test_postgres_refuses_a_half_valid_connector_row(
    pg_engine: AsyncEngine, make_user: MakeUser, change: dict[str, object], refused_by: str
) -> None:
    connector_id = await _connector(await make_user(new_object_id()))

    with pytest.raises(IntegrityError, match=refused_by):
        async with pg_engine.begin() as conn:
            await conn.execute(
                update(IntegrationRow)
                .where(IntegrationRow.integration_id == connector_id)
                .values(**change)
            )


async def test_postgres_refuses_a_verified_time_on_something_that_is_not_a_connector(
    pg_engine: AsyncEngine,
) -> None:
    with pytest.raises(IntegrityError, match="connector_verified_at_needs_connector"):
        async with pg_engine.begin() as conn:
            await conn.execute(
                update(IntegrationRow)
                .where(IntegrationRow.integration_id == "gmail")
                .values(connector_verified_at=datetime.now(UTC))
            )


async def test_users_find_only_their_own_connector_for_a_provider(make_user: MakeUser) -> None:
    owner, other = await make_user(new_object_id()), await make_user(new_object_id())
    connector_id = await _connector(owner)

    found = await integration_repository.find_custom_connector(owner, "github.com")

    assert found is not None
    assert (found.integration_id, found.connector_config) == (connector_id, SPEC)
    assert await integration_repository.find_custom_connector(owner, "resend.com") is None
    assert await integration_repository.find_custom_connector(other, "github.com") is None


@pytest.mark.parametrize("dropped", [True, False])
async def test_a_credential_that_will_not_open_goes_out_of_use_for_its_user_alone(
    make_user: MakeUser, dropped: bool
) -> None:
    owner, other = await make_user(new_object_id()), await make_user(new_object_id())
    connector_id = await _connector(owner)
    for user_id in (owner, other):
        await _connect(user_id, connector_id, owner)

    asked = {"drop": True} if dropped else {}
    await mcp_credentials_repository.mark_unreadable(
        owner, connector_id, "credential", "sealed", **asked
    )

    marked = await mcp_credentials_repository.get_for_integration(owner, connector_id)
    spared = await mcp_credentials_repository.get_for_integration(other, connector_id)
    assert marked is not None and spared is not None
    assert (marked.status, marked.credential) == (
        MCPCredentialStatus.ERROR,
        None if dropped else "sealed",
    )
    assert (spared.status, spared.credential) == (MCPCredentialStatus.CONNECTED, "sealed")


async def test_a_credential_saved_since_the_read_is_left_in_use(make_user: MakeUser) -> None:
    owner = await make_user(new_object_id())
    connector_id = await _connector(owner)
    await _connect(owner, connector_id, owner)

    await mcp_credentials_repository.mark_unreadable(owner, connector_id, "credential", "older")

    stored = await mcp_credentials_repository.get_for_integration(owner, connector_id)
    assert stored is not None and stored.status == MCPCredentialStatus.CONNECTED


async def test_retiring_a_connector_touches_only_that_one_and_only_for_its_creator(
    make_user: MakeUser,
) -> None:
    owner, other = await make_user(new_object_id()), await make_user(new_object_id())
    connector_id = await _connector(owner)
    second_id = str(uuid4())
    await insert_custom_integration(
        owner, make_connector_doc(second_id, owner, make_connector_spec("rest"))
    )

    assert await integration_repository.retire_custom(connector_id, other) is False
    assert await integration_repository.retire_custom(connector_id, owner) is True

    retired = await integration_repository.get_custom(connector_id)
    kept = await integration_repository.get_custom(second_id)
    assert retired is not None and retired.created_by is None
    assert kept is not None and kept.created_by == owner


async def _store(connector_id: str, **changed: object) -> None:
    doc = make_connector_doc(connector_id, "nobody", SPEC).model_dump()
    await integration_repository.create(
        Integration.model_validate({**doc, "created_by": None, **changed})
    )


@pytest.mark.parametrize(
    ("changed", "deleted"),
    [
        pytest.param({}, True, id="a retired connector"),
        pytest.param({"is_public": True}, False, id="one still listed for others to add"),
        pytest.param(
            {
                "managed_by": "mcp",
                "connector_config": None,
                "mcp_config": {"server_url": "https://mcp.example.com"},
            },
            False,
            id="an MCP server whose creator deleted their account",
        ),
        pytest.param({"source": "platform", "connector_config": None}, False, id="one GAIA ships"),
    ],
)
async def test_only_a_retired_connector_nobody_has_is_deleted(
    pg_engine: AsyncEngine, changed: dict[str, object], deleted: bool
) -> None:
    connector_id = str(uuid4())
    await _store(connector_id, **changed)

    assert await integration_repository.delete_abandoned(connector_id) is deleted
