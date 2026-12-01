"""A published connector its publisher withdraws keeps running, for those already connected, on the copy they approved."""

from collections.abc import AsyncIterator, Iterator
from contextlib import ExitStack, asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from bson import ObjectId
import pytest
from sqlalchemy import Delete

from app.constants.integrations import IntegrationStatus
from app.db.repositories.integrations import integration_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.models.connector_models import ConnectorSpec
from app.models.integration_models import IntegrationUpdate
from app.services.connectors.connect import connect_connector
from app.services.connectors.crud import define_connector
from app.services.connectors.runner import RunnerKind, RunOutcome, RunRequest, RunResult
from app.services.connectors.service import ConnectorNotFoundError, load_connector
from app.services.integrations.custom_crud import delete_custom_integration
from app.services.integrations.integration_connection_service import disconnect_integration
from app.services.integrations.publish_service import unpublish_custom_integration
from app.services.integrations.user_integrations import get_user_integrations
from tests.connector_factories import make_connector_doc, make_connector_spec

pytestmark = pytest.mark.usefixtures("mongo_db", "real_redis")

SPEC = make_connector_spec("cli")
EDITED = make_connector_spec(
    "cli", allowed_hosts=["api.github.com", "github.com", "uploads.github.com"]
)


class _Runner:
    kind = RunnerKind.DOCKER

    async def run(self, request: RunRequest) -> RunResult:
        return RunResult(
            outcome=RunOutcome.OK, exit_code=0, stdout='{"login":"octocat"}', stderr=""
        )


@dataclass
class _Credentials:
    """The encrypted store as each user's credential rows, which the delete cascade prunes by SQL."""

    deletes: list[str] = field(default_factory=list)
    forget: AsyncMock = field(default_factory=AsyncMock)

    @asynccontextmanager
    async def session(self) -> AsyncIterator["_Credentials"]:
        yield self

    async def execute(self, statement: Delete) -> None:
        self.deletes.append(str(statement.compile(compile_kwargs={"literal_binds": True})))

    async def commit(self) -> None:
        return None


@contextmanager
def _seams(credentials: _Credentials) -> Iterator[None]:
    """Stand in for the runner, the encrypted store, Chroma and the live push; Mongo and Redis stay real."""
    publish = "app.services.integrations.publish_service"
    crud = "app.services.integrations.custom_crud"
    connection = "app.services.integrations.integration_connection_service"
    store = "app.services.mcp.mcp_token_store.MCPTokenStore"
    credential_store = "app.services.mcp.connector_credential_store.ConnectorCredentialStore"
    stand_ins: dict[str, object] = {
        "app.services.connectors.service.get_connector_runner": AsyncMock(return_value=_Runner()),
        f"{credential_store}.store": AsyncMock(),
        f"{store}.delete_credentials": credentials.forget,
        "app.services.connectors.connect.publish_connected": AsyncMock(),
        "app.services.connectors.connect.capture": MagicMock(),
        "app.services.connectors.crud.capture": MagicMock(),
        f"{publish}.remove_public_integration": AsyncMock(),
        f"{publish}.invalidate_public_pages": AsyncMock(),
        f"{crud}.remove_public_integration": AsyncMock(),
        f"{crud}.invalidate_public_pages": AsyncMock(),
        f"{crud}.cleanup_integration_chroma_data": AsyncMock(),
        f"{crud}.invalidate_mcp_tools_cache": AsyncMock(),
        f"{crud}.get_db_session": credentials.session,
        f"{crud}.drop_local_sessions": AsyncMock(),
        f"{connection}.emit_disconnected": AsyncMock(),
        f"{connection}.schedule_user_integrations_sync": MagicMock(),
    }
    with ExitStack() as stack:
        for target, stand_in in stand_ins.items():
            stack.enter_context(patch(target, stand_in))
        yield


@pytest.fixture
def credentials() -> Iterator[_Credentials]:
    store = _Credentials()
    with _seams(store):
        yield store


@dataclass(frozen=True)
class _Published:
    connector_id: str
    publisher: str
    adopter: str


async def _published_and_adopted() -> _Published:
    publisher, adopter = str(ObjectId()), str(ObjectId())
    doc = make_connector_doc(str(uuid4()), publisher, SPEC, name="GitHub CLI")
    await integration_repository.create(doc.model_copy(update={"is_public": True}))
    connected = await connect_connector(adopter, doc.integration_id, {"token": "ghp_adopter"})
    assert connected.status == "connected", connected.error
    return _Published(doc.integration_id, publisher, adopter)


async def _listed(user_id: str, connector_id: str) -> tuple[IntegrationStatus, bool, str]:
    rows = {ui.integration_id: ui for ui in (await get_user_integrations(user_id)).integrations}
    row = rows[connector_id]
    return row.status, row.no_longer_published, row.integration.name


async def _runs(user_id: str, connector_id: str) -> ConnectorSpec:
    _, spec = await load_connector(user_id, connector_id)
    return spec


async def test_an_unpublished_connector_keeps_running_the_copy_its_adopter_approved(
    credentials: _Credentials,
) -> None:
    published = await _published_and_adopted()

    await unpublish_custom_integration(published.connector_id, published.publisher)

    assert (await _runs(published.adopter, published.connector_id)) == SPEC
    assert await _listed(published.adopter, published.connector_id) == (
        IntegrationStatus.CONNECTED,
        True,
        "GitHub CLI",
    )
    with pytest.raises(ConnectorNotFoundError):
        await load_connector(str(ObjectId()), published.connector_id)


async def test_an_unpublished_connector_leaves_the_list_of_one_who_added_it_but_never_connected(
    credentials: _Credentials,
) -> None:
    published = await _published_and_adopted()
    never_connected = str(ObjectId())
    await user_integration_repository.set_status(
        never_connected, published.connector_id, status=IntegrationStatus.CREATED
    )

    await unpublish_custom_integration(published.connector_id, published.publisher)

    listed = {
        ui.integration_id for ui in (await get_user_integrations(never_connected)).integrations
    }
    assert published.connector_id not in listed
    with pytest.raises(ConnectorNotFoundError):
        await load_connector(never_connected, published.connector_id)


async def test_a_publisher_edit_after_unpublishing_never_reaches_an_adopter(
    credentials: _Credentials,
) -> None:
    published = await _published_and_adopted()
    await unpublish_custom_integration(published.connector_id, published.publisher)

    await define_connector(published.publisher, "GitHub CLI", "", EDITED)

    assert (await _runs(published.adopter, published.connector_id)) == SPEC
    assert (await _runs(published.publisher, published.connector_id)) == EDITED
    status, no_longer_published, _ = await _listed(published.adopter, published.connector_id)
    assert (status, no_longer_published) == (IntegrationStatus.CONNECTED, True)


async def test_republishing_a_changed_spec_asks_the_adopter_to_approve_it_again(
    credentials: _Credentials,
) -> None:
    published = await _published_and_adopted()
    await unpublish_custom_integration(published.connector_id, published.publisher)
    await define_connector(published.publisher, "GitHub CLI", "", EDITED)

    await integration_repository.update(published.connector_id, IntegrationUpdate(is_public=True))

    assert (await _runs(published.adopter, published.connector_id)) == EDITED
    status, no_longer_published, _ = await _listed(published.adopter, published.connector_id)
    assert (status, no_longer_published) == (IntegrationStatus.EXPIRED, False)


async def test_a_deleted_connector_keeps_running_for_its_adopter_and_leaves_no_one_else(
    credentials: _Credentials,
) -> None:
    published = await _published_and_adopted()
    never_connected = str(ObjectId())
    await user_integration_repository.set_status(
        never_connected, published.connector_id, status=IntegrationStatus.CREATED
    )

    assert await delete_custom_integration(published.publisher, published.connector_id)

    assert await integration_repository.get_custom(published.connector_id) is None
    assert (await _runs(published.adopter, published.connector_id)) == SPEC
    assert await _listed(published.adopter, published.connector_id) == (
        IntegrationStatus.CONNECTED,
        True,
        "GitHub CLI",
    )
    assert (
        await user_integration_repository.get_for_user(never_connected, published.connector_id)
        is None
    )
    [pruned] = credentials.deletes
    assert published.adopter in pruned and "NOT IN" in pruned


@pytest.mark.parametrize("withdrawal", ["unpublish", "delete"])
async def test_an_adopter_disconnecting_a_withdrawn_connector_removes_it(
    credentials: _Credentials, withdrawal: str
) -> None:
    published = await _published_and_adopted()
    if withdrawal == "unpublish":
        await unpublish_custom_integration(published.connector_id, published.publisher)
    else:
        await delete_custom_integration(published.publisher, published.connector_id)

    await disconnect_integration(published.adopter, published.connector_id)

    assert (
        await user_integration_repository.get_for_user(published.adopter, published.connector_id)
        is None
    )
    credentials.forget.assert_awaited_with(published.connector_id)
    with pytest.raises(ConnectorNotFoundError):
        await load_connector(published.adopter, published.connector_id)
