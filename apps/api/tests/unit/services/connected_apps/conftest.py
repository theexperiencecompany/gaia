"""In-memory repositories, fakeredis and a clock three hours east of UTC for every connected-apps service suite."""

from collections.abc import Iterator
from unittest.mock import patch

import fakeredis.aioredis
import pytest
import time_machine

from app.services.connected_apps import clients, grants
from shared.py.ids import new_object_id
from tests.connected_app_fakes import (
    NOON_UTC,
    UTC_PLUS_THREE,
    InMemoryConnectedAppClients,
    InMemoryConnectedAppCredentials,
    InMemoryConnectedAppGrants,
)


@pytest.fixture(autouse=True)
def clock() -> Iterator[None]:
    with time_machine.travel(NOON_UTC.astimezone(UTC_PLUS_THREE), tick=False):
        yield


@pytest.fixture(autouse=True)
def grant_hooks() -> Iterator[None]:
    """Start every test with no grant hooks: the ledger's, registered on import, writes real ledger rows."""
    with (
        patch.object(grants, "_grant_ended", []),
        patch.object(grants, "_grant_narrowed", []),
    ):
        yield


@pytest.fixture
def grant_store(monkeypatch: pytest.MonkeyPatch) -> InMemoryConnectedAppGrants:
    store = InMemoryConnectedAppGrants()
    monkeypatch.setattr(grants, "connected_app_grant_repository", store)
    return store


@pytest.fixture
def credential_store(monkeypatch: pytest.MonkeyPatch) -> InMemoryConnectedAppCredentials:
    store = InMemoryConnectedAppCredentials()
    monkeypatch.setattr(grants, "connected_app_credential_repository", store)
    return store


@pytest.fixture
def client_store(
    monkeypatch: pytest.MonkeyPatch, grant_store: InMemoryConnectedAppGrants
) -> InMemoryConnectedAppClients:
    store = InMemoryConnectedAppClients(grant_store)
    monkeypatch.setattr(grants, "connected_app_client_repository", store)
    monkeypatch.setattr(clients, "connected_app_client_repository", store)
    return store


@pytest.fixture(autouse=True)
def stores(
    client_store: InMemoryConnectedAppClients,
    credential_store: InMemoryConnectedAppCredentials,
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    """Back every repository the services call in memory, and Redis on fakeredis."""


@pytest.fixture
def user_id() -> str:
    return new_object_id()
