"""A system conversation opens with its first entry on real Postgres: never empty, never half made.

Prod 2026-12-16: two workflow runs that failed before logging anything left the founder's
sidebar with empty, unread "Meeting Reminder" and "Meeting Briefing" chats.
"""

from __future__ import annotations

from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.unit.services.conversation.log_helpers import user
from tests.unit.services.conversation.runtime_doubles import (
    USER,
    FakeClock,
    LogUnderTest,
    PausingLog,
    Runtime,
)

from app.db.repositories.conversation_log import ConversationLogRepository
from app.db.repositories.workflows import workflow_repository
from app.models.chat_models import SystemPurpose
from app.models.conversation_log_models import Entry, Notice
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation.ports import Alongside, Appended
from app.services.conversation.runtime import install_runtime_ports
from app.services.conversation_service import SystemChat, log_in_system_conversation
from app.services.workflow.conversation_service import log_in_workflow_conversation
from app.workers.tasks import workflow_tasks
from shared.py.analytics import UserId
from shared.py.analytics.catalog.chat import ChatConversationCreated

_SERVICE = "app.services.conversation_service"


async def _nothing() -> None:
    return None


def _stored_log(clock: FakeClock) -> LogUnderTest:
    return LogUnderTest(
        log=PausingLog(ConversationLogStore(ConversationLogRepository(), clock)),
        lapse=_nothing,
    )


class _FailingAppend(ConversationLogStore):
    """A log whose append fails after the head was written in the same unit."""

    async def append(
        self,
        conversation_id: str,
        user_id: str,
        entry: Entry,
        *,
        alongside: Alongside | None = None,
    ) -> Appended:
        raise RuntimeError("the first entry could not be logged")


def _failing_log(clock: FakeClock) -> LogUnderTest:
    return LogUnderTest(
        log=PausingLog(_FailingAppend(ConversationLogRepository(), clock)),
        lapse=_nothing,
    )


def _briefings(existing: str | None) -> SystemChat:
    return SystemChat(USER, "Briefings", SystemPurpose.BRIEFING, existing)


def _notice(entry_id: str) -> Notice:
    return Notice(id=entry_id, text="Hacker News today", origin="workflow HN")


async def _heads(engine: AsyncEngine) -> list[tuple[str, int, str | None]]:
    async with engine.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT conversation_id, log_head, workflow_id FROM conversations"
                " WHERE user_id = :u"
            ),
            {"u": USER},
        )
        return [(str(r[0]), int(r[1]), r[2]) for r in rows]


async def _insert_workflow(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO workflows (id, user_id, title, trigger_type, delivery, created_at)"
                " VALUES ('wf_meeting', :u, 'Meeting Reminder', 'manual', 'now', now())"
            ),
            {"u": USER},
        )


@pytest.fixture
async def runtime_for(
    make_user: MakeUser, pg_engine: AsyncEngine, redis: Redis
) -> Callable[[Callable[[FakeClock], LogUnderTest]], Runtime]:
    await make_user(USER)
    return lambda make_log: Runtime(make_log=make_log)


async def test_a_new_system_conversation_is_created_holding_its_first_entry(
    runtime_for: Callable[[Callable[[FakeClock], LogUnderTest]], Runtime], pg_engine: AsyncEngine
) -> None:
    runtime = runtime_for(_stored_log)

    with patch(f"{_SERVICE}.capture") as captured:
        opened = await log_in_system_conversation(
            runtime.ports, _briefings(None), _notice("brief:1")
        )

    assert UUID(opened.conversation_id).version == 4
    assert await _heads(pg_engine) == [(opened.conversation_id, 1, None)]
    assert opened.accepted.appended.logged.entry == _notice("brief:1")
    # Published to the client on the conversation it opened.
    assert runtime.frames.conversations == [opened.conversation_id]
    captured.assert_called_once_with(
        UserId(USER), ChatConversationCreated(is_system_generated=True, system_purpose="briefing")
    )


async def test_a_workflows_conversation_is_bound_to_it_as_it_opens(
    runtime_for: Callable[[Callable[[FakeClock], LogUnderTest]], Runtime], pg_engine: AsyncEngine
) -> None:
    runtime = runtime_for(_stored_log)
    await _insert_workflow(pg_engine)
    chat = SystemChat(USER, "HN", SystemPurpose.WORKFLOW_EXECUTION, None, "wf_meeting")

    opened = await log_in_system_conversation(runtime.ports, chat, _notice("workflow:1"))

    assert await _heads(pg_engine) == [(opened.conversation_id, 1, "wf_meeting")]


async def test_a_first_entry_that_fails_leaves_no_conversation_behind(
    runtime_for: Callable[[Callable[[FakeClock], LogUnderTest]], Runtime], pg_engine: AsyncEngine
) -> None:
    runtime = runtime_for(_failing_log)

    with pytest.raises(RuntimeError, match="the first entry could not be logged"):
        await log_in_system_conversation(runtime.ports, _briefings(None), _notice("brief:1"))

    assert await _heads(pg_engine) == []


async def test_an_existing_system_conversation_takes_the_entry_and_none_is_opened(
    runtime_for: Callable[[Callable[[FakeClock], LogUnderTest]], Runtime], pg_engine: AsyncEngine
) -> None:
    runtime = runtime_for(_stored_log)
    first = await log_in_system_conversation(runtime.ports, _briefings(None), _notice("brief:1"))

    again = await log_in_system_conversation(
        runtime.ports, _briefings(first.conversation_id), _notice("brief:2")
    )

    assert again.conversation_id == first.conversation_id
    assert again.accepted.appended.logged.entry == _notice("brief:2")
    assert await _heads(pg_engine) == [(first.conversation_id, 2, None)]


async def test_admitting_a_workflow_fire_opens_no_conversation(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    """The fire's own entry opens it: a fire stopped after admission must leave no empty chat."""
    await make_user(USER)
    await _insert_workflow(pg_engine)
    workflow = await workflow_repository.get_for_user("wf_meeting", USER)
    assert workflow is not None
    admission_key = MagicMock(set=AsyncMock(return_value=True))
    install_runtime_ports(Runtime().ports)

    with patch.object(workflow_tasks, "redis_cache", MagicMock(client=admission_key)):
        admission = await workflow_tasks._admit_fire_to_conversation(workflow, workflow.id)

    assert admission is not None
    assert await _heads(pg_engine) == []


async def test_a_workflows_fires_share_the_one_conversation_its_first_fire_opened(
    runtime_for: Callable[[Callable[[FakeClock], LogUnderTest]], Runtime], pg_engine: AsyncEngine
) -> None:
    install_runtime_ports(runtime_for(_stored_log).ports)
    await _insert_workflow(pg_engine)
    workflow = await workflow_repository.get_for_user("wf_meeting", USER)
    assert workflow is not None

    first = await log_in_workflow_conversation(workflow, USER, _notice("workflow:1"))
    second = await log_in_workflow_conversation(workflow, USER, _notice("workflow:2"))

    assert second.conversation_id == first.conversation_id
    assert await _heads(pg_engine) == [(first.conversation_id, 2, "wf_meeting")]


async def test_a_first_entry_that_wakes_the_step_wakes_it_for_its_owner(
    runtime_for: Callable[[Callable[[FakeClock], LogUnderTest]], Runtime],
) -> None:
    runtime = runtime_for(_stored_log)

    opened = await log_in_system_conversation(runtime.ports, _briefings(None), user("m1"))

    assert set(runtime.effects.addressed) == {(opened.conversation_id, USER)}
