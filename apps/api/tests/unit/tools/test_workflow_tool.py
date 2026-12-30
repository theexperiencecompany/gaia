"""Unit tests for app.agents.tools.workflow_tool."""

from typing import Any, Literal, cast
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig
from langgraph.runtime import Runtime
import pytest

from app.agents.prompts.workflow_prompts import (
    DRAFT_READY_INSTRUCTION,
    DRAFT_TRIGGER_SETTINGS_INSTRUCTION,
)
from app.constants.error_codes import BRIEFS_OFF
from app.constants.hil import ALWAYS_ASK_TOOLS
from app.constants.integrations import IntegrationStatus
from app.constants.log_tags import LogTag
from app.constants.workflows import CREATE_DRAFTED_WORKFLOW_TOOL, WorkflowDelivery
from app.db.repositories.briefing_state import briefing_state_repository
from app.models.agent_config import home_timezone_from_config
from app.models.agent_models import run_analytics_context
from app.models.brief_settings_models import BriefingSchedule
from app.models.trigger_config import TriggerSearchResult
from app.models.workflow_models import (
    DraftedWorkflow,
    TriggerConfig,
    TriggerType,
    Workflow,
    WorkflowDocument,
    WorkflowStep,
)
from app.override.langgraph_bigtool.dynamic_tool_node import DynamicToolNode
from app.schemas.integrations.responses import MyIntegrationItem, MyIntegrationsResponse
from app.services.tools.tools_service import ListedTool

# Pre-import to break circular dependency chain:
# workflow_tool -> workflow_utils -> workflow.subagent_output -> workflow.__init__ -> service -> workflow_utils
import app.services.workflow.service  # noqa: F401  # side-effect import breaks the documented circular-dependency chain
from app.services.workflow.subagent_output import FinalizedOutput
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.context import AnalyticsContext, analytics_context
from tests.brief_schedule_helpers import NO_BRIEFS, WEEKLY_ONLY
from tests.briefing_helpers import briefs_on
from tests.helpers import drain_at_most_once_sends, emitted_log_records, last_await
from tests.tool_helpers import tool_coroutine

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
    trigger_type: Literal["manual", "scheduled", "integration"] = "manual",
    direct_create: bool = False,
) -> FinalizedOutput:
    """Return a finalized draft as the workflow assistant hands one back."""
    return FinalizedOutput(
        type="finalized",
        title=title,
        description="What it does",
        prompt="Do the thing",
        trigger_type=trigger_type,
        cron_expression="0 9 * * *" if trigger_type == "scheduled" else None,
        trigger_slug="github_pr_event" if trigger_type == "integration" else None,
        direct_create=direct_create,
    )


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

    @pytest.mark.parametrize(
        ("trigger_type", "asks_settings"), [("integration", True), ("manual", False)]
    )
    async def test_a_draft_comes_back_to_be_created_through_its_approval(
        self, trigger_type: Literal["manual", "integration"], asks_settings: bool
    ) -> None:
        from app.agents.tools.workflow_tool import create_workflow

        draft = _make_draft(title="PR digest", trigger_type=trigger_type)
        parsed = _make_parsed_result(mode="finalized", draft=draft)
        writer = _writer_mock()

        with (
            patch(f"{MODULE}.current_stream_writer", return_value=writer),
            patch(f"{MODULE}.parse_subagent_response", return_value=parsed),
            patch(f"{MODULE}.WorkflowSubagentRunner") as mock_runner,
        ):
            mock_runner.execute = AsyncMock(return_value="subagent output")
            result = await tool_coroutine(create_workflow)(
                config=_make_config(), user_request="digest my PRs", delivery=WorkflowDelivery.NOW
            )

        assert result["data"]["status"] == "drafted"
        drafted = DraftedWorkflow.model_validate(result["data"]["draft"])
        assert (drafted.title, drafted.delivery) == ("PR digest", WorkflowDelivery.NOW)
        assert drafted.trigger_config.timezone == home_timezone_from_config(_make_config()).value
        assert result["message"] == DRAFT_READY_INSTRUCTION.format(
            tool=CREATE_DRAFTED_WORKFLOW_TOOL
        ) + (DRAFT_TRIGGER_SETTINGS_INSTRUCTION if asks_settings else "")
        writer.assert_not_called()  # no card: the approval the next call asks is the card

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

            result = await tool_coroutine(create_workflow)(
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

            result = await tool_coroutine(create_workflow)(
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

            result = await tool_coroutine(create_workflow)(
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

            result = await tool_coroutine(create_workflow)(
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

            result = await tool_coroutine(create_workflow)(
                config=_make_config(),
                user_request="make a workflow",
                delivery=WorkflowDelivery.NOW,
            )

        assert result["success"] is False
        assert result["error"] == "subagent_failed"

    async def test_direct_creation_success(self) -> None:
        """Direct creation of simple workflows bypasses confirmation."""
        from app.agents.tools.workflow_tool import create_workflow

        draft = _make_draft(trigger_type="scheduled", direct_create=True)
        parsed = _make_parsed_result(mode="finalized", draft=draft)
        direct_result = {"success": True, "data": {"id": "wf-new"}}

        with (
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

            config = _make_config()
            config["configurable"]["conversation_id"] = "conv-from-chat"
            result = await tool_coroutine(create_workflow)(
                config=config,
                user_request="run daily at 9am",
                delivery=WorkflowDelivery.NOW,
            )

        assert result == direct_result
        assert last_await(mock_direct).kwargs["delivery"] is WorkflowDelivery.NOW
        assert last_await(mock_direct).kwargs["source_conversation_id"] == "conv-from-chat"

    async def test_direct_creation_fallback_to_draft(self) -> None:
        """When direct creation fails, falls back to streaming draft."""
        from app.agents.tools.workflow_tool import create_workflow

        draft = _make_draft(title="Divorce paperwork", direct_create=True)
        parsed = _make_parsed_result(mode="finalized", draft=draft)

        with (
            emitted_log_records() as records,
            patch(f"{MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{MODULE}.parse_subagent_response", return_value=parsed),
            patch(f"{MODULE}.WorkflowSubagentRunner") as mock_runner,
            patch(f"{MODULE}.can_create_directly", return_value=True),
            patch(
                f"{MODULE}.create_workflow_directly",
                new_callable=AsyncMock,
                return_value=None,
            ) as mock_direct,
        ):
            writer = _writer_mock()
            mock_writer_factory.return_value = writer
            mock_runner.execute = AsyncMock(return_value="output")

            result = await tool_coroutine(create_workflow)(
                config=_make_config(),
                user_request="run daily",
                delivery=WorkflowDelivery.NOW,
            )

        assert result["success"] is True
        assert result["data"]["status"] == "drafted"
        mock_direct.assert_awaited_once()
        assert any(r["message"].endswith("create_workflow: drafted") for r in records)
        assert "Divorce paperwork" not in str(records)


class TestCreateDraftedWorkflow:
    """The gated call a draft is created through, with the draft's fields as its args."""

    def test_its_args_are_the_drafted_workflow(self) -> None:
        from app.agents.tools.workflow_tool import create_drafted_workflow

        assert create_drafted_workflow.args_schema is DraftedWorkflow
        assert CREATE_DRAFTED_WORKFLOW_TOOL in ALWAYS_ASK_TOOLS

    async def test_running_it_creates_the_drafted_workflow(self) -> None:
        from app.agents.tools.workflow_tool import create_drafted_workflow

        config = _make_config()
        config["configurable"]["conversation_id"] = "conv-src"
        created = {"success": True, "data": {"status": "created", "workflow_id": "wf-1"}}
        writer = _writer_mock()
        with (
            patch(f"{MODULE}.current_stream_writer", return_value=writer),
            patch(f"{MODULE}.create_drafted", new_callable=AsyncMock, return_value=created) as make,
        ):
            result = await tool_coroutine(create_drafted_workflow)(
                config=config,
                title="Morning digest",
                prompt="Summarize my unread email",
                trigger_config={"type": "schedule", "cron_expression": "0 9 * * *"},
                delivery="brief",
            )

        assert result == created
        drafted, user_id, wrote_to, user_timezone = last_await(make).args
        assert last_await(make).kwargs == {"source_conversation_id": "conv-src"}
        assert isinstance(drafted, DraftedWorkflow)
        assert (user_id, wrote_to) == (FAKE_USER_ID, writer)
        assert user_timezone == home_timezone_from_config(_make_config()).value
        assert (drafted.title, drafted.trigger_config.cron_expression) == (
            "Morning digest",
            "0 9 * * *",
        )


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

            result = await tool_coroutine(get_workflow)(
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

            result = await tool_coroutine(get_workflow)(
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

            result = await tool_coroutine(get_workflow)(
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

            result = await tool_coroutine(execute_workflow)(
                config=_make_config(),
                workflow_id="wf-1",
            )

        assert result["success"] is True
        assert result["data"]["execution_id"] == "exec-1"

    @pytest.mark.regression
    async def test_a_run_the_agent_starts_is_counted_as_the_agents_not_the_users(
        self, posthog_events: list[dict[str, Any]]
    ) -> None:
        from app.agents.tools.workflow_tool import execute_workflow

        workflow = Workflow(
            id="wf-1",
            user_id=FAKE_USER_ID,
            title="Weekly report",
            description="",
            prompt="Send the report",
            delivery=WorkflowDelivery.NOW,
            steps=[WorkflowStep(id="step_0", title="Send", description="Send it")],
            trigger_config=TriggerConfig(type=TriggerType.MANUAL),
        )
        users_request = AnalyticsContext(
            attribution=Attribution(
                actor=Actor.USER, trigger=Trigger.INTERACTIVE, surface=EntrySurface.WEB
            )
        )
        with (
            analytics_context(users_request),
            patch(f"{MODULE}.current_stream_writer", return_value=_writer_mock()),
            patch(
                "app.services.workflow.service.WorkflowService.get_workflow",
                new=AsyncMock(return_value=workflow),
            ),
            patch(
                "app.services.workflow.service.workflow_repository.touch",
                new=AsyncMock(return_value=WorkflowDocument(**workflow.model_dump())),
            ),
            patch(
                "app.services.workflow.service.WorkflowQueueService.queue_workflow_execution",
                new=AsyncMock(return_value=True),
            ),
        ):
            config = RunnableConfig(
                configurable={
                    **_make_config()["configurable"],
                    "analytics_context": run_analytics_context({}).model_dump(mode="json"),
                }
            )
            call = {
                "name": "execute_workflow",
                "args": {"workflow_id": "wf-1"},
                "id": "c1",
                "type": "tool_call",
            }
            state: dict[str, Any] = {"messages": [AIMessage(content="", tool_calls=[call])]}
            result = await DynamicToolNode({"execute_workflow": execute_workflow})._afunc(
                state, config, Runtime()
            )
        await drain_at_most_once_sends()

        (message,) = result["messages"]
        assert message.status == "success"
        [counted] = [e for e in posthog_events if e["event"] == "workflow:executed"]
        assert counted["distinct_id"] == FAKE_USER_ID
        assert counted["properties"]["actor"] == "agent"
        assert [e for e in posthog_events if e["event"] == "user:active"] == []

    async def test_execution_failure(self) -> None:
        """Execution failure returns error."""
        from app.agents.tools.workflow_tool import execute_workflow

        with (
            patch(f"{MODULE}.current_stream_writer") as mock_writer_factory,
            patch(f"{MODULE}.WorkflowService") as mock_service,
        ):
            mock_writer_factory.return_value = _writer_mock()
            mock_service.execute_workflow = AsyncMock(side_effect=Exception("Workflow disabled"))

            result = await tool_coroutine(execute_workflow)(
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

            result = await tool_coroutine(search_triggers)(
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
            mock_trigger_svc.search = AsyncMock(side_effect=Exception("vector store unavailable"))

            result = await tool_coroutine(search_triggers)(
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

            result = await tool_coroutine(list_workflows)(config=_make_config())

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

            result = await tool_coroutine(list_workflows)(config=_make_config())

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

        kwargs = last_await(mock_runner.execute).kwargs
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
# Tests: the workflow assistant's integration discovery tools
# ---------------------------------------------------------------------------


class TestSubagentWorkflowTools:
    """The workflow assistant reuses the executor's integration finder."""

    def test_the_subagent_gets_exactly_the_expected_tools(self) -> None:
        from app.agents.tools import workflow_shared_tools

        names = {t.name for t in workflow_shared_tools.SUBAGENT_WORKFLOW_TOOLS}

        assert names == {
            "search_triggers",
            "list_workflows",
            "find_integrations",
            "search_integration_tools",
        }

    def test_find_integrations_is_the_executors_tool_object(self) -> None:
        from app.agents.tools import integration_tool, workflow_shared_tools

        assert integration_tool.find_integrations in workflow_shared_tools.SUBAGENT_WORKFLOW_TOOLS

    @pytest.mark.parametrize("removed", ["get_my_integrations", "search_integrations"])
    def test_the_replaced_discovery_tools_are_gone(self, removed: str) -> None:
        from app.agents.tools import workflow_shared_tools

        assert not hasattr(workflow_shared_tools, removed)
        assert removed not in workflow_shared_tools.__all__


class TestSearchIntegrationTools:
    """Tests for the search_integration_tools shared tool."""

    async def test_an_unknown_integration_points_to_find_integrations(self) -> None:
        from app.agents.tools.workflow_shared_tools import search_integration_tools

        mine = MyIntegrationsResponse(
            integrations=[
                MyIntegrationItem(
                    id="gmail",
                    name="Gmail",
                    description="Email",
                    category="productivity",
                    source="platform",
                    managed_by="composio",
                    status="not_connected",
                )
            ]
        )
        with patch(f"{SHARED_MODULE}.fetch_my_integrations", AsyncMock(return_value=mine)):
            result = await cast(Any, search_integration_tools).coroutine(
                config=_make_config(), integration_id="splitwise"
            )

        assert result["success"] is False
        assert result["error"] == "not_found"
        assert "Use find_integrations to find the right id." in result["message"]

    async def test_a_matched_integration_lists_its_tools_filtered_by_query(self) -> None:
        from app.agents.tools.workflow_shared_tools import search_integration_tools

        mine = MyIntegrationsResponse(
            integrations=[
                MyIntegrationItem(
                    id="gmail",
                    name="Gmail",
                    description="Email",
                    category="productivity",
                    source="platform",
                    managed_by="composio",
                    status=IntegrationStatus.CONNECTED,
                )
            ]
        )
        tool_list = AsyncMock(
            return_value=[
                ListedTool(name="GMAIL_SEND", description="Send an email", rules=()),
                ListedTool(name="GMAIL_LABEL", description="Tag a thread", rules=()),
            ]
        )
        with (
            patch(f"{SHARED_MODULE}.fetch_my_integrations", AsyncMock(return_value=mine)),
            patch(f"{SHARED_MODULE}.list_integration_tools", tool_list),
        ):
            result = await cast(Any, search_integration_tools).coroutine(
                config=_make_config(), integration_id=" GMAIL ", query="send"
            )

        tool_list.assert_awaited_once_with("gmail")
        assert result["data"] == {
            "integration_id": "gmail",
            "integration_name": "Gmail",
            "connected": True,
            "tools": [{"name": "GMAIL_SEND", "description": "Send an email"}],
            "truncated": False,
        }

    async def test_a_query_alone_searches_each_connected_integrations_own_tools(self) -> None:
        from app.agents.tools.workflow_shared_tools import search_integration_tools

        def item(integration_id: str, status: IntegrationStatus) -> MyIntegrationItem:
            return MyIntegrationItem(
                id=integration_id,
                name=integration_id.title(),
                description="",
                category="productivity",
                source="platform",
                managed_by="composio",
                status=status,
            )

        mine = MyIntegrationsResponse(
            integrations=[
                item("gmail", IntegrationStatus.CONNECTED),
                item("notion", IntegrationStatus.CONNECTED),
                item("slack", IntegrationStatus.CREATED),
            ]
        )
        listed = {
            "gmail": [ListedTool(name="GMAIL_SEND", description="Send an email", rules=())],
            "notion": [ListedTool(name="NOTION_SEND_PAGE", description="Send a page", rules=())],
        }

        async def tool_list(integration_id: str) -> list[ListedTool]:
            return listed[integration_id]

        with (
            patch(f"{SHARED_MODULE}.fetch_my_integrations", AsyncMock(return_value=mine)),
            patch(f"{SHARED_MODULE}.list_integration_tools", tool_list),
        ):
            result = await cast(Any, search_integration_tools).coroutine(
                config=_make_config(), query="send"
            )

        assert [(t["integration_id"], t["name"]) for t in result["data"]["tools"]] == [
            ("gmail", "GMAIL_SEND"),
            ("notion", "NOTION_SEND_PAGE"),
        ]
