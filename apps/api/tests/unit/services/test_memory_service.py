from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.memory import MemorySourceType
from app.memory.ingestion import MemoryLimitReachedError, RetainedMemory
from app.services.memory_service import add_user_memory
from shared.py.analytics import UserId
from shared.py.analytics.catalog.memory import MemoryCreated

USER_ID = "507f1f77bcf86cd799439011"


@pytest.fixture
def retain() -> Iterator[AsyncMock]:
    with patch("app.memory.engine.memory_engine.retain_single", new=AsyncMock()) as retain:
        yield retain


@pytest.fixture
def capture() -> Iterator[MagicMock]:
    with patch("app.services.memory_service.capture") as capture:
        yield capture


async def test_a_stored_memory_is_returned_and_counted_once(
    retain: AsyncMock, capture: MagicMock
) -> None:
    retained = MagicMock(spec=RetainedMemory)
    retain.return_value = retained

    result = await add_user_memory(
        USER_ID,
        "I prefer window seats",
        category_path="travel",
        source_type=MemorySourceType.MANUAL,
    )

    assert result is retained
    retain.assert_awaited_once_with(
        USER_ID,
        "I prefer window seats",
        category_path="travel",
        source_type=MemorySourceType.MANUAL,
    )
    capture.assert_called_once_with(UserId(USER_ID), MemoryCreated())


async def test_a_memory_the_free_plan_cannot_hold_is_not_counted(
    retain: AsyncMock, capture: MagicMock
) -> None:
    retain.side_effect = MemoryLimitReachedError(100)

    with pytest.raises(MemoryLimitReachedError):
        await add_user_memory(USER_ID, "one more", source_type=MemorySourceType.MANUAL)

    capture.assert_not_called()
