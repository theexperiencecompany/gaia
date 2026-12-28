"""Unit tests for the workflows API endpoints (CRUD, execute/status, activate/publish, explore/community, regenerate-steps, generate-prompt)."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from httpx import AsyncClient
import pytest

from app.constants.error_codes import BRIEFS_OFF
from app.constants.log_tags import LogTag
from app.constants.public_pages import PublicPageDomain
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.errors import AlreadyExistsError
from app.models.brief_settings_models import BriefingSchedule
from app.models.payment_models import PlanType
from app.models.user_models import AuthenticatedUser
from app.models.workflow_execution_models import WorkflowExecutionsResponse
from app.models.workflow_models import (
    PromptTriggerHint,
    PublicWorkflowRow,
    PublicWorkflowsResponse,
    Workflow,
    WorkflowCreatorInfo,
    WorkflowDocument,
    WorkflowExecutionResponse,
    WorkflowStatusResponse,
)
from app.services.briefing.errors import BriefsOffError, refuse_a_missing_brief
from app.services.workflow.generation_service import (
    WorkflowPromptRequest,
    WorkflowStepGenerationError,
)
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.workflows import (
    WorkflowActivated,
    WorkflowCreated,
    WorkflowPublished,
)
from shared.py.wide_events import WorkflowContext, log
from tests.brief_schedule_helpers import NO_BRIEFS, WEEKDAYS, WEEKLY_ONLY
from tests.briefing_helpers import briefs_on
from tests.conftest import FAKE_USER
from tests.helpers import last_await, users_get

BASE_URL = "/api/v1/workflows"
_LOG = "app.api.v1.endpoints.workflows.log"
_ENFORCE_LIMIT = "app.decorators.rate_limiting.enforce_tiered_limit"


def _wide_event_users(mock_log: MagicMock) -> list[object]:
    """Every user namespace the handler stamped on the wide event."""
    return [c.kwargs["user"] for c in mock_log.set.call_args_list if "user" in c.kwargs]


# Patch targets
_WF_SERVICE = "app.api.v1.endpoints.workflows.WorkflowService"
_WF_GEN_SERVICE = "app.api.v1.endpoints.workflows.WorkflowGenerationService"
_WF_REPO = "app.api.v1.endpoints.workflows.workflow_repository"
_INVALIDATE_PAGES = "app.api.v1.endpoints.workflows.invalidate_public_pages"
_GET_EXECUTIONS = "app.api.v1.endpoints.workflows.get_executions"
_GEN_SLUG = "app.api.v1.endpoints.workflows.generate_unique_workflow_slug"
_RESET_DEFAULT = "app.api.v1.endpoints.workflows.reset_system_workflow_to_default"

# The `client` fixture's user is FREE by default, so create/execute/activate/
# from-todo 402 before the handler runs; classes exercising handler behavior
# opt into PRO through the same seam payment_service.get_cached_plan_type reads.
_GET_SUBSCRIPTION_STATUS = (
    "app.services.payments.payment_service.payment_service.get_user_subscription_status"
)


def _subscription_mock(plan_type: PlanType = PlanType.PRO) -> MagicMock:
    sub = MagicMock()
    sub.plan_type = plan_type
    return sub


@pytest.fixture(autouse=True)
def _no_real_redis_plan_cache():
    """Every test here shares FAKE_USER's id; without this a plan tier cached by one test leaks into the next via the local-Redis singleton."""
    with (
        patch(
            "app.services.payments.payment_service.redis_cache.get",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "app.services.payments.payment_service.redis_cache.set",
            new=AsyncMock(),
        ),
    ):
        yield


def _make_workflow(**overrides) -> Workflow:
    """Build a real Workflow Pydantic model instance for service mock returns."""
    base: dict = {
        "id": "wf_abc123",
        "user_id": "507f1f77bcf86cd799439011",
        "title": "My Workflow",
        "description": "A test workflow",
        "prompt": "Do the thing",
        "steps": [
            {
                "id": "step_1",
                "title": "Step 1",
                "category": "general",
                "description": "First step",
            }
        ],
        "trigger_config": {"type": "manual", "enabled": True},
        "delivery": WorkflowDelivery.NOW,
        "activated": True,
        "is_public": False,
        "slug": None,
        "total_executions": 0,
        "successful_executions": 0,
        "last_executed_at": None,
        "created_at": datetime(2025, 1, 1, tzinfo=UTC),
        "updated_at": datetime(2025, 1, 1, tzinfo=UTC),
    }
    base.update(overrides)
    return Workflow(**base)


def _make_workflow_doc(**overrides) -> WorkflowDocument:
    """Build a WorkflowDocument stand-in for repository mock returns."""
    wf = _make_workflow(**overrides)
    return WorkflowDocument(**wf.model_dump())


def _create_workflow_payload(**overrides) -> dict:
    base: dict = {
        "title": "My Workflow",
        "prompt": "Do the thing for me",
        "trigger_config": {"type": "manual", "enabled": True},
        "delivery": "now",
    }
    base.update(overrides)
    return base


# create/execute/activate/from-todo must 402 for a FREE-plan user before the
# service layer ever runs, and let a PRO-plan user through untouched.


class TestWorkflowPaidOnlyGate:
    """402 contract on the workflow endpoints that create/run work."""

    async def test_create_workflow_free_user_gets_402(self, gated_client: AsyncClient):
        with patch(f"{_WF_SERVICE}.create_workflow", new_callable=AsyncMock) as mock_create:
            response = await gated_client.post(BASE_URL, json=_create_workflow_payload())

        assert response.status_code == 402
        assert response.json()["code"] == "subscription_required"
        mock_create.assert_not_called()

    async def test_execute_workflow_free_user_gets_402(self, gated_client: AsyncClient):
        with patch(f"{_WF_SERVICE}.execute_workflow", new_callable=AsyncMock) as mock_execute:
            response = await gated_client.post(f"{BASE_URL}/wf_abc123/execute", json={})

        assert response.status_code == 402
        assert response.json()["code"] == "subscription_required"
        mock_execute.assert_not_called()

    async def test_activate_workflow_free_user_gets_402(self, gated_client: AsyncClient):
        with patch(f"{_WF_SERVICE}.activate_workflow", new_callable=AsyncMock) as mock_activate:
            response = await gated_client.post(f"{BASE_URL}/wf_abc123/activate")

        assert response.status_code == 402
        assert response.json()["code"] == "subscription_required"
        mock_activate.assert_not_called()

    async def test_create_from_todo_free_user_gets_402(self, gated_client: AsyncClient):
        with patch(f"{_WF_SERVICE}.create_workflow", new_callable=AsyncMock) as mock_create:
            response = await gated_client.post(
                f"{BASE_URL}/from-todo",
                json={"todo_id": "todo_123", "todo_title": "Buy groceries"},
            )

        assert response.status_code == 402
        assert response.json()["code"] == "subscription_required"
        mock_create.assert_not_called()

    async def test_regenerate_steps_free_user_gets_402(self, gated_client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.regenerate_workflow_steps", new_callable=AsyncMock
        ) as mock_regen:
            response = await gated_client.post(
                f"{BASE_URL}/wf_abc123/regenerate-steps",
                json={"reason": "Make it better"},
            )

        assert response.status_code == 402
        assert response.json()["code"] == "subscription_required"
        mock_regen.assert_not_called()

    async def test_generate_prompt_free_user_gets_402(self, gated_client: AsyncClient):
        with patch(
            f"{_WF_GEN_SERVICE}.generate_workflow_prompt", new_callable=AsyncMock
        ) as mock_gen:
            response = await gated_client.post(
                f"{BASE_URL}/generate-prompt",
                json={"title": "My Workflow"},
            )

        assert response.status_code == 402
        assert response.json()["code"] == "subscription_required"
        mock_gen.assert_not_called()


# ---------------------------------------------------------------------------
# POST /workflows
# ---------------------------------------------------------------------------


class TestCreateWorkflow:
    """Tests for the create workflow endpoint."""

    @pytest.fixture(autouse=True)
    def _pro_subscription(self):
        with patch(
            _GET_SUBSCRIPTION_STATUS,
            new_callable=AsyncMock,
            return_value=_subscription_mock(),
        ):
            yield

    async def test_create_workflow_returns_200(self, client: AsyncClient):
        mock_wf = _make_workflow()
        with (
            patch(
                "app.api.v1.endpoints.workflows.get_all_integrations_status",
                new_callable=AsyncMock,
                return_value={},
            ) as mock_status,
            patch(
                f"{_WF_SERVICE}.create_workflow",
                new_callable=AsyncMock,
                return_value=mock_wf,
            ),
            patch("app.api.v1.endpoints.workflows.capture") as mock_capture,
            patch("app.api.v1.endpoints.workflows.log") as mock_log,
        ):
            response = await client.post(BASE_URL, json=_create_workflow_payload())

        assert response.status_code == 200
        data = response.json()
        assert data["message"] == "Workflow created successfully"
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id),
            WorkflowCreated(
                origin="user_created",
                trigger_type="manual",
                steps_count=1,
                generated_immediately=False,
                delivery="now",
            ),
        )
        assert type(mock_capture.call_args.args[1].trigger_type) is str
        mock_log.set.assert_any_call(
            workflow=WorkflowContext(
                id="wf_abc123",
                steps_count=1,
                trigger_type="manual",
            ),
            outcome="success",
        )
        assert "My Workflow" not in str(mock_log.mock_calls)
        assert _wide_event_users(mock_log) == [{"id": FAKE_USER.user_id}]
        # integration_ids defaults from the CALLER's connected integrations.
        mock_status.assert_awaited_once_with(FAKE_USER.user_id)

    async def test_create_workflow_without_steps_captures_zero(self, client: AsyncClient):
        """A workflow with no steps reports steps_count 0, not 1."""
        mock_wf = _make_workflow(steps=[])
        with (
            patch(
                "app.api.v1.endpoints.workflows.get_all_integrations_status",
                new_callable=AsyncMock,
                return_value={},
            ),
            patch(
                f"{_WF_SERVICE}.create_workflow",
                new_callable=AsyncMock,
                return_value=mock_wf,
            ),
            patch("app.api.v1.endpoints.workflows.capture") as mock_capture,
        ):
            response = await client.post(BASE_URL, json=_create_workflow_payload())

        assert response.status_code == 200
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id),
            WorkflowCreated(
                origin="user_created",
                trigger_type="manual",
                steps_count=0,
                generated_immediately=False,
                delivery="now",
            ),
        )

    async def test_create_workflow_captures_trigger_type(self, client: AsyncClient):
        """The request's trigger_config.type is reported in the capture."""
        mock_wf = _make_workflow()
        with (
            patch(
                "app.api.v1.endpoints.workflows.get_all_integrations_status",
                new_callable=AsyncMock,
                return_value={},
            ),
            patch(
                f"{_WF_SERVICE}.create_workflow",
                new_callable=AsyncMock,
                return_value=mock_wf,
            ),
            patch("app.api.v1.endpoints.workflows.capture") as mock_capture,
        ):
            response = await client.post(
                BASE_URL,
                json=_create_workflow_payload(trigger_config={"type": "schedule", "enabled": True}),
            )

        assert response.status_code == 200
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id),
            WorkflowCreated(
                origin="user_created",
                trigger_type="schedule",
                steps_count=1,
                generated_immediately=False,
                delivery="now",
            ),
        )
        assert type(mock_capture.call_args.args[1].trigger_type) is str

    async def test_create_workflow_missing_title_returns_422(self, client: AsyncClient):
        response = await client.post(
            BASE_URL,
            json={
                "prompt": "Do something",
                "trigger_config": {"type": "manual", "enabled": True},
                "delivery": "now",
            },
        )
        assert response.status_code == 422

    async def test_create_workflow_missing_prompt_returns_422(self, client: AsyncClient):
        response = await client.post(
            BASE_URL,
            json={
                "title": "My Workflow",
                "trigger_config": {"type": "manual", "enabled": True},
                "delivery": "now",
            },
        )
        assert response.status_code == 422

    async def test_create_workflow_missing_delivery_returns_422(self, client: AsyncClient):
        payload = _create_workflow_payload()
        del payload["delivery"]
        response = await client.post(BASE_URL, json=payload)
        assert response.status_code == 422

    async def test_create_workflow_empty_title_returns_422(self, client: AsyncClient):
        response = await client.post(
            BASE_URL,
            json=_create_workflow_payload(title=""),
        )
        assert response.status_code == 422

    async def test_create_workflow_value_error_returns_400(self, client: AsyncClient):
        with (
            patch(
                "app.api.v1.endpoints.workflows.get_all_integrations_status",
                new_callable=AsyncMock,
                return_value={},
            ),
            patch(
                f"{_WF_SERVICE}.create_workflow",
                new_callable=AsyncMock,
                side_effect=ValueError("Invalid trigger config"),
            ),
        ):
            response = await client.post(BASE_URL, json=_create_workflow_payload())

        assert response.status_code == 400

    @pytest.mark.parametrize("briefs", [NO_BRIEFS, WEEKLY_ONLY], ids=["off", "weekly"])
    async def test_a_brief_workflow_with_no_daily_brief_is_a_409_naming_the_fix(
        self, client: AsyncClient, briefs: BriefingSchedule
    ):
        """Regression: with no daily brief, POST saved a brief workflow (201) whose results were lost."""
        with (
            patch(
                "app.api.v1.endpoints.workflows.get_all_integrations_status",
                new_callable=AsyncMock,
                return_value={},
            ),
            patch("app.utils.auth_utils.user_repository.get", new=users_get),
            patch.object(briefing_state_repository, "state_for", new=briefs_on(briefs)),
            patch("app.services.workflow.service.workflow_repository.create") as mock_create,
        ):
            response = await client.post(BASE_URL, json=_create_workflow_payload(delivery="brief"))

        assert response.status_code == 409
        body = response.json()
        assert {key: body[key] for key in ("code", "message", "why", "fix")} == {
            "code": BRIEFS_OFF,
            "message": "You get no daily brief, so results cannot be added to one",
            "why": "Results wait only for a daily brief, so they would go nowhere",
            "fix": "Choose Tell me now or Don't notify me, or turn on daily briefs in Settings",
        }
        mock_create.assert_not_called()

    @pytest.mark.parametrize(
        ("briefs", "delivery", "refused"),
        [
            (WEEKLY_ONLY, WorkflowDelivery.BRIEF, True),
            (NO_BRIEFS, WorkflowDelivery.BRIEF, True),
            (WEEKDAYS, WorkflowDelivery.BRIEF, False),
            (WEEKLY_ONLY, WorkflowDelivery.NOW, False),
            (NO_BRIEFS, WorkflowDelivery.SILENT, False),
        ],
    )
    async def test_only_a_brief_delivery_without_a_daily_brief_is_refused(
        self, briefs: BriefingSchedule, delivery: WorkflowDelivery, refused: bool
    ):
        with patch.object(briefing_state_repository, "state_for", new=briefs_on(briefs)):
            if refused:
                with pytest.raises(BriefsOffError):
                    await refuse_a_missing_brief(FAKE_USER.user_id, delivery)
            else:
                await refuse_a_missing_brief(FAKE_USER.user_id, delivery)

    async def test_create_workflow_service_error_returns_500(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.create_workflow",
            new_callable=AsyncMock,
            side_effect=RuntimeError("DB failure"),
        ):
            response = await client.post(BASE_URL, json=_create_workflow_payload())

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# GET /workflows
# ---------------------------------------------------------------------------


class TestListWorkflows:
    """Tests for the list workflows endpoint."""

    async def test_list_workflows_returns_200(self, client: AsyncClient):
        with (
            patch(
                f"{_WF_SERVICE}.list_workflows",
                new_callable=AsyncMock,
                return_value=([_make_workflow()], 1),
            ) as mock_list,
            patch(_LOG) as mock_log,
        ):
            response = await client.get(BASE_URL)

        assert response.status_code == 200
        mock_list.assert_awaited_once_with(FAKE_USER.user_id)
        assert _wide_event_users(mock_log) == [{"id": FAKE_USER.user_id}]

    async def test_list_workflows_empty(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.list_workflows",
            new_callable=AsyncMock,
            return_value=([], 0),
        ):
            response = await client.get(BASE_URL)

        assert response.status_code == 200

    async def test_list_workflows_service_error_returns_500(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.list_workflows",
            new_callable=AsyncMock,
            side_effect=RuntimeError("DB error"),
        ):
            response = await client.get(BASE_URL)

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# POST /workflows/{id}/execute
# ---------------------------------------------------------------------------


class TestExecuteWorkflow:
    """Tests for the execute workflow endpoint."""

    @pytest.fixture(autouse=True)
    def _pro_subscription(self):
        with patch(
            _GET_SUBSCRIPTION_STATUS,
            new_callable=AsyncMock,
            return_value=_subscription_mock(),
        ):
            yield

    async def test_execute_workflow_returns_200(self, client: AsyncClient):
        mock_result = WorkflowExecutionResponse(
            execution_id="exec_123",
            message="Workflow execution started",
        )
        with (
            patch(
                f"{_WF_SERVICE}.execute_workflow",
                new_callable=AsyncMock,
                return_value=mock_result,
            ),
            patch("app.api.v1.endpoints.workflows.log") as mock_log,
            patch("app.api.v1.endpoints.workflows.capture") as mock_capture,
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/execute", json={})

        assert response.status_code == 200
        mock_log.set.assert_any_call(
            workflow=WorkflowContext(execution_id="exec_123"),
            outcome="success",
        )
        mock_capture.assert_not_called()
        assert any(
            "execution_id" in c.kwargs["workflow"]
            and type(c.kwargs["workflow"]["execution_id"]) is str
            for c in mock_log.set.call_args_list
            if "workflow" in c.kwargs
        )
        assert _wide_event_users(mock_log) == [{"id": FAKE_USER.user_id}]

    async def test_execute_workflow_with_context(self, client: AsyncClient):
        mock_result = WorkflowExecutionResponse(
            execution_id="exec_123",
            message="OK",
        )
        with patch(
            f"{_WF_SERVICE}.execute_workflow",
            new_callable=AsyncMock,
            return_value=mock_result,
        ) as mock_execute:
            response = await client.post(
                f"{BASE_URL}/wf_abc123/execute",
                json={"context": {"key": "value"}},
            )

        assert response.status_code == 200
        workflow_id, execution_request, user_id = last_await(mock_execute).args
        assert workflow_id == "wf_abc123"
        assert execution_request.context == {"key": "value"}
        assert user_id == FAKE_USER.user_id

    async def test_execute_workflow_value_error_returns_400(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.execute_workflow",
            new_callable=AsyncMock,
            side_effect=ValueError("Workflow is deactivated"),
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/execute", json={})

        assert response.status_code == 400

    async def test_execute_workflow_service_error_returns_500(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.execute_workflow",
            new_callable=AsyncMock,
            side_effect=RuntimeError("Execution engine error"),
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/execute", json={})

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# GET /workflows/{id}/executions
# ---------------------------------------------------------------------------


class TestGetWorkflowExecutions:
    """Tests for the get workflow executions endpoint."""

    async def test_get_executions_returns_200(self, client: AsyncClient):
        mock_result = WorkflowExecutionsResponse(
            executions=[],
            total=0,
            has_more=False,
        )
        with patch(
            _GET_EXECUTIONS,
            new_callable=AsyncMock,
            return_value=mock_result,
        ):
            response = await client.get(f"{BASE_URL}/wf_abc123/executions")

        assert response.status_code == 200

    async def test_get_executions_with_pagination(self, client: AsyncClient):
        mock_result = WorkflowExecutionsResponse(executions=[], total=0, has_more=False)
        with (
            patch(
                _GET_EXECUTIONS,
                new_callable=AsyncMock,
                return_value=mock_result,
            ) as mock_get,
            patch(_LOG) as mock_log,
        ):
            await client.get(
                f"{BASE_URL}/wf_abc123/executions",
                params={"limit": 5, "offset": 10},
            )

        mock_get.assert_awaited_once_with(
            workflow_id="wf_abc123",
            user_id="507f1f77bcf86cd799439011",
            limit=5,
            offset=10,
        )
        assert _wide_event_users(mock_log) == [{"id": FAKE_USER.user_id}]

    async def test_get_executions_service_error_returns_500(self, client: AsyncClient):
        with patch(
            _GET_EXECUTIONS,
            new_callable=AsyncMock,
            side_effect=RuntimeError("DB error"),
        ):
            response = await client.get(f"{BASE_URL}/wf_abc123/executions")

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# GET /workflows/{id}/status
# ---------------------------------------------------------------------------


class TestGetWorkflowStatus:
    """Tests for the get workflow status endpoint."""

    async def test_get_status_returns_200(self, client: AsyncClient):
        mock_status = WorkflowStatusResponse(
            workflow_id="wf_abc123",
            activated=True,
            total_steps=3,
            progress_percentage=0.0,
            last_updated=datetime(2025, 1, 1, tzinfo=UTC),
            error_message=None,
        )
        with (
            patch(
                f"{_WF_SERVICE}.get_workflow_status",
                new_callable=AsyncMock,
                return_value=mock_status,
            ) as mock_get_status,
            patch(_LOG) as mock_log,
        ):
            response = await client.get(f"{BASE_URL}/wf_abc123/status")

        assert response.status_code == 200
        mock_get_status.assert_awaited_once_with("wf_abc123", FAKE_USER.user_id)
        assert _wide_event_users(mock_log) == [{"id": FAKE_USER.user_id}]

    async def test_get_status_not_found_returns_404(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.get_workflow_status",
            new_callable=AsyncMock,
            side_effect=ValueError("Workflow not found"),
        ):
            response = await client.get(f"{BASE_URL}/wf_nonexist/status")

        assert response.status_code == 404

    async def test_get_status_service_error_returns_500(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.get_workflow_status",
            new_callable=AsyncMock,
            side_effect=RuntimeError("DB error"),
        ):
            response = await client.get(f"{BASE_URL}/wf_abc123/status")

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# POST /workflows/{id}/activate
# ---------------------------------------------------------------------------


class TestActivateWorkflow:
    """Tests for the activate workflow endpoint."""

    @pytest.fixture(autouse=True)
    def _pro_subscription(self):
        with patch(
            _GET_SUBSCRIPTION_STATUS,
            new_callable=AsyncMock,
            return_value=_subscription_mock(),
        ):
            yield

    async def test_activate_returns_200(self, client: AsyncClient):
        mock_wf = _make_workflow(activated=True)
        with (
            patch(
                f"{_WF_SERVICE}.activate_workflow",
                new_callable=AsyncMock,
                return_value=mock_wf,
            ),
            patch("app.api.v1.endpoints.workflows.capture") as mock_capture,
            patch(_LOG) as mock_log,
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/activate")

        assert response.status_code == 200
        mock_capture.assert_called_once_with(UserId(FAKE_USER.user_id), WorkflowActivated())
        assert response.json()["message"] == "Workflow activated successfully"
        assert _wide_event_users(mock_log) == [{"id": FAKE_USER.user_id}]

    async def test_activate_not_found_returns_404(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.activate_workflow",
            new_callable=AsyncMock,
            return_value=None,
        ):
            response = await client.post(f"{BASE_URL}/wf_nonexist/activate")

        assert response.status_code == 404

    async def test_activate_service_error_returns_500(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.activate_workflow",
            new_callable=AsyncMock,
            side_effect=RuntimeError("Trigger error"),
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/activate")

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# POST /workflows/{id}/deactivate
# ---------------------------------------------------------------------------


class TestDeactivateWorkflow:
    """Tests for the deactivate workflow endpoint."""

    async def test_deactivate_returns_200(self, client: AsyncClient):
        mock_wf = _make_workflow(activated=False)
        with (
            patch(
                f"{_WF_SERVICE}.deactivate_workflow",
                new_callable=AsyncMock,
                return_value=mock_wf,
            ),
            patch(_LOG) as mock_log,
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/deactivate")

        assert response.status_code == 200
        assert response.json()["message"] == "Workflow deactivated successfully"
        assert _wide_event_users(mock_log) == [{"id": FAKE_USER.user_id}]

    async def test_deactivate_not_found_returns_404(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.deactivate_workflow",
            new_callable=AsyncMock,
            return_value=None,
        ):
            response = await client.post(f"{BASE_URL}/wf_nonexist/deactivate")

        assert response.status_code == 404

    async def test_deactivate_service_error_returns_500(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.deactivate_workflow",
            new_callable=AsyncMock,
            side_effect=RuntimeError("DB error"),
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/deactivate")

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# POST /workflows/{id}/regenerate-steps
# ---------------------------------------------------------------------------


class TestWorkflowGenerationLimit:
    """The routes that have a model write a workflow share one limit, apart from creating and running."""

    @pytest.mark.parametrize(
        ("path", "body", "writer", "written"),
        [
            (
                "wf_abc123/regenerate-steps",
                {"reason": "Make it better"},
                f"{_WF_SERVICE}.regenerate_workflow_steps",
                _make_workflow(),
            ),
            (
                "generate-prompt",
                {"title": "My Workflow"},
                f"{_WF_GEN_SERVICE}.generate_workflow_prompt",
                {"prompt": "Generated", "suggested_trigger": None},
            ),
        ],
        ids=["steps", "prompt"],
    )
    async def test_a_generation_counts_against_the_callers_limit(
        self, client: AsyncClient, path: str, body: dict[str, str], writer: str, written: object
    ) -> None:
        with (
            patch(
                _GET_SUBSCRIPTION_STATUS, new_callable=AsyncMock, return_value=_subscription_mock()
            ),
            patch(writer, new_callable=AsyncMock, return_value=written),
            patch(_ENFORCE_LIMIT, new_callable=AsyncMock) as enforce,
        ):
            response = await client.post(f"{BASE_URL}/{path}", json=body)

        assert response.status_code == 200
        assert last_await(enforce).args == (FAKE_USER.user_id, "workflow_generation")


class TestRegenerateSteps:
    """Tests for the regenerate workflow steps endpoint."""

    @pytest.fixture(autouse=True)
    def _pro_subscription(self):
        with patch(
            _GET_SUBSCRIPTION_STATUS,
            new_callable=AsyncMock,
            return_value=_subscription_mock(),
        ):
            yield

    async def test_regenerate_steps_returns_200(self, client: AsyncClient):
        mock_wf = _make_workflow()
        with (
            patch(
                f"{_WF_SERVICE}.regenerate_workflow_steps",
                new_callable=AsyncMock,
                return_value=mock_wf,
            ),
            patch(_LOG) as mock_log,
        ):
            response = await client.post(
                f"{BASE_URL}/wf_abc123/regenerate-steps",
                json={"reason": "Make it better"},
            )

        assert response.status_code == 200
        assert response.json()["message"] == "Workflow regeneration started"
        assert _wide_event_users(mock_log) == [{"id": FAKE_USER.user_id}]

    async def test_regenerate_steps_not_found_returns_404(self, client: AsyncClient):
        """A missing workflow is a 404, not a 500: the endpoint re-raises its own HTTPException instead of letting the bare except wrap it."""
        with patch(
            f"{_WF_SERVICE}.regenerate_workflow_steps",
            new_callable=AsyncMock,
            return_value=None,
        ):
            response = await client.post(
                f"{BASE_URL}/wf_abc123/regenerate-steps",
                json={"reason": "Change tools"},
            )

        assert response.status_code == 404
        assert response.json()["message"] == "Workflow not found"

    async def test_regenerate_steps_generation_failure_returns_actionable_detail(
        self, client: AsyncClient
    ):
        """A model-lane failure must reach the modal as a readable reason, not the opaque "Failed to regenerate workflow steps"."""
        with patch(
            f"{_WF_SERVICE}.regenerate_workflow_steps",
            new_callable=AsyncMock,
            side_effect=WorkflowStepGenerationError(
                "PaymentRequiredResponseError: This request requires more credits"
            ),
        ):
            response = await client.post(
                f"{BASE_URL}/wf_abc123/regenerate-steps",
                json={"reason": "Regen steps"},
            )

        assert response.status_code == 502
        assert response.json()["message"] == (
            "Step generation failed: PaymentRequiredResponseError: "
            "This request requires more credits"
        )

    async def test_regenerate_steps_generation_failure_logs_workflow_user_and_reason(
        self, client: AsyncClient, fake_user: AuthenticatedUser
    ):
        """The 502 is only actionable in support if the log names which workflow, user, and provider reason produced it."""
        recorded: list[tuple[str, dict]] = []
        with (
            patch(
                f"{_WF_SERVICE}.regenerate_workflow_steps",
                new_callable=AsyncMock,
                side_effect=WorkflowStepGenerationError(
                    "PaymentRequiredResponseError: This request requires more credits"
                ),
            ),
            patch.object(
                log,
                "error",
                lambda message, **kwargs: recorded.append((message, kwargs)),
            ),
        ):
            response = await client.post(
                f"{BASE_URL}/wf_abc123/regenerate-steps",
                json={"reason": "Regen steps"},
            )

        assert response.status_code == 502
        # The generic http_exception record from the error middleware follows;
        # the handler's own record is the first and must be complete.
        assert recorded[0] == (
            f"{LogTag.WORKFLOW} Step generation failed",
            {
                "workflow_id": "wf_abc123",
                "user_id": fake_user.user_id,
                "reason": "PaymentRequiredResponseError: This request requires more credits",
            },
        )

    async def test_regenerate_steps_service_error_returns_500(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.regenerate_workflow_steps",
            new_callable=AsyncMock,
            side_effect=RuntimeError("LLM timeout"),
        ):
            response = await client.post(
                f"{BASE_URL}/wf_abc123/regenerate-steps",
                json={"reason": "Regen steps"},
            )

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# POST /workflows/from-todo
# ---------------------------------------------------------------------------


class TestCreateWorkflowFromTodo:
    """Tests for the create workflow from todo endpoint."""

    @pytest.fixture(autouse=True)
    def _pro_subscription(self):
        with patch(
            _GET_SUBSCRIPTION_STATUS,
            new_callable=AsyncMock,
            return_value=_subscription_mock(),
        ):
            yield

    async def test_from_todo_returns_200(self, client: AsyncClient):
        mock_wf = _make_workflow(title="Todo: Buy groceries")
        with (
            patch(
                f"{_WF_SERVICE}.create_workflow",
                new_callable=AsyncMock,
                return_value=mock_wf,
            ),
            patch(_LOG) as mock_log,
        ):
            response = await client.post(
                f"{BASE_URL}/from-todo",
                json={
                    "todo_id": "todo_123",
                    "todo_title": "Buy groceries",
                    "todo_description": "Get milk, eggs, and bread",
                },
            )

        assert response.status_code == 200
        assert response.json()["message"] == "Workflow created from todo successfully"
        assert mock_wf.title not in str(mock_log.mock_calls)
        assert _wide_event_users(mock_log) == [{"id": FAKE_USER.user_id}]

    async def test_from_todo_missing_todo_id_returns_400(self, client: AsyncClient):
        response = await client.post(
            f"{BASE_URL}/from-todo",
            json={"todo_title": "Buy groceries"},
        )
        assert response.status_code == 400

    async def test_from_todo_missing_todo_title_returns_400(self, client: AsyncClient):
        response = await client.post(
            f"{BASE_URL}/from-todo",
            json={"todo_id": "todo_123"},
        )
        assert response.status_code == 400

    async def test_from_todo_service_error_returns_500(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.create_workflow",
            new_callable=AsyncMock,
            side_effect=RuntimeError("DB error"),
        ):
            response = await client.post(
                f"{BASE_URL}/from-todo",
                json={"todo_id": "todo_123", "todo_title": "Task"},
            )

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# POST /workflows/{id}/publish
# ---------------------------------------------------------------------------


class TestPublishWorkflow:
    """Tests for the publish workflow endpoint."""

    async def test_publish_returns_200(self, client: AsyncClient):
        doc = _make_workflow_doc(title="My Public Workflow", slug=None)
        with (
            patch(
                f"{_WF_REPO}.get_for_user", new_callable=AsyncMock, return_value=doc
            ) as mock_get_for_user,
            patch(f"{_WF_REPO}.publish", new_callable=AsyncMock, return_value=doc),
            patch(
                _GEN_SLUG,
                new_callable=AsyncMock,
                return_value="my-public-workflow-abc123",
            ),
            patch("app.api.v1.endpoints.workflows.capture") as mock_capture,
            patch(_LOG) as mock_log,
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/publish")

        assert response.status_code == 200
        # Ownership check: the lookup is scoped to the path id AND the caller.
        mock_get_for_user.assert_awaited_once_with("wf_abc123", FAKE_USER.user_id)
        assert _wide_event_users(mock_log) == [{"id": FAKE_USER.user_id}]
        mock_capture.assert_called_once_with(UserId(FAKE_USER.user_id), WorkflowPublished())
        data = response.json()
        assert data["message"] == "Workflow published successfully"
        assert data["slug"] == "my-public-workflow-abc123"

    async def test_publish_clears_the_cached_workflow_pages(self, client: AsyncClient):
        doc = _make_workflow_doc(title="My Public Workflow", slug="already-set-abcdef")
        with (
            patch(f"{_WF_REPO}.get_for_user", new_callable=AsyncMock, return_value=doc),
            patch(f"{_WF_REPO}.publish", new_callable=AsyncMock, return_value=doc),
            patch(_INVALIDATE_PAGES, new_callable=AsyncMock) as invalidate_pages,
            patch("app.api.v1.endpoints.workflows.capture"),
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/publish")

        assert response.status_code == 200
        invalidate_pages.assert_awaited_once_with(PublicPageDomain.WORKFLOWS)

    async def test_a_failed_publish_leaves_the_cached_workflow_pages_alone(
        self, client: AsyncClient
    ):
        doc = _make_workflow_doc(title="My Public Workflow", slug="already-set-abcdef")
        with (
            patch(f"{_WF_REPO}.get_for_user", new_callable=AsyncMock, return_value=doc),
            patch(f"{_WF_REPO}.publish", AsyncMock(side_effect=RuntimeError("db down"))),
            patch(_INVALIDATE_PAGES, new_callable=AsyncMock) as invalidate_pages,
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/publish")

        assert response.status_code == 500
        invalidate_pages.assert_not_awaited()

    async def test_publish_keeps_existing_slug(self, client: AsyncClient):
        """A workflow that already has a slug re-publishes with it — no regen."""
        doc = _make_workflow_doc(slug="already-set-abcdef")
        gen = AsyncMock()
        with (
            patch(f"{_WF_REPO}.get_for_user", new_callable=AsyncMock, return_value=doc),
            patch(f"{_WF_REPO}.publish", new_callable=AsyncMock, return_value=doc) as publish,
            patch(_GEN_SLUG, gen),
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/publish")

        assert response.status_code == 200
        assert response.json()["slug"] == "already-set-abcdef"
        gen.assert_not_awaited()
        assert last_await(publish).kwargs["slug"] == "already-set-abcdef"

    async def test_publish_retries_on_duplicate_slug(self, client: AsyncClient):
        """A generated-slug collision retries with a fresh slug (the unique-index race)."""
        doc = _make_workflow_doc(slug=None)
        publish = AsyncMock(side_effect=[AlreadyExistsError("dup"), doc])
        with (
            patch(f"{_WF_REPO}.get_for_user", new_callable=AsyncMock, return_value=doc),
            patch(f"{_WF_REPO}.publish", publish),
            patch(_GEN_SLUG, new_callable=AsyncMock, side_effect=["slug-1", "slug-2"]),
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/publish")

        assert response.status_code == 200
        assert publish.await_count == 2
        assert response.json()["slug"] == "slug-2"

    async def test_publish_not_found_returns_404(self, client: AsyncClient):
        with patch(f"{_WF_REPO}.get_for_user", new_callable=AsyncMock, return_value=None):
            response = await client.post(f"{BASE_URL}/wf_nonexist/publish")

        assert response.status_code == 404

    async def test_publish_service_error_returns_500(self, client: AsyncClient):
        with patch(
            f"{_WF_REPO}.get_for_user",
            new_callable=AsyncMock,
            side_effect=RuntimeError("DB error"),
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/publish")

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# POST /workflows/{id}/unpublish
# ---------------------------------------------------------------------------


class TestUnpublishWorkflow:
    """Tests for the unpublish workflow endpoint."""

    async def test_unpublish_returns_200(self, client: AsyncClient):
        doc = _make_workflow_doc(is_public=True)
        with (
            patch(
                f"{_WF_REPO}.get_for_user", new_callable=AsyncMock, return_value=doc
            ) as mock_get_for_user,
            patch(f"{_WF_REPO}.unpublish", new_callable=AsyncMock, return_value=doc),
            patch(_LOG) as mock_log,
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/unpublish")

        assert response.status_code == 200
        assert response.json()["message"] == "Workflow unpublished successfully"
        mock_get_for_user.assert_awaited_once_with("wf_abc123", FAKE_USER.user_id)
        assert _wide_event_users(mock_log) == [{"id": FAKE_USER.user_id}]

    async def test_unpublish_clears_the_cached_workflow_pages(self, client: AsyncClient):
        doc = _make_workflow_doc(is_public=True)
        with (
            patch(f"{_WF_REPO}.get_for_user", new_callable=AsyncMock, return_value=doc),
            patch(f"{_WF_REPO}.unpublish", new_callable=AsyncMock, return_value=doc),
            patch(_INVALIDATE_PAGES, new_callable=AsyncMock) as invalidate_pages,
            patch("app.api.v1.endpoints.workflows.capture"),
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/unpublish")

        assert response.status_code == 200
        invalidate_pages.assert_awaited_once_with(PublicPageDomain.WORKFLOWS)

    async def test_unpublish_not_found_returns_404(self, client: AsyncClient):
        with patch(f"{_WF_REPO}.get_for_user", new_callable=AsyncMock, return_value=None):
            response = await client.post(f"{BASE_URL}/wf_nonexist/unpublish")

        assert response.status_code == 404


# ---------------------------------------------------------------------------
# GET /workflows/explore
# ---------------------------------------------------------------------------


class TestExploreWorkflows:
    """Tests for the explore workflows endpoint."""

    async def test_explore_returns_200(self, client: AsyncClient):
        mock_result = PublicWorkflowsResponse(workflows=[], total=0)
        with patch(
            f"{_WF_SERVICE}.get_explore_workflows",
            new_callable=AsyncMock,
            return_value=mock_result,
        ):
            response = await client.get(f"{BASE_URL}/explore")

        assert response.status_code == 200

    async def test_explore_service_error_returns_500(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.get_explore_workflows",
            new_callable=AsyncMock,
            side_effect=RuntimeError("DB error"),
        ):
            response = await client.get(f"{BASE_URL}/explore")

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# GET /workflows/community
# ---------------------------------------------------------------------------


class TestCommunityWorkflows:
    """Tests for the community workflows endpoint."""

    async def test_community_returns_200(self, client: AsyncClient):
        mock_result = PublicWorkflowsResponse(workflows=[], total=0)
        with patch(
            f"{_WF_SERVICE}.get_community_workflows",
            new_callable=AsyncMock,
            return_value=mock_result,
        ):
            response = await client.get(f"{BASE_URL}/community")

        assert response.status_code == 200

    async def test_community_service_error_returns_500(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.get_community_workflows",
            new_callable=AsyncMock,
            side_effect=RuntimeError("DB error"),
        ):
            response = await client.get(f"{BASE_URL}/community")

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# GET /workflows/public/{ref}
# ---------------------------------------------------------------------------


class TestGetPublicWorkflow:
    """Tests for the get public workflow endpoint."""

    async def test_get_public_workflow_by_id_returns_200(self, client: AsyncClient):
        # slug present → ensure_public_workflow_slug short-circuits (no repo write).
        fields: dict[str, Any] = {
            **_make_workflow(
                title="Public Workflow", is_public=True, slug="public-workflow"
            ).model_dump(),
            "integration_ids": ["private-custom-id"],
        }
        row = PublicWorkflowRow(
            **fields,
            creator_info=WorkflowCreatorInfo(name="Test User"),
        )
        with (
            patch(
                f"{_WF_REPO}.get_public_with_creator",
                new_callable=AsyncMock,
                return_value=row,
            ),
            patch(_LOG) as mock_log,
        ):
            response = await client.get(f"{BASE_URL}/public/wf_abc123")

        assert response.status_code == 200
        mock_log.set.assert_any_call(
            public_workflow={
                "id": "wf_abc123",
                "slug": "public-workflow",
                "creator_id": None,
                "step_count": 1,
            }
        )
        assert response.json()["message"] == "Workflow retrieved successfully"
        data = response.json()["workflow"]
        assert data["id"] == "wf_abc123"
        assert data["creator"]["name"] == "Test User"
        assert data["integration_ids"] == []
        # the join scaffolding must not leak into the response
        assert "creator_info" not in data

    @pytest.mark.regression
    async def test_get_public_workflow_hides_the_owners_account_and_their_runs(
        self, client: AsyncClient
    ):
        owner = "507f1f77bcf86cd799439011"
        row = PublicWorkflowRow(
            **_make_workflow(
                is_public=True,
                slug="public-workflow",
                user_id=owner,
                created_by=owner,
                source_todo_id="60c72b2f9b1e8b3a4c5d6e7f",
                error_message="Could not read the owner's inbox",
                last_executed_at=datetime(2025, 1, 2, tzinfo=UTC),
            ).model_dump(),
            creator_info=WorkflowCreatorInfo(name="Test User"),
        )
        with patch(
            f"{_WF_REPO}.get_public_with_creator",
            new_callable=AsyncMock,
            return_value=row,
        ):
            response = await client.get(f"{BASE_URL}/public/wf_abc123")

        assert response.status_code == 200
        assert owner not in response.text
        data = response.json()["workflow"]
        assert data["creator"] == {"id": None, "name": "Test User", "avatar": None}
        assert data["user_id"] is None
        assert data["created_by"] is None
        assert data["source_todo_id"] is None
        assert data["error_message"] is None
        assert data["last_executed_at"] is None

    async def test_get_public_workflow_hides_trigger_registration_ids(self, client: AsyncClient):
        fields: dict[str, Any] = {
            **_make_workflow(
                title="Public Workflow",
                is_public=True,
                slug="public-workflow",
                trigger_config={
                    "type": "integration",
                    "trigger_name": "gmail_poll_inbox",
                    "composio_trigger_ids": ["ti_live_capability"],
                },
            ).model_dump(),
            "integration_ids": ["private-custom-id"],
        }
        row = PublicWorkflowRow(
            **fields,
            creator_info=WorkflowCreatorInfo(name="Test User"),
        )
        with patch(
            f"{_WF_REPO}.get_public_with_creator",
            new_callable=AsyncMock,
            return_value=row,
        ):
            response = await client.get(f"{BASE_URL}/public/wf_abc123")

        assert response.status_code == 200
        trigger = response.json()["workflow"]["trigger_config"]
        assert trigger["trigger_name"] == "gmail_poll_inbox"
        assert trigger.get("composio_trigger_ids") is None

    async def test_get_public_workflow_not_found_returns_404(self, client: AsyncClient):
        with patch(
            f"{_WF_REPO}.get_public_with_creator",
            new_callable=AsyncMock,
            return_value=None,
        ):
            response = await client.get(f"{BASE_URL}/public/nonexistent-slug")

        assert response.status_code == 404


# ---------------------------------------------------------------------------
# POST /workflows/generate-prompt
# ---------------------------------------------------------------------------


class TestGeneratePrompt:
    """Tests for the generate workflow prompt endpoint."""

    @pytest.fixture(autouse=True)
    def _pro_subscription(self):
        with patch(
            _GET_SUBSCRIPTION_STATUS,
            new_callable=AsyncMock,
            return_value=_subscription_mock(),
        ):
            yield

    async def test_generate_prompt_returns_200(self, client: AsyncClient):
        mock_result = {
            "prompt": "Generated instructions for the workflow",
            "suggested_trigger": None,
        }
        with patch(
            f"{_WF_GEN_SERVICE}.generate_workflow_prompt",
            new_callable=AsyncMock,
            return_value=mock_result,
        ):
            response = await client.post(
                f"{BASE_URL}/generate-prompt",
                json={"title": "My Workflow"},
            )

        assert response.status_code == 200
        data = response.json()
        assert "prompt" in data

    async def test_generate_prompt_with_existing_prompt(self, client: AsyncClient):
        mock_result = {
            "prompt": "Improved instructions",
            "suggested_trigger": {"type": "schedule", "cron_expression": "0 9 * * *"},
        }
        with patch(
            f"{_WF_GEN_SERVICE}.generate_workflow_prompt",
            new_callable=AsyncMock,
            return_value=mock_result,
        ):
            response = await client.post(
                f"{BASE_URL}/generate-prompt",
                json={
                    "title": "Daily Report",
                    "existing_prompt": "Send me a report.",
                },
            )

        assert response.status_code == 200
        data = response.json()
        assert data["suggested_trigger"]["type"] == "schedule"

    async def test_generate_prompt_forwards_every_request_field(
        self, client: AsyncClient, fake_user: AuthenticatedUser
    ):
        """A dropped field silently degrades the generated instructions (wrong trigger, unmentioned integrations) instead of failing loudly."""
        with (
            patch(
                f"{_WF_GEN_SERVICE}.generate_workflow_prompt",
                new_callable=AsyncMock,
                return_value={"prompt": "Generated", "suggested_trigger": None},
            ) as mock_generate,
            patch(_LOG) as mock_log,
        ):
            response = await client.post(
                f"{BASE_URL}/generate-prompt",
                json={
                    "title": "Daily Report",
                    "description": "Summarise yesterday's sales",
                    "trigger_config": {
                        "type": "schedule",
                        "cron_expression": "0 9 * * *",
                        "trigger_name": "gmail_poll_inbox",
                    },
                    "existing_prompt": "Send me a report.",
                    "integration_ids": ["gmail", "slack"],
                },
            )

        assert response.status_code == 200
        assert last_await(mock_generate).args == (
            WorkflowPromptRequest(
                title="Daily Report",
                description="Summarise yesterday's sales",
                trigger_config=PromptTriggerHint(
                    type="schedule",
                    cron_expression="0 9 * * *",
                    trigger_name="gmail_poll_inbox",
                ),
                existing_prompt="Send me a report.",
                integration_ids=["gmail", "slack"],
            ),
        )
        assert last_await(mock_generate).kwargs == {"user_id": fake_user.user_id}
        assert _wide_event_users(mock_log) == [{"id": fake_user.user_id}]

    async def test_generate_prompt_service_error_returns_500(self, client: AsyncClient):
        with patch(
            f"{_WF_GEN_SERVICE}.generate_workflow_prompt",
            new_callable=AsyncMock,
            side_effect=RuntimeError("LLM error"),
        ):
            response = await client.post(
                f"{BASE_URL}/generate-prompt",
                json={"title": "Workflow"},
            )

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# GET /workflows/{id}
# ---------------------------------------------------------------------------


class TestGetWorkflow:
    """Tests for the get workflow by ID endpoint."""

    async def test_get_workflow_returns_200(self, client: AsyncClient):
        mock_wf = _make_workflow()
        with (
            patch(
                f"{_WF_SERVICE}.get_workflow",
                new_callable=AsyncMock,
                return_value=mock_wf,
            ) as mock_get,
            patch(_LOG) as mock_log,
        ):
            response = await client.get(f"{BASE_URL}/wf_abc123")

        assert response.status_code == 200
        assert response.json()["message"] == "Workflow retrieved successfully"
        mock_get.assert_awaited_once_with("wf_abc123", FAKE_USER.user_id)
        mock_log.set.assert_any_call(workflow=WorkflowContext(steps_count=1), outcome="success")
        assert _wide_event_users(mock_log) == [{"id": FAKE_USER.user_id}]

    async def test_get_workflow_not_found_returns_404(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.get_workflow",
            new_callable=AsyncMock,
            return_value=None,
        ):
            response = await client.get(f"{BASE_URL}/wf_nonexist")

        assert response.status_code == 404

    async def test_get_workflow_service_error_returns_500(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.get_workflow",
            new_callable=AsyncMock,
            side_effect=RuntimeError("DB error"),
        ):
            response = await client.get(f"{BASE_URL}/wf_abc123")

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# PUT /workflows/{id}
# ---------------------------------------------------------------------------


class TestUpdateWorkflow:
    """Tests for the update workflow endpoint."""

    @pytest.fixture(autouse=True)
    def _stored(self) -> Iterator[None]:
        """Serve the workflow as stored before the edit, read to tell whether its delivery changed."""
        with patch(
            f"{_WF_SERVICE}.get_workflow", new_callable=AsyncMock, return_value=_make_workflow()
        ):
            yield

    async def test_update_workflow_returns_200(self, client: AsyncClient):
        mock_wf = _make_workflow(title="Updated Title")
        with (
            patch(
                f"{_WF_SERVICE}.update_workflow",
                new_callable=AsyncMock,
                return_value=mock_wf,
            ),
            patch(_LOG) as mock_log,
        ):
            response = await client.put(
                f"{BASE_URL}/wf_abc123",
                json={"title": "Updated Title"},
            )

        assert response.status_code == 200
        assert response.json()["message"] == "Workflow updated successfully"
        assert _wide_event_users(mock_log) == [{"id": FAKE_USER.user_id}]

    async def test_the_stored_workflow_is_read_as_the_users_own_before_the_edit(
        self, client: AsyncClient
    ):
        with (
            patch(
                f"{_WF_SERVICE}.get_workflow",
                new_callable=AsyncMock,
                return_value=_make_workflow(),
            ) as get_workflow,
            patch(
                f"{_WF_SERVICE}.update_workflow",
                new_callable=AsyncMock,
                return_value=_make_workflow(title="Updated Title"),
            ),
        ):
            response = await client.put(f"{BASE_URL}/wf_abc123", json={"title": "Updated Title"})

        assert response.status_code == 200
        get_workflow.assert_awaited_once_with("wf_abc123", FAKE_USER.user_id)

    async def test_moving_a_workflow_onto_the_brief_while_briefs_are_off_is_a_409(
        self, client: AsyncClient
    ):
        with (
            patch(
                f"{_WF_SERVICE}.get_workflow",
                new_callable=AsyncMock,
                return_value=_make_workflow(),
            ),
            patch.object(briefing_state_repository, "state_for", new=briefs_on(NO_BRIEFS)),
            patch("app.services.workflow.service.workflow_repository.update_for_user") as update,
        ):
            response = await client.put(f"{BASE_URL}/wf_abc123", json={"delivery": "brief"})

        assert response.status_code == 409
        assert response.json()["code"] == BRIEFS_OFF
        update.assert_not_called()

    async def test_update_workflow_not_found_returns_404(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.update_workflow",
            new_callable=AsyncMock,
            return_value=None,
        ):
            response = await client.put(
                f"{BASE_URL}/wf_nonexist",
                json={"title": "New Title"},
            )

        assert response.status_code == 404

    async def test_update_workflow_empty_title_returns_422(self, client: AsyncClient):
        response = await client.put(
            f"{BASE_URL}/wf_abc123",
            json={"title": ""},
        )
        assert response.status_code == 422

    async def test_a_refused_update_keeps_its_status(self, client: AsyncClient):
        refused = AppError(message="Only an integration workflow can have a gate", status_code=422)
        with patch(f"{_WF_SERVICE}.update_workflow", new_callable=AsyncMock, side_effect=refused):
            response = await client.put(
                f"{BASE_URL}/wf_abc123", json={"gate": {"condition": "from a customer"}}
            )

        assert response.status_code == 422

    async def test_update_workflow_service_error_returns_500(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.update_workflow",
            new_callable=AsyncMock,
            side_effect=RuntimeError("DB error"),
        ):
            response = await client.put(
                f"{BASE_URL}/wf_abc123",
                json={"title": "Updated"},
            )

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# POST /workflows/{id}/reset-to-default
# ---------------------------------------------------------------------------


class TestResetWorkflowToDefault:
    """Tests for the reset workflow to default endpoint."""

    async def test_reset_returns_200(self, client: AsyncClient):
        with patch(
            _RESET_DEFAULT,
            new_callable=AsyncMock,
            return_value=True,
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/reset-to-default")

        assert response.status_code == 200
        assert response.json()["success"] is True

    async def test_reset_not_system_workflow_returns_400(self, client: AsyncClient):
        with patch(
            _RESET_DEFAULT,
            new_callable=AsyncMock,
            return_value=False,
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/reset-to-default")

        assert response.status_code == 400

    async def test_reset_service_error_returns_500(self, client: AsyncClient):
        with patch(
            _RESET_DEFAULT,
            new_callable=AsyncMock,
            side_effect=RuntimeError("DB error"),
        ):
            response = await client.post(f"{BASE_URL}/wf_abc123/reset-to-default")

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# DELETE /workflows/{id}
# ---------------------------------------------------------------------------


class TestDeleteWorkflow:
    """Tests for the delete workflow endpoint."""

    async def test_delete_workflow_returns_200(self, client: AsyncClient):
        with (
            patch(
                f"{_WF_SERVICE}.delete_workflow",
                new_callable=AsyncMock,
                return_value=True,
            ) as mock_delete,
            patch(_LOG) as mock_log,
        ):
            response = await client.delete(f"{BASE_URL}/wf_abc123")

        assert response.status_code == 200
        assert response.json()["message"] == "Workflow deleted successfully"
        mock_delete.assert_awaited_once_with("wf_abc123", FAKE_USER.user_id)
        assert _wide_event_users(mock_log) == [{"id": FAKE_USER.user_id}]

    async def test_delete_workflow_not_found_returns_404(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.delete_workflow",
            new_callable=AsyncMock,
            return_value=False,
        ):
            response = await client.delete(f"{BASE_URL}/wf_nonexist")

        assert response.status_code == 404

    async def test_delete_workflow_service_error_returns_500(self, client: AsyncClient):
        with patch(
            f"{_WF_SERVICE}.delete_workflow",
            new_callable=AsyncMock,
            side_effect=RuntimeError("DB error"),
        ):
            response = await client.delete(f"{BASE_URL}/wf_abc123")

        assert response.status_code == 500
