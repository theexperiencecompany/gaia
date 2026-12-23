"""Canonical service test — copy into tests/unit/services/, rename, adapt.

The repository singleton is patched at the module where the service imports it, and the test
asserts the service's orchestration — never the repo's behavior (that lives in
tests/contracts/). Arranged (fixture + mocks) → acted (one await) → asserted (result + the
mock's call contract). Every test covers a failure path.
"""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.tasks.reading import require_task
from app.utils.errors import AppError

FAKE_USER_ID = "507f1f77bcf86cd799439011"


@pytest.fixture
def mock_task_repo() -> Iterator[MagicMock]:
    with patch("app.services.tasks.reading.task_repository") as repo:
        repo.get = AsyncMock(return_value=None)
        yield repo


@pytest.mark.unit
class TestRequireTask:
    async def test_returns_the_task_when_found(self, mock_task_repo: MagicMock) -> None:
        # Arrange
        task = MagicMock()
        mock_task_repo.get = AsyncMock(return_value=task)
        # Act
        result = await require_task(FAKE_USER_ID, "task-1")
        # Assert
        assert result is task
        mock_task_repo.get.assert_awaited_once_with("task-1", user_id=FAKE_USER_ID)

    async def test_raises_when_not_found(self, mock_task_repo: MagicMock) -> None:
        with pytest.raises(AppError):
            await require_task(FAKE_USER_ID, "missing")
