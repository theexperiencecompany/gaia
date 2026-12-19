"""An app revoking its only device while the user consents on a second one keeps the second device's grant."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.connected_app_credentials import connected_app_credential_repository
from app.db.repositories.connected_app_grants import connected_app_grant_repository
from app.db.unit_of_work import unit_of_work
from app.models.connected_app_models import (
    ConnectedAppCredentialDocument,
    ConnectedAppGrantDocument,
    ConnectedAppGrantStatus,
    ConnectedAppScope,
)
from app.services.connected_apps import grants

pytestmark = pytest.mark.usefixtures("pg_engine")

USER = "6812f0b3c9a14e2b7d5a91cc"
APP = "https://claude.ai/oauth/client-metadata.json"


@pytest.fixture(autouse=True)
def captured() -> Iterator[None]:
    with patch.object(grants, "capture"):
        yield


def _credential(grant_id: str, token_hash: str) -> ConnectedAppCredentialDocument:
    return ConnectedAppCredentialDocument(
        grant_id=grant_id,
        user_id=USER,
        scopes=[ConnectedAppScope.READ],
        refresh_token_hash=token_hash,
        last_seen_at=datetime.now(UTC),
    )


async def _await_lock_wait(engine: AsyncEngine) -> None:
    for _ in range(200):
        async with engine.connect() as connection:
            waiting = (
                await connection.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity"
                        " WHERE datname = current_database() AND wait_event_type = 'Lock'"
                    )
                )
            ).scalar()
        if waiting:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("no session ever waited on a lock")


async def test_revoking_the_only_device_while_a_second_consents_keeps_the_grant(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    await make_user(USER)
    grant = await connected_app_grant_repository.create(
        ConnectedAppGrantDocument(
            user_id=USER,
            client_id=APP,
            scopes=[ConnectedAppScope.READ],
            last_seen_at=datetime.now(UTC),
        )
    )
    first = await connected_app_credential_repository.create(_credential(grant.id, "a" * 64))
    consenting = asyncio.Event()
    release = asyncio.Event()

    @unit_of_work
    async def second_device_consents() -> None:
        await connected_app_grant_repository.upsert_active(
            ConnectedAppGrantDocument(
                user_id=USER,
                client_id=APP,
                scopes=[ConnectedAppScope.READ],
                last_seen_at=datetime.now(UTC),
            )
        )
        await connected_app_credential_repository.create(_credential(grant.id, "b" * 64))
        consenting.set()
        await release.wait()

    consent = asyncio.create_task(second_device_consents())
    await consenting.wait()
    revocation = asyncio.create_task(grants.revoke_credential_by_app(first.id))
    await _await_lock_wait(pg_engine)
    release.set()
    await consent

    assert await revocation
    held = await connected_app_grant_repository.get(grant.id, user_id=USER)
    assert held is not None and held.status is ConnectedAppGrantStatus.ACTIVE
