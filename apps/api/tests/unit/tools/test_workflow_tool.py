"""Unit tests for app.agents.tools.workflow_tool."""

from typing import Any, Literal, cast
from unittest.mock import ANY, AsyncMock, MagicMock, patch
from uuid import UUID

import pytest

from app.constants.error_codes import BRIEFS_OFF
from app.constants.integrations import (
    MAX_INTEGRATION_SEARCH_RESULTS,
    MAX_MY_INTEGRATIONS_RESULTS,
    IntegrationStatus,
)
from app.constants.log_tags import LogTag
from app.constants.waits import WaitCondition
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.briefing_state import briefing_state_repository
from app.models.brief_settings_models import BriefingSchedule
from app.models.trigger_config import TriggerSearchResult
from app.models.workflow_card_models import WorkflowDraftData
from app.models.workflow_models import TriggerType
from app.schemas.integrations.responses import (
    CommunityIntegrationItem,
    MyIntegrationItem,
    MyIntegrationsResponse,
)

# Pre-import to break circular dependency chain:
# workflow_tool -> workflow_utils -> workflow.subagent_output -> workflow.__init__ -> service -> workflow_utils
import app.services.workflow.service  # noqa: F401  # side-effect import breaks the documented circular-dependency chain
from shared.py.analytics import UserId
from shared.py.analytics.catalog.workflows import WorkflowCreated
from tests.brief_schedule_helpers import NO_BRIEFS, WEEKLY_ONLY
from tests.briefing_helpers import briefs_on
from tests.helpers import captured_wide_event

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

FAKE_USER_ID = "507f1f77bcf86cd799439011"

MODULE = "app.agents.tools.workflow_tool"
SHARED_MODULE = "app.agents.tools.workflow_shared_tools"


def _make_config(
    user_id: str = FAKE_USER_ID,
    thread_id: str = "thread-123",
    user_name: str = "Test User",
    user_timezone: str = "+05:30",
) -> dict[str, Any]:
    """Return a minimal RunnableConfig with configurable fields."""
    return {
        "configurable": {
            "user_id": user_id,
            "thread_id": thread_id,
            "user_name": user_name,
            "user_timezone": user_timezone,
        },
        "metadata": {"user_id": user_id},
    }


def _make_config_no_user() -> dict[str, Any]:
    return {"configurable": {}, "metadata": {}}


def _writer_mock() -> MagicMock:
    return MagicMock()


def _make_parsed_result(
    mode: str = "finalized",
    draft: Any = None,
    message: str | None = None,
    parse_error: str | None = None,
) -> MagicMock:
    """Create a mock ParsedSubagentResult."""
    result = MagicMock()
    result.mode = mode
    result.draft = draft
    result.message = message
    result.parse_error = parse_error
    return result


def _make_draft(
    title: str = "Test Workflow",
    trigger_type: str = "manual",
    direct_create: bool = False,
) -> MagicMock:
    """Create a mock FinalizedOutput draft."""
    draft = MagicMock()
    draft.title = title
    draft.trigger_type = trigger_type
    draft.direct_create = direct_create
    draft.to_card.return_value = WorkflowDraftData(
        suggested_title=title,
        suggested_description="",
        prompt="",
        trigger_type=TriggerType.MANUAL,
        trigger_slug=None,
        integration_ids=[],
        cron_expression=None,
        runs_only_when=None,
        direct_create=direct_create,
        delivery=WorkflowDelivery.NOW,
        draft_id="draft-1",
    )
    return draft


def _make_workflow_mock(**overrides: Any) -> MagicMock:
    """Create a mock workflow object."""
    defaults: dict[str, Any] = {
        "id": "wf-1",
        "title": "My Workflow",
        "description": "A workflow",
        "trigger_config": MagicMock(type="manual"),
        "activated": True,
        "steps": [MagicMock(), MagicMock()],
        "total_executions": 5,
    }
    defaults.update(overrides)
    mock = MagicMock()
    for key, val in defaults.items():
        setattr(mock, key, val)
    mock.model_dump.return_value = {k: v for k, v in defaults.items()}
    return mock


# ---------------------------------------------------------------------------
# Tests: create_workflow
# ---------------------------------------------------------------------------


class TestCreateWorkflow:
    """Tests for the create_workflow tool."""

    async def test_new_mode_draft_sent(self) -> None:
        """New mode successfully returns draft_sent status."""
        from app.agents.tools.workflow_tool import create_workflow

        draft = _make_draft()
        parsed = _make_parsed_result(mode="finalized", draft=draft)

        with (
            patch(f"{MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{MODULE}.parse_subagent_response", return_value=parsed),
            patch(f"{MODULE}.WorkflowSubagentRunner") as mock_runner,
        ):
            mock_writer_factory.return_value = _writer_mock()
            mock_runner.execute = AsyncMock(return_value="subagent output")

            result = await create_workflow.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(),
                user_request="send me a summary every morning",
                delivery=WorkflowDelivery.NOW,
            )

        assert result["success"] is True
        assert result["data"]["status"] == "draft_sent"
        draft.to_card.assert_called_once_with(WorkflowDelivery.NOW, ANY)

    @pytest.mark.parametrize(("trigger_type", "waits"), [("integration", True), ("manual", False)])
    async def test_an_integration_draft_keeps_the_chat_waiting_on_its_trigger_setup(
        self, trigger_type: str, waits: bool
    ) -> None:
        from app.agents.tools.workflow_tool import create_workflow

        draft = _make_draft(title="PR digest", trigger_type=trigger_type)
        parsed = _make_parsed_result(mode="finalized", draft=draft)

        with (
            patch(f"{MODULE}.current_stream_writer", return_value=_writer_mock()),
            patch(f"{MODULE}.parse_subagent_response", return_value=parsed),
            patch(f"{MODULE}.WorkflowSubagentRunner") as mock_runner,
            patch(f"{MODULE}.wait_for_user", new_callable=AsyncMock) as wait,
        ):
            mock_runner.execute = AsyncMock(return_value="subagent output")
            await create_workflow.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(), user_request="digest my PRs", delivery=WorkflowDelivery.NOW
            )

        delivery, draft_id = draft.to_card.call_args.args
        assert delivery == WorkflowDelivery.NOW
        assert UUID(draft_id).version == 4
        if waits:
            run, user_id, condition, subject_id, name = wait.await_args.args
            assert run.thread_id == "thread-123"
            assert (user_id, condition, subject_id, name) == (
                FAKE_USER_ID,
                WaitCondition.WORKFLOW_TRIGGER_CONFIGURED,
                draft_id,
                "PR digest",
            )
        else:
            wait.assert_not_awaited()

    @pytest.mark.parametrize("briefs", [NO_BRIEFS, WEEKLY_ONLY], ids=["off", "weekly"])
    async def test_a_brief_workflow_with_no_daily_brief_is_refused_with_what_to_ask(
        self, briefs: BriefingSchedule
    ) -> None:
        """Regression: with no daily brief the agent saved a brief workflow whose results were lost."""
        from app.agents.tools.workflow_tool import create_workflow

        with (
            patch.object(briefing_state_repository, "state_for", new=briefs_on(briefs)),
            patch(f"{MODULE}.current_stream_writer", return_value=_writer_mock()),
            patch(f"{MODULE}.WorkflowSubagentRunner") as mock_runner,
        ):
            mock_runner.execute = AsyncMock()

            result = await create_workflow.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(),
                user_request="check my email every morning, put it in my brief",
                delivery=WorkflowDelivery.BRIEF,
            )

        assert result["success"] is False
        assert result["error"] == BRIEFS_OFF
        assert result["message"] == (
            "The user gets no daily brief, so this workflow's results cannot go to a "
            "brief. Ask them to pick instead: Choose Tell me now or Don't notify me, or turn "
            "on daily briefs in Settings."
        )
        mock_runner.execute.assert_not_awaited()

    async def test_new_mode_clarifying(self) -> None:
        """Clarifying mode returns the question for the user."""
        from app.agents.tools.workflow_tool import create_workflow

        parsed = _make_parsed_result(mode="clarifying", message="What time should it run?")

        with (
            patch(f"{MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{MODULE}.parse_subagent_response", return_value=parsed),
            patch(f"{MODULE}.WorkflowSubagentRunner") as mock_runner,
        ):
            mock_writer_factory.return_value = _writer_mock()
            mock_runner.execute = AsyncMock(return_value="output")

            result = await create_workflow.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(),
                user_request="create a workflow",
                delivery=WorkflowDelivery.NOW,
            )

        assert result["success"] is True
        assert result["data"]["status"] == "clarifying"
        assert "What time should it run?" in result["data"]["question"]

    async def test_new_mode_parse_error(self) -> None:
        """Parse error from subagent is handled gracefully."""
        from app.agents.tools.workflow_tool import create_workflow

        parsed = _make_parsed_result(mode="parse_error", parse_error="Invalid JSON")

        with (
            patch(f"{MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{MODULE}.parse_subagent_response", return_value=parsed),
            patch(f"{MODULE}.WorkflowSubagentRunner") as mock_runner,
        ):
            mock_writer_factory.return_value = _writer_mock()
            mock_runner.execute = AsyncMock(return_value="output")

            result = await create_workflow.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(),
                user_request="create workflow",
                delivery=WorkflowDelivery.NOW,
            )

        assert result["success"] is False
        assert result["error"] == "parse_error"

    async def test_new_mode_empty_request(self) -> None:
        """Empty user_request returns missing_request error."""
        from app.agents.tools.workflow_tool import create_workflow

        with patch(f"{MODULE}.current_stream_writer") as mock_writer_factory:
            mock_writer_factory.return_value = _writer_mock()

            result = await create_workflow.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(),
                user_request="",
                delivery=WorkflowDelivery.NOW,
            )

        assert result["success"] is False
        assert result["error"] == "missing_request"

    async def test_subagent_exception(self) -> None:
        """Subagent runner exception returns error."""
        from app.agents.tools.workflow_tool import create_workflow

        with (
            patch(f"{MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{MODULE}.WorkflowSubagentRunner") as mock_runner,
        ):
            mock_writer_factory.return_value = _writer_mock()
            mock_runner.execute = AsyncMock(side_effect=Exception("Runner crashed"))

            result = await create_workflow.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(),
                user_request="make a workflow",
                delivery=WorkflowDelivery.NOW,
            )

        assert result["success"] is False
        assert result["error"] == "subagent_failed"

    async def test_direct_creation_success(self) -> None:
        """Direct creation of simple workflows bypasses confirmation."""
        from app.agents.tools.workflow_tool import create_workflow

        draft = _make_draft(direct_create=True)
        draft.backend_trigger_type = TriggerType.SCHEDULE
        parsed = _make_parsed_result(mode="finalized", draft=draft)
        direct_result = {"success": True, "data": {"id": "wf-new"}}

        with (
            patch(f"{MODULE}.capture") as capture,
            patch(f"{MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{MODULE}.parse_subagent_response", return_value=parsed),
            patch(f"{MODULE}.WorkflowSubagentRunner") as mock_runner,
            patch(f"{MODULE}.can_create_directly", return_value=True),
            patch(
                f"{MODULE}.create_workflow_directly",
                new_callable=AsyncMock,
                return_value=direct_result,
            ) as mock_direct,
        ):
            mock_writer_factory.return_value = _writer_mock()
            mock_runner.execute = AsyncMock(return_value="output")

            result = await create_workflow.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(),
                user_request="run daily at 9am",
                delivery=WorkflowDelivery.NOW,
            )

        assert result == direct_result
        assert mock_direct.await_args.kwargs["delivery"] is WorkflowDelivery.NOW
        capture.assert_called_once_with(
            UserId(FAKE_USER_ID),
            WorkflowCreated(origin="chat_agent", trigger_type="schedule", delivery="now"),
        )

    async def test_direct_creation_fallback_to_draft(self) -> None:
        """When direct creation fails, falls back to streaming draft."""
        from app.agents.tools.workflow_tool import create_workflow

        draft = _make_draft(direct_create=True)
        parsed = _make_parsed_result(mode="finalized", draft=draft)

        with (
            patch(f"{MODULE}.capture") as capture,
            patch(f"{MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{MODULE}.parse_subagent_response", return_value=parsed),
            patch(f"{MODULE}.WorkflowSubagentRunner") as mock_runner,
            patch(f"{MODULE}.can_create_directly", return_value=True),
            patch(
                f"{MODULE}.create_workflow_directly",
                new_callable=AsyncMock,
                return_value=None,
            ),
        ):
            writer = _writer_mock()
            mock_writer_factory.return_value = writer
            mock_runner.execute = AsyncMock(return_value="output")

            result = await create_workflow.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(),
                user_request="run daily",
                delivery=WorkflowDelivery.NOW,
            )

        assert result["success"] is True
        assert result["data"]["status"] == "draft_sent"
        draft.to_card.assert_called_once_with(WorkflowDelivery.NOW, ANY)
        capture.assert_not_called()  # the confirmed draft is counted by POST /workflows


# ---------------------------------------------------------------------------
# Tests: get_workflow
# ---------------------------------------------------------------------------


class TestGetWorkflow:
    """Tests for the get_workflow tool."""

    async def test_happy_path(self) -> None:
        """Successfully retrieves a workflow."""
        from app.agents.tools.workflow_tool import get_workflow

        workflow = _make_workflow_mock()

        with (
            patch(f"{MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{MODULE}.WorkflowService") as mock_service,
        ):
            writer = _writer_mock()
            mock_writer_factory.return_value = writer
            mock_service.get_workflow = AsyncMock(return_value=workflow)

            result = await get_workflow.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(),
                workflow_id="wf-1",
            )

        assert result["success"] is True

    async def test_not_found(self) -> None:
        """Returns error when workflow not found."""
        from app.agents.tools.workflow_tool import get_workflow

        with (
            patch(f"{MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{MODULE}.WorkflowService") as mock_service,
        ):
            mock_writer_factory.return_value = _writer_mock()
            mock_service.get_workflow = AsyncMock(return_value=None)

            result = await get_workflow.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(),
                workflow_id="wf-nonexistent",
            )

        assert result["success"] is False
        assert result["error"] == "not_found"

    async def test_service_error(self) -> None:
        """Service exception returns fetch_failed error."""
        from app.agents.tools.workflow_tool import get_workflow

        with (
            patch(f"{MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{MODULE}.WorkflowService") as mock_service,
        ):
            mock_writer_factory.return_value = _writer_mock()
            mock_service.get_workflow = AsyncMock(side_effect=Exception("DB timeout"))

            result = await get_workflow.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(),
                workflow_id="wf-1",
            )

        assert result["success"] is False
        assert result["error"] == "fetch_failed"


# ---------------------------------------------------------------------------
# Tests: execute_workflow
# ---------------------------------------------------------------------------


class TestExecuteWorkflow:
    """Tests for the execute_workflow tool."""

    async def test_happy_path(self) -> None:
        """Successfully starts workflow execution."""
        from app.agents.tools.workflow_tool import execute_workflow

        exec_result = MagicMock()
        exec_result.execution_id = "exec-1"
        exec_result.message = "Workflow started"

        with (
            patch(f"{MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{MODULE}.WorkflowService") as mock_service,
        ):
            writer = _writer_mock()
            mock_writer_factory.return_value = writer
            mock_service.execute_workflow = AsyncMock(return_value=exec_result)

            result = await execute_workflow.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(),
                workflow_id="wf-1",
            )

        assert result["success"] is True
        assert result["data"]["execution_id"] == "exec-1"

    async def test_execution_failure(self) -> None:
        """Execution failure returns error."""
        from app.agents.tools.workflow_tool import execute_workflow

        with (
            patch(f"{MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{MODULE}.WorkflowService") as mock_service,
        ):
            mock_writer_factory.return_value = _writer_mock()
            mock_service.execute_workflow = AsyncMock(side_effect=Exception("Workflow disabled"))

            result = await execute_workflow.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(),
                workflow_id="wf-1",
            )

        assert result["success"] is False
        assert result["error"] == "execution_failed"


# ---------------------------------------------------------------------------
# Tests: search_triggers (shared tool)
# ---------------------------------------------------------------------------


def _trigger_result(slug: str, *, is_connected: bool) -> TriggerSearchResult:
    return TriggerSearchResult(
        trigger_slug=slug,
        trigger_name=slug,
        description=None,
        integration_id="googlecalendar",
        integration_name="Google Calendar",
        is_connected=is_connected,
        config_fields={},
    )


class TestSearchTriggers:
    """Tests for the search_triggers shared tool."""

    async def test_happy_path(self) -> None:
        """Returns triggers with connected/not-connected counts."""
        from app.agents.tools.workflow_shared_tools import search_triggers

        triggers = [
            _trigger_result("calendar_event", is_connected=True),
            _trigger_result("calendar_reminder", is_connected=True),
            _trigger_result("slack_message", is_connected=False),
        ]
        with patch(f"{SHARED_MODULE}.TriggerSearchService") as mock_trigger_svc:
            mock_trigger_svc.search = AsyncMock(return_value=triggers)

            result = await search_triggers.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(),
                query="when I get a calendar event",
            )

        assert result["success"] is True
        assert result["data"]["triggers"] == [t.model_dump(mode="json") for t in triggers]
        assert result["data"]["connected_count"] == 2
        assert result["data"]["not_connected_count"] == 1

    async def test_search_failure(self) -> None:
        """Search failure returns error."""
        from app.agents.tools.workflow_shared_tools import search_triggers

        with patch(f"{SHARED_MODULE}.TriggerSearchService") as mock_trigger_svc:
            mock_trigger_svc.search = AsyncMock(side_effect=Exception("ChromaDB unavailable"))

            result = await search_triggers.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(),
                query="test",
            )

        assert result["success"] is False
        assert result["error"] == "search_failed"


# ---------------------------------------------------------------------------
# Tests: list_workflows (shared tool)
# ---------------------------------------------------------------------------


class TestListWorkflows:
    """Tests for the list_workflows shared tool."""

    async def test_happy_path(self) -> None:
        """Returns list of workflow summaries."""
        from app.agents.tools.workflow_shared_tools import list_workflows

        workflow = _make_workflow_mock()

        with (
            patch(f"{SHARED_MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{SHARED_MODULE}.WorkflowService") as mock_service,
        ):
            writer = _writer_mock()
            mock_writer_factory.return_value = writer
            mock_service.list_workflows = AsyncMock(return_value=([workflow], 1))

            result = await list_workflows.coroutine(config=_make_config())  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        assert result["success"] is True
        assert result["data"]["total"] == 1
        assert len(result["data"]["workflows"]) == 1

    async def test_service_error(self) -> None:
        """Service error returns fetch_failed."""
        from app.agents.tools.workflow_shared_tools import list_workflows

        with (
            patch(f"{SHARED_MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{SHARED_MODULE}.WorkflowService") as mock_service,
        ):
            mock_writer_factory.return_value = _writer_mock()
            mock_service.list_workflows = AsyncMock(side_effect=Exception("Connection refused"))

            result = await list_workflows.coroutine(config=_make_config())  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        assert result["success"] is False
        assert result["error"] == "fetch_failed"


class TestCreateWorkflowPins:
    """Exact pins for the create_workflow tool's guards, logs, and wiring."""

    async def test_log_context_is_exact(self) -> None:
        from app.agents.tools.workflow_tool import create_workflow

        parsed = _make_parsed_result(mode="clarifying", message="what time of day?")
        with (
            patch(f"{MODULE}.log") as mock_log,
            patch(f"{MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{MODULE}.parse_subagent_response", return_value=parsed),
            patch(f"{MODULE}.WorkflowSubagentRunner") as mock_runner,
        ):
            mock_writer_factory.return_value = _writer_mock()
            mock_runner.execute = AsyncMock(return_value="out")
            await cast(Any, create_workflow).coroutine(
                config=_make_config(), user_request="every morning", delivery=WorkflowDelivery.NOW
            )

        mock_log.set.assert_called_once_with(tool={"name": "create_workflow", "action": "create"})
        mock_log.info.assert_any_call(f"{LogTag.TOOL} create_workflow: Executing")

    async def test_empty_whitespace_request_returns_exact_error(self) -> None:
        from app.agents.tools.workflow_tool import create_workflow

        result = await cast(Any, create_workflow).coroutine(
            config=_make_config(), user_request="   ", delivery=WorkflowDelivery.NOW
        )
        assert result["success"] is False
        assert result["error"] == "missing_request"
        assert (
            result["message"]
            == "user_request is required. Pass the user's words describing what workflow they want."
        )

    async def test_subagent_receives_the_exact_context(self) -> None:
        from app.agents.tools.workflow_tool import create_workflow

        parsed = _make_parsed_result(mode="clarifying", message="which services?")
        with (
            patch(f"{MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{MODULE}.parse_subagent_response", return_value=parsed),
            patch(f"{MODULE}.WorkflowSubagentRunner") as mock_runner,
        ):
            mock_writer_factory.return_value = writer = _writer_mock()
            mock_runner.execute = AsyncMock(return_value="out")
            await cast(Any, create_workflow).coroutine(
                config=_make_config(), user_request="daily digest", delivery=WorkflowDelivery.NOW
            )

        kwargs = mock_runner.execute.await_args.kwargs
        assert kwargs["user_id"] == "507f1f77bcf86cd799439011"
        # The subagent receives the structured task prompt with the request embedded.
        assert '"daily digest"' in kwargs["task"]
        # Every field the subagent runs on: dropping any one of them degrades the
        # workflow it drafts (wrong name in the copy, wrong schedule hour, no
        # inherited agent config) without failing anything else here.
        ctx = kwargs["context"]
        assert ctx.stream_writer is writer
        assert ctx.user_name == "Test User"
        assert ctx.user_timezone == "+05:30"
        assert ctx.base_configurable == _make_config()["configurable"]

    async def test_parsed_mode_log_carries_the_mode(self) -> None:
        from app.agents.tools.workflow_tool import create_workflow

        parsed = _make_parsed_result(mode="finalized", draft=_make_draft())
        with (
            patch(f"{MODULE}.log") as mock_log,
            patch(f"{MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{MODULE}.parse_subagent_response", return_value=parsed),
            patch(f"{MODULE}.WorkflowSubagentRunner") as mock_runner,
        ):
            mock_writer_factory.return_value = _writer_mock()
            mock_runner.execute = AsyncMock(return_value="out")
            await cast(Any, create_workflow).coroutine(
                config=_make_config(), user_request="weekly report", delivery=WorkflowDelivery.NOW
            )

        mode_logs = [c for c in mock_log.info.call_args_list if "parsed mode" in str(c.args[0])]
        assert len(mode_logs) == 1
        assert mode_logs[0].kwargs["mode"] == "finalized"


# ---------------------------------------------------------------------------
# Tests: get_my_integrations / search_integrations (shared discovery tools)
# ---------------------------------------------------------------------------


def _my_integration(
    integration_id: str,
    *,
    connected: bool = False,
    source: Literal["platform", "custom"] = "platform",
) -> MyIntegrationItem:
    """One of the user's integrations, as the shared matcher returns it."""
    return MyIntegrationItem(
        id=integration_id,
        name=integration_id.title(),
        description=f"{integration_id} description",
        category="productivity",
        source=source,
        managed_by="composio",
        status=IntegrationStatus.CONNECTED if connected else "not_connected",
        available=True,
    )


def _public_integration(integration_id: str) -> CommunityIntegrationItem:
    """One marketplace integration, as the shared matcher returns it."""
    return CommunityIntegrationItem(
        integration_id=integration_id,
        slug=integration_id,
        name=integration_id.title(),
        description=f"{integration_id} description",
        category="crm",
    )


class TestGetMyIntegrations:
    """Tests for the get_my_integrations shared tool."""

    async def test_matches_are_looked_up_for_this_user_and_query(self) -> None:
        from app.agents.tools.workflow_shared_tools import get_my_integrations

        matcher = AsyncMock(
            return_value=[_my_integration("gmail", connected=True), _my_integration("notion")]
        )
        with patch(f"{SHARED_MODULE}.match_my_integrations", matcher):
            result = await cast(Any, get_my_integrations).coroutine(
                config=_make_config(), query="email"
            )

        matcher.assert_awaited_once_with(FAKE_USER_ID, "email")
        assert result["success"] is True
        assert result["data"]["integrations"] == [
            {
                "id": "gmail",
                "name": "Gmail",
                "category": "productivity",
                "description": "gmail description",
                "connected": True,
                "source": "platform",
            },
            {
                "id": "notion",
                "name": "Notion",
                "category": "productivity",
                "description": "notion description",
                "connected": False,
                "source": "platform",
            },
        ]
        assert result["data"]["connected_count"] == 1
        assert result["data"]["truncated"] is False
        assert result["data"]["query"] == "email"

    async def test_only_the_connected_integrations_are_counted(self) -> None:
        from app.agents.tools.workflow_shared_tools import get_my_integrations

        matched = [
            _my_integration("gmail", connected=True),
            _my_integration("notion"),
            _my_integration("slack"),
        ]
        with patch(f"{SHARED_MODULE}.match_my_integrations", AsyncMock(return_value=matched)):
            result = await cast(Any, get_my_integrations).coroutine(config=_make_config())

        assert result["data"]["connected_count"] == 1

    async def test_results_are_capped_and_flagged_truncated(self) -> None:
        from app.agents.tools.workflow_shared_tools import get_my_integrations

        matched = [_my_integration(f"app-{n}") for n in range(MAX_MY_INTEGRATIONS_RESULTS + 1)]
        with patch(f"{SHARED_MODULE}.match_my_integrations", AsyncMock(return_value=matched)):
            result = await cast(Any, get_my_integrations).coroutine(config=_make_config())

        assert len(result["data"]["integrations"]) == MAX_MY_INTEGRATIONS_RESULTS
        assert result["data"]["truncated"] is True
        assert result["data"]["query"] is None

    async def test_lookup_failure_returns_fetch_failed_and_is_observable(self) -> None:
        from app.agents.tools.workflow_shared_tools import get_my_integrations

        matcher = AsyncMock(side_effect=RuntimeError("composio down"))
        with patch(f"{SHARED_MODULE}.match_my_integrations", matcher):
            async with captured_wide_event() as event:
                result = await cast(Any, get_my_integrations).coroutine(config=_make_config())

        assert result["success"] is False
        assert result["error"] == "fetch_failed"
        assert event["errors"] == [
            {
                "msg": f"{LogTag.TOOL} Error listing the user's integrations",
                "error_type": "RuntimeError",
            }
        ]


class TestSearchIntegrations:
    """Tests for the search_integrations shared tool."""

    async def test_owned_integrations_are_excluded_from_the_marketplace_search(self) -> None:
        from app.agents.tools.workflow_shared_tools import search_integrations

        owned = AsyncMock(
            return_value=MyIntegrationsResponse(
                integrations=[_my_integration("Notion"), _my_integration("gmail")]
            )
        )
        matcher = AsyncMock(return_value=[_public_integration("hubspot")])
        with (
            patch(f"{SHARED_MODULE}.fetch_my_integrations", owned),
            patch(f"{SHARED_MODULE}.match_public_integrations", matcher),
        ):
            result = await cast(Any, search_integrations).coroutine(
                config=_make_config(), query="crm"
            )

        owned.assert_awaited_once_with(FAKE_USER_ID)
        matcher.assert_awaited_once_with(
            "crm",
            exclude_ids={"Notion", "gmail"},
            limit=MAX_INTEGRATION_SEARCH_RESULTS,
        )
        assert result["success"] is True
        assert result["data"] == {
            "integrations": [
                {
                    "id": "hubspot",
                    "name": "Hubspot",
                    "category": "crm",
                    "description": "hubspot description",
                    "connected": False,
                    "source": "public",
                }
            ],
            "query": "crm",
        }

    async def test_search_failure_returns_search_failed_and_is_observable(self) -> None:
        from app.agents.tools.workflow_shared_tools import search_integrations

        owned = AsyncMock(return_value=MyIntegrationsResponse(integrations=[]))
        matcher = AsyncMock(side_effect=RuntimeError("marketplace down"))
        with (
            patch(f"{SHARED_MODULE}.fetch_my_integrations", owned),
            patch(f"{SHARED_MODULE}.match_public_integrations", matcher),
        ):
            async with captured_wide_event() as event:
                result = await cast(Any, search_integrations).coroutine(
                    config=_make_config(), query="crm"
                )

        assert result["success"] is False
        assert result["error"] == "search_failed"
        assert event["errors"] == [
            {
                "msg": f"{LogTag.TOOL} Error searching public integrations",
                "error_type": "RuntimeError",
            }
        ]
