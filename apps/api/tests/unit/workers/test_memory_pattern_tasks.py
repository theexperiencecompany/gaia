"""The nightly pattern run: every user with something new, and one failure costs only its own user."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.memory import PATTERN_USERS_PER_RUN
from app.db import memory_patterns
from app.db.repositories.users import user_repository
from app.workers.tasks import memory_pattern_tasks
from tests.helpers import last_await


@pytest.mark.unit
async def test_one_users_failure_does_not_stop_the_others() -> None:
    names = {"u1": SimpleNamespace(name="Sam"), "u2": SimpleNamespace(name="Ada"), "u3": None}

    async def learn(user_id: str, user_name: str) -> int:
        if user_id == "u2":
            raise ConnectionError("model down")
        return {("u1", "Sam"): 2, ("u3", "the user"): 1}[user_id, user_name]

    find = AsyncMock(return_value=list(names))
    log = MagicMock()
    with (
        patch.object(memory_patterns, "users_with_new_memories", find),
        patch.object(user_repository, "get", AsyncMock(side_effect=names.get)),
        patch.object(memory_pattern_tasks, "learn_patterns", learn),
        patch.object(memory_pattern_tasks, "log", log),
    ):
        result = await memory_pattern_tasks.learn_memory_patterns({})

    assert result == "users=3 patterns=3 failed=1"
    log.set.assert_called_once_with(memory_patterns={"users": 3, "patterns": 3, "failed": 1})
    assert log.error.call_args.kwargs["user_id"] == "u2"
    assert last_await(find).kwargs == {"limit": PATTERN_USERS_PER_RUN}
