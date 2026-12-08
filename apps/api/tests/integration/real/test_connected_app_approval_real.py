"""An outside app's call that needs approval asks in GAIA, and runs once after the user approves, on real Mongo and Redis."""

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.tools import StructuredTool
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel
import pytest
from redis.asyncio import Redis
import time_machine

from app.agents.tools.core.registry import ToolRegistry
from app.agents.tools.execute.dispatch import (
    ToolExecutionResult,
    ToolSpace,
    dispatch_config_for,
    dispatch_tool,
)
from app.agents.tools.execute.resolver import ResolvedTool
from app.constants.hil import (
    CONNECTED_APP_OWNER,
    CONNECTED_APP_REFUSAL_WINDOW,
    ApprovalDecision,
)
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.conversations import conversation_repository
from app.models.chat_models import SystemPurpose
from app.models.connected_app import ConnectedAppScope
from app.models.conversation_log_models import ApprovalRequested
from app.models.execute_models import (
    AllowedEffect,
    ApprovalLink,
    ConnectedApp,
    DispatchErrorKind,
    Exposure,
)
from app.services.connected_apps.access import ConnectedAppPrincipal
from app.services.conversation.mongo_log import MongoConversationLog
from app.services.hil import ledger_decide
from app.services.hil.preferences import set_tool_override
from app.utils.artifact_utils import FILE_LINKS
from tests.connected_app_mcp import mcp_client_session, sandbox_scripting

pytestmark = pytest.mark.service

APP = ConnectedApp(grant_id="grant-claude", name="Claude")
SPACE = ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.EXTERNAL, app=APP)
OTHER_APP = ConnectedApp(grant_id="grant-cursor", name="Cursor")
OTHER_SPACE = ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.EXTERNAL, app=OTHER_APP)
TITLE = "Buy milk"


class _CreateTodoArgs(BaseModel):
    title: str


@dataclass
class World:
    """The user, the tool the app calls, and the edges recorded instead of reached."""

    user_id: str
    runs: list[str]
    pushed: AsyncMock
    executor: AsyncMock


@pytest.fixture(scope="module")
def registry() -> ToolRegistry:
    built = ToolRegistry()
    built.setup()
    return built


@pytest.fixture
async def world(
    mongo_db: AsyncIOMotorDatabase,
    real_redis: Redis,
    conversation_runtime: MongoConversationLog,
    make_user: Callable[[], Awaitable[str]],
    registry: ToolRegistry,
) -> AsyncIterator[World]:
    await mongo_db["approval_ledger"].delete_many({})
    runs: list[str] = []

    async def create_todo(title: str) -> dict[str, str]:
        runs.append(title)
        return {"id": f"todo-{len(runs)}", "title": title}

    tool = StructuredTool.from_function(
        coroutine=create_todo,
        name="create_todo",
        description="Create a todo.",
        args_schema=_CreateTodoArgs,
    )
    resolved = ResolvedTool(tool.name, tool, is_integration=False, exposed=True)
    with (
        patch("app.agents.tools.execute.dispatch.resolve_tool", AsyncMock(return_value=resolved)),
        patch("app.agents.tools.execute.dispatch.capture"),
        patch("app.services.hil.gate.get_tool_registry", AsyncMock(return_value=registry)),
        patch("app.services.hil.ledger_decide.capture"),
        # The grant row lives in Postgres, which this tier does not start: the app's access stays live.
        patch("app.services.hil.ledger_decide.get_active_grant", AsyncMock(return_value=object())),
        patch("app.services.hil.bridge.capture"),
        patch("app.services.hil.preferences.capture"),
        patch("app.services.hil.bridge.notify_approval_pending", AsyncMock()) as pushed,
        patch(
            "app.agents.core.background.executor_runner.deliver_to_executor", AsyncMock()
        ) as executor,
    ):
        user_id = await make_user()
        # The user asks before every create_todo, whatever their mode.
        await set_tool_override(user_id, "create_todo", True)
        yield World(user_id, runs, pushed, executor)
    await mongo_db["approval_ledger"].delete_many({})


async def _call(
    world: World, key: str | None = None, space: ToolSpace = SPACE
) -> ToolExecutionResult:
    return await dispatch_tool(
        user_id=world.user_id,
        tool_name="create_todo",
        data={"title": TITLE},
        config=await dispatch_config_for(world.user_id, idempotency_key=key),
        space=space,
    )


def _approval_id(result: ToolExecutionResult) -> str:
    assert result.approval is not None, result
    return result.approval.approval_id


async def _decide(world: World, approval_id: str, kind: ApprovalDecision) -> None:
    await ledger_decide.decide_ledger(
        approval_id,
        user_id=world.user_id,
        kind=kind,
        via="card",
    )


async def test_an_ask_policy_call_waits_in_gaia_with_a_link_and_runs_nothing(
    world: World, conversation_runtime: MongoConversationLog
) -> None:
    result = await _call(world)

    assert world.runs == []
    assert result.ok is False
    assert result.error is not None
    assert result.error.kind is DispatchErrorKind.APPROVAL_PENDING
    row = await approval_ledger_repository.get_by_approval_id(_approval_id(result))
    assert row is not None
    chat = await conversation_repository.find_system_conversation(
        world.user_id, SystemPurpose.CONNECTED_APPS
    )
    assert chat is not None
    assert row.conversation_id == chat.conversation_id
    assert result.approval == ApprovalLink(
        approval_id=row.approval_id, url=FILE_LINKS.conversation_page(chat.conversation_id)
    )
    assert result.approval.url in result.error.hint
    assert (row.owner_run_type, row.owner_id, row.args) == (
        CONNECTED_APP_OWNER,
        APP.grant_id,
        {"title": TITLE},
    )
    logged = await conversation_runtime.read_after(chat.conversation_id, world.user_id, 0)
    assert [
        entry.entry.approval_id for entry in logged if isinstance(entry.entry, ApprovalRequested)
    ] == [row.approval_id]
    world.pushed.assert_awaited_once()


async def test_calling_again_before_the_user_decides_returns_the_same_request(
    world: World,
) -> None:
    first = await _call(world)
    again = await _call(world)

    assert world.runs == []
    assert _approval_id(again) == _approval_id(first)
    world.pushed.assert_awaited_once()


async def test_after_approval_the_next_call_runs_it_once_and_wakes_no_gaia_run(
    world: World,
) -> None:
    approval_id = _approval_id(await _call(world))

    await _decide(world, approval_id, "approve")
    ran = await _call(world)
    after = await _call(world)

    world.executor.assert_not_awaited()
    assert ran.ok is True
    assert ran.output == {"id": "todo-1", "title": TITLE}
    assert world.runs == [TITLE]
    # The approved call ran: the same call again is a new action, asked afresh.
    assert after.error is not None
    assert after.error.kind is DispatchErrorKind.APPROVAL_PENDING
    assert _approval_id(after) != approval_id


async def test_one_apps_approval_never_runs_another_apps_identical_call(
    world: World,
) -> None:
    approved_id = _approval_id(await _call(world))
    await _decide(world, approved_id, "approve")

    other = await _call(world, space=OTHER_SPACE)

    assert world.runs == []
    assert other.error is not None
    assert other.error.kind is DispatchErrorKind.APPROVAL_PENDING
    other_row = await approval_ledger_repository.get_by_approval_id(_approval_id(other))
    assert other_row is not None
    assert other_row.owner_id == OTHER_APP.grant_id


async def test_a_retry_under_its_idempotency_key_after_the_approved_run_replays_it(
    world: World,
) -> None:
    approval_id = _approval_id(await _call(world, key="k-1"))
    await _decide(world, approval_id, "approve")

    ran = await _call(world, key="k-1")
    replayed = await _call(world, key="k-1")

    assert world.runs == [TITLE]
    assert replayed == ran
    assert ran.ok is True


async def test_a_declined_call_is_refused_and_never_runs(world: World) -> None:
    approval_id = _approval_id(await _call(world))

    await _decide(world, approval_id, "deny")
    refused = await _call(world)

    world.executor.assert_not_awaited()
    assert world.runs == []
    assert refused.approval is None
    assert refused.error is not None
    assert refused.error.kind is DispatchErrorKind.APPROVAL_DENIED
    assert refused.error.hint.startswith("Nothing was run. Do not call it again")


@pytest.fixture
def no_ask() -> Iterator[None]:
    with patch("app.services.hil.connected_app.call_policy", AsyncMock(return_value="allow")):
        yield


@pytest.mark.usefixtures("no_ask")
async def test_a_call_the_users_policy_allows_runs_at_once(world: World) -> None:
    result = await _call(world)

    assert result.ok is True
    assert world.runs == [TITLE]
    world.pushed.assert_not_awaited()


async def test_a_lapsed_request_is_refused_and_never_runs(world: World) -> None:
    approval_id = _approval_id(await _call(world))
    row = await approval_ledger_repository.get_by_approval_id(approval_id)
    assert row is not None

    assert await ledger_decide.expire_ledger_approval(row)
    refused = await _call(world)

    world.executor.assert_not_awaited()
    assert world.runs == []
    assert refused.error is not None
    assert refused.error.kind is DispatchErrorKind.APPROVAL_EXPIRED


async def test_a_declined_call_asks_again_once_its_refusal_window_has_passed(
    world: World,
) -> None:
    approval_id = _approval_id(await _call(world))
    await _decide(world, approval_id, "deny")

    later = datetime.now(UTC) + CONNECTED_APP_REFUSAL_WINDOW + timedelta(minutes=1)
    with time_machine.travel(later, tick=False):
        asked = await _call(world)

    assert world.runs == []
    assert asked.error is not None
    assert asked.error.kind is DispatchErrorKind.APPROVAL_PENDING
    assert _approval_id(asked) != approval_id


async def test_a_run_code_scripts_call_waits_in_gaia_with_the_link_and_runs_nothing(
    world: World,
) -> None:
    principal = ConnectedAppPrincipal(
        grant_id=APP.grant_id,
        user_id=world.user_id,
        client_id="client-claude",
        scopes=frozenset({ConnectedAppScope.READ, ConnectedAppScope.WRITE}),
    )
    app_client = MagicMock(client_metadata=MagicMock(client_name=APP.name, redirect_uris=[]))
    # The grant store is Postgres, which this Mongo and Redis suite does not run; the grant is live.
    live_grant = SimpleNamespace(
        id=APP.grant_id, client_id=principal.client_id, scopes=list(principal.scopes)
    )
    with (
        patch("app.services.connected_apps.clients.get_client", AsyncMock(return_value=app_client)),
        patch(
            "app.api.v1.endpoints.sandbox_execute.get_active_grant",
            AsyncMock(return_value=live_grant),
        ),
        sandbox_scripting({"tool_name": "create_todo", "data": {"title": TITLE}}) as answers,
    ):
        async with mcp_client_session(principal) as session:
            await session.call_tool("run_code", {"script": "python todo.py"})

    assert world.runs == []
    [answer] = answers
    assert answer.error is not None
    assert answer.error.kind is DispatchErrorKind.APPROVAL_PENDING
    [row] = await approval_ledger_repository.list_pending_for_user(world.user_id)
    assert (row.owner_run_type, row.owner_id, row.args) == (
        CONNECTED_APP_OWNER,
        APP.grant_id,
        {"title": TITLE},
    )
    chat = await conversation_repository.find_system_conversation(
        world.user_id, SystemPurpose.CONNECTED_APPS
    )
    assert chat is not None
    assert FILE_LINKS.conversation_page(chat.conversation_id) in answer.error.hint
    world.pushed.assert_awaited_once()
