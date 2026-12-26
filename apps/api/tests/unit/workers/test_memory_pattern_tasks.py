"""The nightly pattern run: every user with something new, and one failure costs only its own user."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.memory import PATTERN_USERS_PER_RUN
from app.db import memory_patterns
from app.db.repositories.users import user_repository
from app.workers.tasks import memory_pattern_tasks
from tests.helpers import clock_at

NIGHT = datetime(2026, 12, 2, 2, 20, tzinfo=UTC)


@pytest.mark.unit
async def test_one_users_failure_does_not_stop_the_others() -> None:
    names = {
        "u1": SimpleNamespace(name="Sam", deletion=None),
        "u2": SimpleNamespace(name="Ada", deletion=None),
        "u3": None,
        "u4": None,
    }

    async def learn(user_id: str, user_name: str) -> int:
        if user_id in ("u2", "u4"):
            raise ConnectionError("model down")
        return {("u1", "Sam"): 2, ("u3", "the user"): 1}[user_id, user_name]

    find = AsyncMock(return_value=list(names))
    log = MagicMock()
    with (
        patch.object(memory_patterns, "users_with_new_memories", find),
        patch.object(user_repository, "get", AsyncMock(side_effect=names.get)),
        patch.object(memory_pattern_tasks, "learn_patterns", learn),
        patch.object(memory_pattern_tasks, "log", log),
        patch.object(memory_pattern_tasks, "datetime", clock_at(NIGHT)),
    ):
        result = await memory_pattern_tasks.learn_memory_patterns({})

    assert result == "users=4 patterns=3 failed=2"
    log.set.assert_called_once_with(memory_patterns={"users": 4, "patterns": 3, "failed": 2})
    assert [call.kwargs["user_id"] for call in log.error.call_args_list] == ["u2", "u4"]
    find.assert_awaited_once_with(NIGHT - timedelta(days=1), limit=PATTERN_USERS_PER_RUN)
