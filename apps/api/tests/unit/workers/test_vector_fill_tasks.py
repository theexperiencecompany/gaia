"""The hourly vector catch-up: it runs every fill and reports what each wrote."""

from unittest.mock import AsyncMock

import pytest

from app.db.vector.fill import UserVectorFill
from app.embeddings.fill import Tally
from app.workers.tasks import vector_fill_tasks
from tests.helpers import captured_wide_event


async def test_every_fill_is_applied_and_what_each_wrote_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    memories = AsyncMock(return_value={"memories": Tally(written=3), "episodes": Tally(written=1)})
    user_data = AsyncMock(
        return_value=UserVectorFill({"todos": Tally(written=2), "documents": Tally(written=0)})
    )
    monkeypatch.setattr(vector_fill_tasks, "fill_memory_vectors", memories)
    monkeypatch.setattr(vector_fill_tasks, "fill_user_vectors", user_data)
    monkeypatch.setattr(vector_fill_tasks, "index_missing_chats", AsyncMock(return_value=5))

    async with captured_wide_event() as event:
        result = await vector_fill_tasks.fill_missing_vectors({})

    memories.assert_awaited_once_with(apply=True, only_missing=True)
    user_data.assert_awaited_once_with(apply=True, only_missing=True)
    assert result == "memories=3 episodes=1 todos=2 documents=0 passages=5"
    assert event["memory_fill"] == {
        "memories": 3,
        "episodes": 1,
        "todos": 2,
        "documents": 0,
        "passages": 5,
    }


async def test_a_failing_fill_propagates_so_the_job_is_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        vector_fill_tasks, "fill_memory_vectors", AsyncMock(side_effect=RuntimeError("pg down"))
    )
    user_data = AsyncMock()
    monkeypatch.setattr(vector_fill_tasks, "fill_user_vectors", user_data)

    with pytest.raises(RuntimeError, match="pg down"):
        await vector_fill_tasks.fill_missing_vectors({})

    user_data.assert_not_awaited()
