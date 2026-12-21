"""Whether GAIA can read an integration, and why not, as the one owner every surface reads."""

from unittest.mock import AsyncMock

import pytest
from tests.factories import make_user_id

from app.constants.integrations import ReadIssue
from app.db.repositories.user_integrations import user_integration_repository
from app.services.integrations import read_status
from app.services.integrations.read_status import record_first_read, record_read

USER_ID = make_user_id()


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

    async def test_the_first_read_is_stamped_on_the_record(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stamped = AsyncMock(return_value=True)
        monkeypatch.setattr(user_integration_repository, "mark_first_read", stamped)

        assert await record_first_read(USER_ID, "notion") is True
        stamped.assert_awaited_once_with(USER_ID, "notion")

    async def test_a_read_that_clears_an_issue_tells_open_pages(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        invalidated, announced = AsyncMock(), AsyncMock()
        monkeypatch.setattr(
            user_integration_repository, "set_read_issue", AsyncMock(return_value=True)
        )
        monkeypatch.setattr(read_status, "invalidate_user_integration_caches", invalidated)
        monkeypatch.setattr(read_status, "announce_integration_changed", announced)

        await record_read(USER_ID, "notion", None)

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
