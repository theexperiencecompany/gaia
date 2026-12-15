"""Whether GAIA can read an integration, and why not, as the one owner every surface reads."""

from unittest.mock import AsyncMock

import pytest
from tests.factories import make_user_id

from app.constants.integrations import IntegrationStatus, ReadIssue, ReadReason
from app.db.repositories.user_integrations import user_integration_repository
from app.models.integration_models import UserIntegrationDocument
from app.services.integrations import read_status
from app.services.integrations.read_status import (
    UnreadIntegration,
    read_reason,
    record_read,
    record_read_ok,
    unread_integrations,
)

USER_ID = make_user_id()


def _record(
    integration_id: str, status: IntegrationStatus, issue: ReadIssue | None = None
) -> UserIntegrationDocument:
    return UserIntegrationDocument(
        user_id=USER_ID, integration_id=integration_id, status=status, read_issue=issue
    )


class TestReadReason:
    @pytest.mark.parametrize(
        ("status", "issue", "reason"),
        [
            (IntegrationStatus.CONNECTED, None, None),
            (IntegrationStatus.CONNECTED, ReadIssue.READ_FAILED, ReadReason.READ_FAILED),
            (IntegrationStatus.CONNECTED, ReadIssue.CONNECT_FAILED, ReadReason.CONNECT_FAILED),
            (IntegrationStatus.CONNECTED, ReadIssue.NO_READ_TOOLS, ReadReason.NO_READ_TOOLS),
            # A dead sign-in is the reason whatever the last read recorded.
            (IntegrationStatus.EXPIRED, ReadIssue.READ_FAILED, ReadReason.SIGNED_OUT),
            (IntegrationStatus.EXPIRED, None, ReadReason.SIGNED_OUT),
            # Never signed in: not an app GAIA reads.
            (IntegrationStatus.CREATED, ReadIssue.READ_FAILED, None),
        ],
    )
    def test_the_reason_follows_the_sign_in_then_the_last_read(
        self, status: IntegrationStatus, issue: ReadIssue | None, reason: ReadReason | None
    ) -> None:
        assert read_reason(_record("notion", status, issue)) is reason


class TestRecordRead:
    async def test_a_change_is_written_and_told_to_open_pages(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        written = AsyncMock(return_value=True)
        announced = AsyncMock()
        invalidated = AsyncMock()
        monkeypatch.setattr(user_integration_repository, "set_read_issue", written)
        monkeypatch.setattr(read_status, "invalidate_user_integration_caches", invalidated)
        monkeypatch.setattr(read_status, "announce_integration_changed", announced)

        await record_read(USER_ID, "notion", None, only_from=ReadIssue.CONNECT_FAILED)

        written.assert_awaited_once_with(
            USER_ID, "notion", None, only_from=ReadIssue.CONNECT_FAILED
        )
        invalidated.assert_awaited_once_with(USER_ID)
        announced.assert_awaited_once_with(USER_ID, "notion")

    async def test_a_failed_read_is_written_as_its_issue(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        written = AsyncMock(return_value=False)
        monkeypatch.setattr(user_integration_repository, "set_read_issue", written)

        await record_read(USER_ID, "notion", ReadIssue.READ_FAILED)

        written.assert_awaited_once_with(USER_ID, "notion", ReadIssue.READ_FAILED, only_from=None)

    async def test_a_read_clears_the_issue_and_stamps_the_first_read(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cleared = AsyncMock(return_value=False)
        stamped = AsyncMock(return_value=True)
        announced = AsyncMock()
        monkeypatch.setattr(user_integration_repository, "set_read_issue", cleared)
        monkeypatch.setattr(user_integration_repository, "mark_first_read", stamped)
        monkeypatch.setattr(read_status, "announce_integration_changed", announced)

        assert await record_read_ok(USER_ID, "googledocs") is True
        cleared.assert_awaited_once_with(USER_ID, "googledocs", None)
        stamped.assert_awaited_once_with(USER_ID, "googledocs")
        announced.assert_not_awaited()

    async def test_a_read_that_clears_an_issue_tells_open_pages(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        invalidated, announced = AsyncMock(), AsyncMock()
        monkeypatch.setattr(
            user_integration_repository, "set_read_issue", AsyncMock(return_value=True)
        )
        monkeypatch.setattr(
            user_integration_repository, "mark_first_read", AsyncMock(return_value=False)
        )
        monkeypatch.setattr(read_status, "invalidate_user_integration_caches", invalidated)
        monkeypatch.setattr(read_status, "announce_integration_changed", announced)

        assert await record_read_ok(USER_ID, "notion") is False
        invalidated.assert_awaited_once_with(USER_ID)
        announced.assert_awaited_once_with(USER_ID, "notion")

    async def test_a_read_that_changes_nothing_tells_no_page(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        announced = AsyncMock()
        monkeypatch.setattr(
            user_integration_repository, "set_read_issue", AsyncMock(return_value=False)
        )
        monkeypatch.setattr(read_status, "announce_integration_changed", announced)

        await record_read(USER_ID, "notion", None)

        announced.assert_not_awaited()


async def test_the_unread_integrations_are_named_with_their_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [
        _record("notion", IntegrationStatus.CONNECTED, ReadIssue.READ_FAILED),
        _record("github", IntegrationStatus.EXPIRED),
        _record("linear", IntegrationStatus.CONNECTED),
    ]
    listed = AsyncMock(return_value=records)
    monkeypatch.setattr(user_integration_repository, "list_for_user", listed)

    assert await unread_integrations(USER_ID) == [
        UnreadIntegration("github", "GitHub", ReadReason.SIGNED_OUT),
        UnreadIntegration("notion", "Notion", ReadReason.READ_FAILED),
    ]
    listed.assert_awaited_once_with(USER_ID)
