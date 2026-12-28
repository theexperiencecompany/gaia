"""The import task: what it hands the service, and what its run reports."""

from unittest.mock import AsyncMock, patch

import pytest

from app.constants.timeline import Result, Why
from app.models.memory_models import ImportedMemories
from app.models.timeline_models import Outcome
from app.workers.tasks.memory_import_tasks import import_memories
from shared.py.analytics.catalog.memory import MemoryImportSource
from tests.helpers import captured_wide_event

RUN = "app.workers.tasks.memory_import_tasks.run_memory_import"
USER_ID = "507f1f77bcf86cd799439011"


async def test_the_result_is_what_changed_and_the_run_reports_it() -> None:
    imported = ImportedMemories(added=5, updated=2)
    with patch(RUN, AsyncMock(return_value=imported)) as run:
        async with captured_wide_event() as event:
            result = await import_memories({}, USER_ID, "claude", "- You run")

    assert result == Outcome(Result.DONE, about={"added": 5, "updated": 2}, returned=imported)
    run.assert_awaited_once_with(USER_ID, MemoryImportSource.CLAUDE, "- You run")
    assert event["user"] == {"id": USER_ID}
    assert event["memory"] == {
        "operation": "import",
        "content_length": 9,
        "new_count": 5,
        "updated_count": 2,
        "result_count": 7,
        "success": True,
    }


async def test_a_list_gaia_already_knew_ends_with_nothing_new() -> None:
    imported = ImportedMemories()
    with patch(RUN, AsyncMock(return_value=imported)):
        result = await import_memories({}, USER_ID, "claude", "- You run")
    assert result == Outcome(Result.NOTHING, Why.NOTHING_NEW, returned=imported)


async def test_a_failed_import_fails_the_job_and_says_what_it_was_doing() -> None:
    async with captured_wide_event() as event:
        with (
            patch(RUN, AsyncMock(side_effect=RuntimeError("no provider"))),
            pytest.raises(RuntimeError, match="no provider"),
        ):
            await import_memories({}, USER_ID, "other", "- You run")

    assert event["memory"] == {"operation": "import", "content_length": 9}
