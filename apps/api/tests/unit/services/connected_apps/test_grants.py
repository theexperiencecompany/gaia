"""Ending a removed member's connected-app grants: who is revoked, and what is reported after the commit."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import time_machine

from app.constants.connected_apps import CONNECTED_APP_GRANT_IDLE_EXPIRY
from app.models.connected_app_models import (
    ConnectedAppGrantDocument,
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
    ConnectedAppScope,
)
from app.services.connected_apps.grants import revoke_all_for_removed_member
from shared.py.analytics import UserId
from shared.py.analytics.catalog.connected_apps import ConnectedAppRevoked

pytestmark = pytest.mark.unit

MODULE = "app.services.connected_apps.grants"
USER = "6812f0b3c9a14e2b7d5a91cc"
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


def _revoked(grant_id: str) -> ConnectedAppGrantDocument:
    return ConnectedAppGrantDocument(
        id=grant_id,
        user_id=USER,
        client_id="https://claude.ai/oauth/client-metadata.json",
        scopes=[ConnectedAppScope.READ],
        status=ConnectedAppGrantStatus.REVOKED,
        last_seen_at=NOW - timedelta(days=1),
        revoked_at=NOW,
        revoke_reason=ConnectedAppRevokeReason.MEMBER_REMOVED,
    )


@pytest.fixture(autouse=True)
def _frozen_clock() -> Iterator[None]:
    with time_machine.travel(NOW, tick=False):
        yield


@pytest.fixture
def repository() -> Iterator[MagicMock]:
    with patch(f"{MODULE}.connected_app_grant_repository") as repo:
        repo.revoke_seen_since = AsyncMock(
            return_value=[
                _revoked("6812f0b3c9a14e2b7d5a9100"),
                _revoked("6812f0b3c9a14e2b7d5a9101"),
            ]
        )
        yield repo


@pytest.fixture
def capture() -> Iterator[MagicMock]:
    with patch(f"{MODULE}.capture") as captured:
        yield captured


class TestRevokeAllForRemovedMember:
    async def test_revokes_the_members_grants_used_within_the_idle_window(
        self, repository: MagicMock, capture: MagicMock
    ) -> None:
        assert await revoke_all_for_removed_member(USER) == 2

        repository.revoke_seen_since.assert_awaited_once_with(
            USER,
            seen_since=NOW - CONNECTED_APP_GRANT_IDLE_EXPIRY,
            reason=ConnectedAppRevokeReason.MEMBER_REMOVED,
            at=NOW,
        )

    async def test_each_revoked_grant_is_captured_once_after_the_commit(
        self, repository: MagicMock, capture: MagicMock
    ) -> None:
        await revoke_all_for_removed_member(USER)

        assert capture.call_count == 2
        capture.assert_called_with(UserId(USER), ConnectedAppRevoked(reason="member_removed"))

    async def test_nothing_is_captured_when_no_grant_was_live(
        self, repository: MagicMock, capture: MagicMock
    ) -> None:
        repository.revoke_seen_since.return_value = []

        assert await revoke_all_for_removed_member(USER) == 0
        capture.assert_not_called()

    async def test_nothing_is_captured_when_the_revoke_fails(
        self, repository: MagicMock, capture: MagicMock
    ) -> None:
        repository.revoke_seen_since.side_effect = RuntimeError("postgres down")

        with pytest.raises(RuntimeError):
            await revoke_all_for_removed_member(USER)
        capture.assert_not_called()
