"""Unit tests for WorkflowService and its collaborators: generation, scheduling, queueing, triggers, and validation."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call, patch
from zoneinfo import ZoneInfo

from langchain_core.exceptions import OutputParserException
from pydantic import ValidationError
import pytest

from app.constants.error_codes import BRIEFS_OFF
from app.constants.notifications import NotificationChannel
from app.constants.public_pages import PUBLIC_LIST_CACHE_PREFIXES, PublicPageDomain
from app.constants.trigger_gates import GateAuthor
from app.constants.waits import WaitCondition
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.errors import AlreadyExistsError
from app.models.scheduler_models import (
    UNSET,
    DeactivationReason,
    ScheduledTaskStatus,
    TaskRearm,
)
from app.models.trigger_gate_models import AuthoredGate
from app.models.workflow_models import (
    CreateWorkflowRequest,
    GeneratedPromptOutput,
    GeneratedStep,
    GeneratedWorkflow,
    IntegrationRef,
    PromptTriggerHint,
    RepeatedWording,
    TriggerConfig,
    TriggerType,
    UpdateWorkflowRequest,
    Workflow,
    WorkflowDocument,
    WorkflowExecutionRequest,
    WorkflowExecutionResponse,
    WorkflowOrigin,
    WorkflowStatusResponse,
    WorkflowStep,
)
from app.services.system_workflows.registry import UNLISTED_KEYS
from app.services.workflow.generation_service import (
    WorkflowGenerationService,
    WorkflowPromptRequest,
    WorkflowStepGenerationError,
    _build_available_triggers,
    _build_trigger_hint,
    enrich_steps,
)
from app.services.workflow.queue_service import WorkflowQueueService
from app.services.workflow.scheduler import WorkflowScheduler
from app.services.workflow.service import (
    WorkflowService,
    ensure_public_workflow_slug,
    generate_unique_workflow_slug,
)
from app.services.workflow.trigger_service import TriggerService
from app.services.workflow.validators import WorkflowValidator
from app.utils import auth_utils
from app.utils.errors import AppError
from app.utils.exceptions import TriggerRegistrationError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.catalog.triggers import TriggerGateEdited
from shared.py.analytics.context import AnalyticsContext, analytics_context
from tests.brief_schedule_helpers import NO_BRIEFS
from tests.briefing_helpers import briefs_on
from tests.helpers import (
    UNKNOWN_USER_ID,
    captured_wide_event,
    drain_at_most_once_sends,
    last_await,
    present,
    users_get,
)

pytestmark = pytest.mark.usefixtures("nobody_elses_words")

# ---------------------------------------------------------------------------
# Shared helpers / constants
# ---------------------------------------------------------------------------

#: An owner id that names no GAIA user.
NOT_A_USER_ID = "system"

WORKFLOW_ID = "wf_test_abc12345"
USER_ID = "64abc123def4567890abcde4"
EXECUTION_ID = "exec_test_789abc"


def _make_trigger_config(
    *,
    trigger_type: TriggerType = TriggerType.MANUAL,
    cron_expression: str | None = None,
    trigger_name: str | None = None,
    composio_trigger_ids: list[str] | None = None,
    next_run: datetime | None = None,
) -> TriggerConfig:
    """Build a TriggerConfig for testing."""
    return TriggerConfig(
        type=trigger_type,
        cron_expression=cron_expression,
        trigger_name=trigger_name,
        composio_trigger_ids=composio_trigger_ids,
        next_run=next_run,
    )


def _make_workflow(
    *,
    workflow_id: str | None = WORKFLOW_ID,
    activated: bool = True,
    steps: list | None = None,
    trigger_config: TriggerConfig | None = None,
    error_message: str | None = None,
) -> Workflow:
    """Build a minimal valid Workflow for testing."""
    if steps is None:
        steps = [WorkflowStep(id="step_0", title="Step 1", description="Do something")]
    if trigger_config is None:
        trigger_config = _make_trigger_config()
    return Workflow(
        delivery=WorkflowDelivery.NOW,
        id=present(workflow_id),
        user_id=USER_ID,
        title="Test Workflow",
        description="Test description",
        prompt="Execute test workflow",
        activated=activated,
        steps=steps,
        trigger_config=trigger_config,
        is_todo_workflow=False,
        error_message=error_message,
    )


def _make_create_request(
    *,
    title: str = "New Workflow",
    prompt: str = "Do something useful",
    description: str | None = "A test workflow",
    trigger_config: TriggerConfig | None = None,
    steps: list[WorkflowStep] | None = None,
    generate_immediately: bool = False,
) -> CreateWorkflowRequest:
    """Build a CreateWorkflowRequest for testing."""
    if trigger_config is None:
        trigger_config = _make_trigger_config()
    return CreateWorkflowRequest(
        delivery=WorkflowDelivery.NOW,
        title=title,
        prompt=prompt,
        description=description,
        trigger_config=trigger_config,
        steps=steps,
        generate_immediately=generate_immediately,
    )


def _make_update_request(**kwargs) -> UpdateWorkflowRequest:
    """Build an UpdateWorkflowRequest for testing."""
    return UpdateWorkflowRequest(**kwargs)


def _make_workflow_doc(workflow: Workflow | None = None, **overrides) -> WorkflowDocument:
    """Build a typed WorkflowDocument (the repository's return shape) from a Workflow."""
    wf = workflow or _make_workflow()
    data = wf.model_dump()
    data.update(overrides)
    return WorkflowDocument(**data)


# ---------------------------------------------------------------------------
# Patch-target constants
# ---------------------------------------------------------------------------

# The service now performs every DB operation through this module-level repository
# singleton; tests patch its methods instead of a raw session.
_REPO = "app.services.workflow.service.workflow_repository"

_create = partial(WorkflowService.create_workflow, created_via=WorkflowOrigin.USER_CREATED)


def _stores() -> AsyncMock:
    """Answer the repository's create the way it does: with the document it stored."""
    return AsyncMock(side_effect=lambda document: document)


# ===========================================================================
# WorkflowValidator tests
# ===========================================================================


class TestWorkflowValidator:
    """Tests for WorkflowValidator.validate_for_execution."""

    def test_valid_workflow_passes(self):
        workflow = _make_workflow(activated=True)
        # Should not raise
        WorkflowValidator.validate_for_execution(workflow)

    def test_deactivated_workflow_fails(self):
        workflow = _make_workflow(activated=False)
        with pytest.raises(ValueError, match="deactivated"):
            WorkflowValidator.validate_for_execution(workflow)

    def test_no_steps_fails(self):
        workflow = _make_workflow(steps=[])
        with pytest.raises(ValueError, match="no steps"):
            WorkflowValidator.validate_for_execution(workflow)

    def test_deactivated_and_no_steps_reports_both(self):
        workflow = _make_workflow(activated=False, steps=[])
        with pytest.raises(ValueError) as exc_info:
            WorkflowValidator.validate_for_execution(workflow)
        assert "deactivated" in str(exc_info.value)
        assert "no steps" in str(exc_info.value)


# ===========================================================================
# generate_unique_workflow_slug tests
# ===========================================================================


class TestGenerateUniqueWorkflowSlug:
    """Tests for generate_unique_workflow_slug."""

    @patch("app.services.workflow.service._slug_suffix", return_value="aabbcc")
    @patch(f"{_REPO}.find_public_slug_conflict", new_callable=AsyncMock, return_value=None)
    async def test_unique_slug_first_try(self, _mock_conflict, _mock_suffix):
        # No conflicting public workflow → the first candidate is free.
        slug = await generate_unique_workflow_slug("My Test Workflow")
        assert slug == "my-test-workflow-aabbcc"

    @patch("app.services.workflow.service._slug_suffix", side_effect=["hex001", "hex002"])
    @patch(f"{_REPO}.find_public_slug_conflict", new_callable=AsyncMock)
    async def test_slug_collision_appends_suffix(self, mock_conflict, _mock_suffix):
        # First candidate collides (a conflict doc), second is free (None).
        mock_conflict.side_effect = [_make_workflow_doc(), None]
        slug = await generate_unique_workflow_slug("My Workflow")
        assert slug == "my-workflow-hex002"

    @patch(
        "app.services.workflow.service._slug_suffix",
        side_effect=["hex001", "hex002", "hex003"],
    )
    @patch(f"{_REPO}.find_public_slug_conflict", new_callable=AsyncMock)
    async def test_slug_multiple_collisions(self, mock_conflict, _mock_suffix):
        mock_conflict.side_effect = [_make_workflow_doc(), _make_workflow_doc(), None]
        slug = await generate_unique_workflow_slug("My Workflow")
        assert slug == "my-workflow-hex003"

    @patch("app.services.workflow.service._slug_suffix", return_value="aabbcc")
    @patch("app.services.workflow.service.slugify", return_value="")
    @patch(f"{_REPO}.find_public_slug_conflict", new_callable=AsyncMock, return_value=None)
    async def test_empty_title_falls_back_to_workflow(
        self, _mock_conflict, _mock_slugify, _mock_suffix
    ):
        slug = await generate_unique_workflow_slug("")
        assert slug == "workflow-aabbcc"

    @patch(f"{_REPO}.find_public_slug_conflict", new_callable=AsyncMock, return_value=None)
    async def test_exclude_id_passed_to_query(self, mock_conflict):
        await generate_unique_workflow_slug("Test", exclude_id="wf_existing")
        assert mock_conflict.await_args.kwargs["exclude_id"] == "wf_existing"

    @patch("app.services.workflow.service._slug_suffix", return_value="aabbcc")
    @patch(f"{_REPO}.find_public_slug_conflict", new_callable=AsyncMock)
    async def test_slug_gives_up_after_max_retries(self, mock_conflict, _mock_suffix):
        # Every candidate collides — the generator exhausts its retries and raises.
        mock_conflict.return_value = _make_workflow_doc()
        with pytest.raises(RuntimeError, match="unique slug"):
            await generate_unique_workflow_slug("My Workflow")


class TestEnsurePublicWorkflowSlug:
    """A row on any public list leaves with a slug, or the backfill raises."""

    @pytest.mark.regression
    @patch(f"{_REPO}.backfill_public_slug", new_callable=AsyncMock)
    @patch(
        "app.services.workflow.service.generate_unique_workflow_slug",
        new_callable=AsyncMock,
        return_value="explore-row",
    )
    async def test_explore_only_row_is_backfilled(self, _mock_generate, mock_backfill):
        row = _make_workflow_doc(is_public=False, is_explore=True, activated=False, slug=None)
        mock_backfill.return_value = _make_workflow_doc(slug="explore-row")

        await ensure_public_workflow_slug(row)

        assert row.slug == "explore-row"
        assert mock_backfill.await_args.args == (row.id, "explore-row")

    @patch(f"{_REPO}.backfill_public_slug", new_callable=AsyncMock)
    async def test_private_row_is_left_alone(self, mock_backfill):
        row = _make_workflow_doc(is_public=False, is_explore=False, slug=None)

        await ensure_public_workflow_slug(row)

        assert row.slug is None
        mock_backfill.assert_not_awaited()

    @pytest.mark.regression
    @patch(
        f"{_REPO}.backfill_public_slug",
        new_callable=AsyncMock,
        side_effect=AlreadyExistsError("slug"),
    )
    @patch(
        "app.services.workflow.service.generate_unique_workflow_slug",
        new_callable=AsyncMock,
        return_value="taken",
    )
    async def test_exhausted_retries_raise(self, _mock_generate, _mock_backfill):
        row = _make_workflow_doc(is_public=True, slug=None)

        with pytest.raises(RuntimeError, match="backfill a slug"):
            await ensure_public_workflow_slug(row)


# ===========================================================================
# WorkflowService.create_workflow tests
# ===========================================================================


class TestCreateWorkflow:
    """Tests for WorkflowService.create_workflow."""

    @pytest.fixture(autouse=True)
    def _owners_are_users(self):
        """Answer the owner check the way the real users repository does."""
        with patch("app.utils.auth_utils.user_repository.get", new=users_get):
            yield

    @pytest.mark.regression
    @pytest.mark.parametrize("owner", [NOT_A_USER_ID, UNKNOWN_USER_ID])
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_an_owner_that_is_not_a_user_is_refused_before_the_write(
        self, mock_create, owner
    ):
        """Regression: a workflow was saved for "system", the template owner, and then ran."""
        with pytest.raises(auth_utils.OwnerNotFoundError):
            await _create(_make_create_request(), owner)

        mock_create.assert_not_awaited()

    @patch(
        "app.services.workflow.service.WorkflowQueueService.queue_workflow_generation",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_create_manual_workflow_success(self, mock_create, mock_scheduler, mock_queue):
        request = _make_create_request()
        result = await _create(request, USER_ID)

        assert isinstance(result, Workflow)
        assert result.title == "New Workflow"
        assert result.activated is True
        mock_create.assert_awaited_once()
        mock_queue.assert_awaited_once()

    @patch(
        "app.services.workflow.service.WorkflowQueueService.queue_workflow_generation",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_create_with_pre_existing_steps_skips_generation(
        self, _mock_create, mock_scheduler, mock_queue
    ):
        steps = [WorkflowStep(id="s1", title="Pre-existing", description="Already defined")]
        request = _make_create_request(steps=steps)
        result = await _create(request, USER_ID)

        assert isinstance(result, Workflow)
        # Should NOT queue generation when steps are provided
        mock_queue.assert_not_awaited()

    @patch(
        "app.services.workflow.service.compute_missing_integrations",
        new_callable=AsyncMock,
        return_value=[],
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.find_system_workflow", new_callable=AsyncMock)
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_create_returns_existing_system_workflow_instead_of_duplicate(
        self, mock_create, mock_find_system, _mock_scheduler, _mock_missing
    ):
        """A system workflow is one-per-user: reaching it again from the explore card must hand back the same workflow."""
        already_provisioned = _make_workflow()
        mock_find_system.return_value = already_provisioned

        request = _make_create_request(
            steps=[WorkflowStep(id="s1", title="Triage", description="d")]
        )
        request.system_workflow_key = "gmail:email_intelligence"

        result = await _create(request, USER_ID)

        assert result is already_provisioned
        mock_find_system.assert_awaited_once_with(USER_ID, "gmail:email_intelligence")
        mock_create.assert_not_awaited()

    @patch(
        "app.services.workflow.service.compute_missing_integrations",
        new_callable=AsyncMock,
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_create_stays_inactive_when_steps_need_unconnected_integrations(
        self, mock_create, _mock_scheduler, mock_missing
    ):
        """Supplied steps skip the generation-time gate, so a workflow needing an unconnected app is created switched off."""
        mock_missing.return_value = [IntegrationRef(id="gmail", name="Gmail")]

        request = _make_create_request(
            steps=[WorkflowStep(id="s1", title="Read inbox", description="d")]
        )
        result = await _create(request, USER_ID)

        assert result.activated is False
        mock_create.assert_awaited_once()

    @patch(
        "app.services.workflow.service.TriggerService.unregister_triggers",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.workflow.service.TriggerService.register_triggers",
        new_callable=AsyncMock,
        return_value=["trigger_1"],
    )
    @patch(
        "app.services.oauth.oauth_service.check_integration_status",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch(
        "app.services.workflow.service.compute_missing_integrations",
        new_callable=AsyncMock,
        return_value=[IntegrationRef(id="notion", name="Notion")],
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_a_workflow_created_off_registers_no_trigger(
        self, mock_create, _mock_scheduler, _mock_missing, _mock_status, mock_register, _unregister
    ):
        """Regression: a step's unconnected app left the row off while its trigger stayed live at Composio, its ids unsaved."""
        request = _make_create_request(
            trigger_config=_make_trigger_config(
                trigger_type=TriggerType.INTEGRATION, trigger_name="calendar_event_created"
            ),
            steps=[WorkflowStep(id="s1", title="File it", description="d")],
        )

        result = await _create(request, USER_ID)

        mock_register.assert_not_awaited()
        assert result.activated is False
        assert not result.trigger_config.composio_trigger_ids

    @patch(
        "app.services.workflow.service.compute_missing_integrations",
        new_callable=AsyncMock,
        return_value=[],
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_create_activates_when_no_integrations_missing(
        self, _mock_create, _mock_scheduler, _mock_missing
    ):
        """The counterpart to the above: nothing missing means it still switches on."""

        request = _make_create_request(
            steps=[WorkflowStep(id="s1", title="Remind me", description="d")]
        )
        result = await _create(request, USER_ID)

        assert result.activated is True

    @patch(
        "app.services.workflow.service.WorkflowService._generate_workflow_steps",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_create_with_generate_immediately(
        self, _mock_create, mock_scheduler, mock_get, mock_gen
    ):
        generated_wf = _make_workflow()
        mock_get.return_value = generated_wf

        request = _make_create_request(generate_immediately=True)
        result = await _create(request, USER_ID)

        mock_gen.assert_awaited_once()
        assert result == generated_wf

    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_create_schedule_workflow_schedules_execution(self, _mock_create, mock_scheduler):
        next_run = datetime.now(UTC) + timedelta(hours=1)
        trigger = _make_trigger_config(
            trigger_type=TriggerType.SCHEDULE,
            cron_expression="0 9 * * *",
            next_run=next_run,
        )
        mock_scheduler.schedule_workflow_execution = AsyncMock(return_value=True)

        request = _make_create_request(
            trigger_config=trigger,
            steps=[WorkflowStep(id="s1", title="s", description="d")],
        )
        await _create(request, USER_ID, user_timezone="America/New_York")

        mock_scheduler.schedule_workflow_execution.assert_awaited_once()

    @patch(
        "app.services.oauth.oauth_service.check_integration_status",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch(
        "app.services.workflow.integration_requirements.get_all_integrations_status",
        new_callable=AsyncMock,
        return_value={"googlecalendar": True},
    )
    @patch(
        "app.services.workflow.service.TriggerService.register_triggers",
        new_callable=AsyncMock,
        return_value=["trigger_1"],
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_create_integration_workflow_registers_triggers(
        self,
        mock_create,
        mock_scheduler,
        mock_register,
        _mock_status,
        _mock_check_status,
    ):
        trigger = _make_trigger_config(
            trigger_type=TriggerType.INTEGRATION,
            trigger_name="calendar_event_created",
        )

        request = _make_create_request(
            trigger_config=trigger,
            steps=[WorkflowStep(id="s1", title="s", description="d")],
        )
        result = await _create(request, USER_ID)

        mock_register.assert_awaited_once()
        assert result.activated is True
        mock_create.assert_awaited_once()
        assert mock_create.await_args.args[0].trigger_config.composio_trigger_ids == ["trigger_1"]

    @patch(
        "app.services.oauth.oauth_service.check_integration_status",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch(
        "app.services.workflow.integration_requirements.get_all_integrations_status",
        new_callable=AsyncMock,
        return_value={"gmail": True},
    )
    @patch(
        "app.services.workflow.service.TriggerService.register_triggers",
        new_callable=AsyncMock,
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_a_failed_trigger_registration_writes_no_workflow(
        self, mock_create, mock_scheduler, mock_register, _mock_status, _mock_check_status
    ):
        mock_register.side_effect = TriggerRegistrationError(
            "Registration failed", trigger_name="gmail_new_message"
        )
        trigger = _make_trigger_config(
            trigger_type=TriggerType.INTEGRATION,
            trigger_name="gmail_new_message",
        )

        request = _make_create_request(trigger_config=trigger)
        with pytest.raises(TriggerRegistrationError):
            await _create(request, USER_ID)

        mock_create.assert_not_awaited()

    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_create_fails_on_db_insert(self, mock_create, mock_scheduler):
        # The repository raises if the insert can't be read back; the failure
        # propagates out of create_workflow.
        mock_create.side_effect = ValueError("Failed to create workflow")

        request = _make_create_request()
        with pytest.raises(ValueError, match="Failed to create workflow"):
            await _create(request, USER_ID)

    @patch(
        "app.services.workflow.service.WorkflowQueueService.queue_workflow_generation",
        new_callable=AsyncMock,
        return_value=False,
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_create_queue_generation_failure_still_returns_workflow(
        self, _mock_create, mock_scheduler, mock_queue
    ):
        """If queueing generation fails, the workflow is still returned."""

        request = _make_create_request()
        result = await _create(request, USER_ID)

        assert isinstance(result, Workflow)

    @patch(
        "app.services.workflow.service.TriggerService.unregister_triggers",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.workflow.service.TriggerService.register_triggers",
        new_callable=AsyncMock,
        return_value=["trigger_1"],
    )
    @patch(
        "app.services.oauth.oauth_service.check_integration_status",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch(
        "app.services.workflow.service.compute_missing_integrations",
        new_callable=AsyncMock,
        return_value=[],
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.create", new_callable=AsyncMock)
    async def test_a_failed_insert_unregisters_the_triggers_it_registered(
        self, mock_create, _mock_scheduler, _mock_missing, _mock_status, mock_register, unregister
    ):
        mock_create.side_effect = RuntimeError("insert refused")
        request = _make_create_request(
            trigger_config=_make_trigger_config(
                trigger_type=TriggerType.INTEGRATION, trigger_name="calendar_event_created"
            ),
            steps=[WorkflowStep(id="s1", title="s", description="d")],
        )

        with pytest.raises(RuntimeError, match="insert refused"):
            await _create(request, USER_ID)

        workflow_id = mock_register.await_args.kwargs["owner_id"]
        unregister.assert_awaited_once_with(
            USER_ID, "calendar_event_created", ["trigger_1"], workflow_id
        )


class TestCreateWorkflowStoresWhatWasAsked:
    """The document create_workflow writes is the request, the owner and the schedule it resolved."""

    @pytest.fixture(autouse=True)
    def _seams(self):
        with (
            patch("app.utils.auth_utils.user_repository.get", new=users_get),
            patch("app.services.workflow.service.workflow_scheduler") as scheduler,
            patch(
                "app.services.workflow.service.WorkflowQueueService.queue_workflow_generation",
                new_callable=AsyncMock,
                return_value=True,
            ),
            patch(f"{_REPO}.create", new_callable=_stores) as create,
            patch(f"{_REPO}.find_system_workflow", new_callable=AsyncMock, return_value=None),
            patch(
                "app.services.workflow.service.filter_existing_integration_ids",
                new_callable=AsyncMock,
                return_value=["gmail"],
            ) as filter_ids,
        ):
            scheduler.schedule_workflow_execution = AsyncMock(return_value=True)
            self.scheduler = scheduler
            self.create = create
            self.filter_ids = filter_ids
            yield

    @staticmethod
    def _schedule(*, timezone: str | None = None) -> TriggerConfig:
        trigger = _make_trigger_config(
            trigger_type=TriggerType.SCHEDULE, cron_expression="0 9 * * *"
        )
        return trigger.model_copy(update={"timezone": timezone})

    async def test_every_field_the_caller_gave_is_stored(self):
        request = _make_create_request().model_copy(
            update={
                "icon": "rocket",
                "icon_color": "#12abEF",
                "source_integration": "gmail",
                "system_workflow_key": "gmail:email_intelligence",
                "integration_ids": ["gmail", "made-up"],
            }
        )

        await _create(request, USER_ID, source_todo_id="todo-1", source_conversation_id="conv-1")

        stored = last_await(self.create).args[0]
        assert (stored.title, stored.description, stored.prompt) == (
            "New Workflow",
            "A test workflow",
            "Do something useful",
        )
        assert (stored.icon, stored.icon_color) == ("rocket", "#12abEF")
        assert (stored.source_todo_id, stored.source_conversation_id) == ("todo-1", "conv-1")
        assert (stored.source_integration, stored.system_workflow_key) == (
            "gmail",
            "gmail:email_intelligence",
        )
        assert stored.integration_ids == ["gmail"]
        self.filter_ids.assert_awaited_once_with(["gmail", "made-up"])

    @pytest.mark.parametrize(
        ("source", "worded_through", "titled_by_gaia"),
        [
            (None, 0, True),
            ({"user_id": "someone-else"}, 0, True),
            ({"user_id": USER_ID}, None, False),
            ({"user_id": None, "is_explore": True, "activated": False}, None, False),
        ],
        ids=["gone", "someone else's", "the user's own", "an explore template"],
    )
    async def test_a_copy_is_the_users_words_only_when_its_source_is(
        self,
        source: dict[str, object] | None,
        worded_through: int | None,
        titled_by_gaia: bool,
    ):
        found = source and WorkflowDocument.model_validate(_make_workflow().model_dump() | source)
        request = _make_create_request().model_copy(update={"copied_from": "wf_source"})
        with patch(f"{_REPO}.get", new=AsyncMock(return_value=found)) as get:
            await _create(request, USER_ID)

        get.assert_awaited_once_with("wf_source")
        stored = last_await(self.create).args[0]
        assert (stored.worded_through_seq, stored.titled_by_gaia) == (
            worded_through,
            titled_by_gaia,
        )

    @pytest.mark.parametrize("description", ["A test workflow", None])
    async def test_text_someone_else_published_is_not_the_users(
        self, nobody_elses_words: AsyncMock, description: str | None
    ):
        nobody_elses_words.return_value = RepeatedWording(title=False, description=True)

        await _create(_make_create_request(description=description), USER_ID)

        nobody_elses_words.assert_awaited_once_with(
            USER_ID, title="New Workflow", description=description or ""
        )
        stored = last_await(self.create).args[0]
        assert (stored.worded_through_seq, stored.titled_by_gaia) == (0, False)

    @pytest.mark.parametrize("origin", [WorkflowOrigin.SYSTEM, WorkflowOrigin.TODO_REQUESTED])
    async def test_text_our_code_wrote_is_not_compared(
        self, nobody_elses_words: AsyncMock, origin: WorkflowOrigin
    ):
        await WorkflowService.create_workflow(_make_create_request(), USER_ID, created_via=origin)

        nobody_elses_words.assert_not_awaited()
        stored = last_await(self.create).args[0]
        assert (stored.worded_through_seq, stored.titled_by_gaia) == (None, False)

    async def test_the_origin_the_caller_named_is_stored(self):
        await WorkflowService.create_workflow(
            _make_create_request(), USER_ID, created_via=WorkflowOrigin.CHAT_AGENT
        )

        assert last_await(self.create).args[0].created_via == WorkflowOrigin.CHAT_AGENT

    async def test_a_workflow_with_no_description_is_stored_with_an_empty_one(self):
        await _create(_make_create_request(description=None), USER_ID)

        assert last_await(self.create).args[0].description == ""

    @pytest.mark.parametrize(
        ("schedule_zone", "user_zone", "stored_zone"),
        [
            (None, "America/New_York", "America/New_York"),
            ("Europe/Paris", "America/New_York", "Europe/Paris"),
            (None, None, "UTC"),
        ],
        ids=["the user's zone", "the schedule's own zone wins", "UTC when neither is known"],
    )
    async def test_a_schedule_runs_in_the_zone_it_was_authored_against(
        self, schedule_zone: str | None, user_zone: str | None, stored_zone: str
    ):
        request = _make_create_request(
            trigger_config=self._schedule(timezone=schedule_zone),
            steps=[WorkflowStep(id="s1", title="s", description="d")],
        )

        result = await _create(request, USER_ID, user_timezone=user_zone)

        assert result.trigger_config.timezone == stored_zone
        assert result.trigger_config.next_run is not None
        local_next_run = result.trigger_config.next_run.astimezone(ZoneInfo(stored_zone))
        assert (local_next_run.hour, local_next_run.minute) == (9, 0)

    async def test_a_workflow_that_is_not_a_schedule_gets_no_zone(self):
        request = _make_create_request(steps=[WorkflowStep(id="s1", title="s", description="d")])

        result = await _create(request, USER_ID, user_timezone="America/New_York")

        assert result.trigger_config.timezone is None

    async def test_an_active_schedule_is_armed_for_its_next_run_on_its_cron(self):
        request = _make_create_request(
            trigger_config=self._schedule(),
            steps=[WorkflowStep(id="s1", title="s", description="d")],
        )

        result = await _create(request, USER_ID)

        self.scheduler.schedule_workflow_execution.assert_awaited_once_with(
            result.id, result.trigger_config.next_run, repeat="0 9 * * *"
        )

    async def test_a_schedule_waiting_on_an_integration_is_not_armed(self):
        request = _make_create_request(
            trigger_config=self._schedule(),
            steps=[WorkflowStep(id="s1", title="Read inbox", description="d")],
        )

        with patch(
            "app.services.workflow.service.compute_missing_integrations",
            new_callable=AsyncMock,
            return_value=[IntegrationRef(id="gmail", name="Gmail")],
        ):
            result = await _create(request, USER_ID)

        assert result.activated is False
        self.scheduler.schedule_workflow_execution.assert_not_awaited()

    @pytest.mark.parametrize(
        ("connected", "status"), [(True, "activated"), (False, "pending_connection")]
    )
    async def test_the_created_workflow_is_on_the_wide_event_with_its_status(
        self, connected: bool, status: str
    ):
        missing = [] if connected else [IntegrationRef(id="gmail", name="Gmail")]
        request = _make_create_request(steps=[WorkflowStep(id="s1", title="s", description="d")])

        with patch(
            "app.services.workflow.service.compute_missing_integrations",
            new_callable=AsyncMock,
            return_value=missing,
        ):
            async with captured_wide_event() as event:
                result = await _create(request, USER_ID)

        assert event["workflow"] == {
            "id": result.id,
            "status": status,
            "title": "New Workflow",
            "trigger_type": str(TriggerType.MANUAL),
            "step_count": 1,
        }

    @patch(
        "app.services.workflow.service.TriggerService.unregister_triggers",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.workflow.service.TriggerService.register_triggers",
        new_callable=AsyncMock,
        return_value=[],
    )
    @patch(
        "app.services.oauth.oauth_service.check_integration_status",
        new_callable=AsyncMock,
        return_value=True,
    )
    async def test_a_failed_insert_unregisters_nothing_when_no_trigger_was_registered(
        self, _mock_status, _mock_register, unregister
    ):
        self.create.side_effect = RuntimeError("insert refused")
        request = _make_create_request(
            trigger_config=_make_trigger_config(
                trigger_type=TriggerType.INTEGRATION, trigger_name="calendar_event_created"
            ),
            steps=[WorkflowStep(id="s1", title="s", description="d")],
        )

        with (
            patch(
                "app.services.workflow.service.compute_missing_integrations",
                new_callable=AsyncMock,
                return_value=[],
            ),
            pytest.raises(RuntimeError, match="insert refused"),
        ):
            await _create(request, USER_ID)

        unregister.assert_not_awaited()


# ===========================================================================
# WorkflowService.get_workflow tests
# ===========================================================================


class TestBriefDeliveryWhileBriefsOff:
    """With briefs off, a workflow may not send its results to a brief that never comes."""

    @pytest.fixture(autouse=True)
    def _briefs_are_off(self):
        with (
            patch("app.utils.auth_utils.user_repository.get", new=users_get),
            patch.object(briefing_state_repository, "state_for", new=briefs_on(NO_BRIEFS)),
        ):
            yield

    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_creating_a_brief_workflow_is_refused_before_the_write(self, mock_create):
        request = _make_create_request().model_copy(update={"delivery": WorkflowDelivery.BRIEF})

        with pytest.raises(AppError) as refused:
            await _create(request, USER_ID)

        assert (refused.value.status_code, refused.value.code) == (409, BRIEFS_OFF)
        mock_create.assert_not_awaited()

    @patch(
        "app.services.workflow.service.WorkflowQueueService.queue_workflow_generation",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_a_workflow_that_tells_the_user_now_is_still_created(
        self, mock_create, _mock_scheduler, _mock_queue
    ):
        result = await _create(_make_create_request(), USER_ID)

        assert result.delivery is WorkflowDelivery.NOW
        mock_create.assert_awaited_once()

    @patch("app.services.workflow.service.WorkflowService.get_workflow", new_callable=AsyncMock)
    @patch(f"{_REPO}.update_for_user", new_callable=AsyncMock)
    async def test_moving_a_workflow_onto_the_brief_is_refused_before_the_write(
        self, mock_update, mock_get
    ):
        mock_get.return_value = _make_workflow()

        with pytest.raises(AppError) as refused:
            await WorkflowService.update_workflow(
                WORKFLOW_ID, UpdateWorkflowRequest(delivery=WorkflowDelivery.BRIEF), USER_ID
            )

        assert (refused.value.status_code, refused.value.code) == (409, BRIEFS_OFF)
        mock_update.assert_not_awaited()

    @patch("app.services.workflow.service.WorkflowService.get_workflow", new_callable=AsyncMock)
    @patch(f"{_REPO}.update_for_user", new_callable=AsyncMock)
    async def test_moving_a_workflow_off_the_brief_still_goes_through(self, mock_update, mock_get):
        wf = _make_workflow()
        mock_get.side_effect = [wf, wf]
        mock_update.return_value = _make_workflow_doc(wf)

        result = await WorkflowService.update_workflow(
            WORKFLOW_ID, UpdateWorkflowRequest(delivery=WorkflowDelivery.SILENT), USER_ID
        )

        assert result is not None
        mock_update.assert_awaited_once()


class TestGetWorkflow:
    """Tests for WorkflowService.get_workflow."""

    @patch(f"{_REPO}.get_for_user", new_callable=AsyncMock)
    async def test_get_workflow_found(self, mock_get_for_user):
        wf = _make_workflow()
        mock_get_for_user.return_value = _make_workflow_doc(wf)

        result = await WorkflowService.get_workflow(WORKFLOW_ID, USER_ID)
        assert result is not None
        assert result.title == "Test Workflow"
        mock_get_for_user.assert_awaited_once_with(WORKFLOW_ID, USER_ID)

    @patch(f"{_REPO}.get_for_user", new_callable=AsyncMock, return_value=None)
    async def test_get_workflow_not_found(self, _mock_get_for_user):
        result = await WorkflowService.get_workflow("nonexistent", USER_ID)
        assert result is None

    @patch(f"{_REPO}.get_for_user", new_callable=AsyncMock)
    async def test_get_workflow_db_error_raises(self, mock_get_for_user):
        mock_get_for_user.side_effect = Exception("DB connection lost")

        with pytest.raises(Exception, match="DB connection lost"):
            await WorkflowService.get_workflow(WORKFLOW_ID, USER_ID)


# ===========================================================================
# WorkflowService.list_workflows tests
# ===========================================================================


class TestListWorkflows:
    """Tests for WorkflowService.list_workflows."""

    @pytest.fixture(autouse=True)
    def mock_integrations_status(self):
        with patch(
            "app.services.workflow.service.get_all_integrations_status",
            new_callable=AsyncMock,
            return_value={},
        ):
            yield

    @patch(f"{_REPO}.list_for_user", new_callable=AsyncMock)
    async def test_list_workflows_returns_workflows(self, mock_list):
        mock_list.return_value = [_make_workflow_doc(_make_workflow())]

        result, total = await WorkflowService.list_workflows(USER_ID)
        assert len(result) == 1
        assert isinstance(result[0], Workflow)
        # Unpaginated: total is derived from the rows, no separate count query.
        assert total == 1

    @patch(f"{_REPO}.list_for_user", new_callable=AsyncMock)
    async def test_list_workflows_enriches_integration_requirements(self, mock_list):
        # A step category mapped to the OAUTH catalog makes the workflow require that integration; connection
        # status is resolved in a single call keyed on the user id — pin both the enriched fields and that call.
        workflow = _make_workflow(
            steps=[
                WorkflowStep(
                    id="step_0",
                    title="Send the email",
                    category="gmail",
                    description="Draft and send the email",
                )
            ]
        )
        mock_list.return_value = [_make_workflow_doc(workflow)]

        with patch(
            "app.services.workflow.service.get_all_integrations_status",
            new_callable=AsyncMock,
        ) as mock_status:
            mock_status.return_value = {"gmail": True}
            result, _total = await WorkflowService.list_workflows(USER_ID)

        mock_status.assert_awaited_once_with(USER_ID)
        assert result[0].required_integrations == [IntegrationRef(id="gmail", name="Gmail")]
        assert result[0].missing_integrations == []

    @patch(f"{_REPO}.list_for_user", new_callable=AsyncMock, return_value=[])
    async def test_list_workflows_empty(self, _mock_list):
        result, total = await WorkflowService.list_workflows(USER_ID)
        assert result == []
        assert total == 0

    @patch(f"{_REPO}.list_for_user", new_callable=AsyncMock, return_value=[])
    async def test_list_workflows_excludes_todo_workflows_by_default(self, mock_list):
        await WorkflowService.list_workflows(USER_ID, exclude_todo_workflows=True)

        # The todo-exclusion filter is the repository's contract; the service just
        # forwards the flag (and the unpaginated limit/offset).
        mock_list.assert_awaited_once_with(
            USER_ID, unlisted_keys=UNLISTED_KEYS, exclude_todo_workflows=True, limit=None, offset=0
        )

    @patch(f"{_REPO}.list_for_user", new_callable=AsyncMock, return_value=[])
    async def test_list_workflows_includes_todo_workflows_when_false(self, mock_list):
        await WorkflowService.list_workflows(USER_ID, exclude_todo_workflows=False)

        mock_list.assert_awaited_once_with(
            USER_ID, unlisted_keys=UNLISTED_KEYS, exclude_todo_workflows=False, limit=None, offset=0
        )

    @patch(f"{_REPO}.list_for_user", new_callable=AsyncMock)
    async def test_list_workflows_returns_all_repo_rows(self, mock_list):
        # Malformed-row skipping now lives in the repository (each row is validated
        # into a typed WorkflowDocument there); the service faithfully returns every
        # row the repository yields.
        mock_list.return_value = [
            _make_workflow_doc(_make_workflow(workflow_id="wf_a")),
            _make_workflow_doc(_make_workflow(workflow_id="wf_b")),
        ]

        result, total = await WorkflowService.list_workflows(USER_ID)
        assert len(result) == 2
        assert total == 2

    @patch(f"{_REPO}.count_for_user", new_callable=AsyncMock, return_value=42)
    @patch(f"{_REPO}.list_for_user", new_callable=AsyncMock, return_value=[])
    async def test_list_workflows_paginated_forwards_and_counts(self, mock_list, mock_count):
        # A paginated caller: limit/offset are forwarded to the repo and the repo's
        # full match count (not len(result)) is reported as total.
        _result, total = await WorkflowService.list_workflows(USER_ID, limit=10, offset=20)

        mock_list.assert_awaited_once_with(
            USER_ID, unlisted_keys=UNLISTED_KEYS, exclude_todo_workflows=True, limit=10, offset=20
        )
        mock_count.assert_awaited_once_with(
            USER_ID, unlisted_keys=UNLISTED_KEYS, exclude_todo_workflows=True
        )
        assert total == 42

    @patch(f"{_REPO}.count_for_user", new_callable=AsyncMock)
    @patch(f"{_REPO}.list_for_user", new_callable=AsyncMock)
    async def test_list_workflows_skips_count_when_unpaginated(self, mock_list, mock_count):
        # An unpaginated fetch already holds every match, so total is derived from
        # the rows and the second count round-trip is skipped.
        mock_list.return_value = [_make_workflow_doc(_make_workflow())]

        _result, total = await WorkflowService.list_workflows(USER_ID)

        mock_count.assert_not_awaited()
        assert total == 1

    @patch(f"{_REPO}.list_for_user", new_callable=AsyncMock)
    async def test_list_workflows_db_error_raises(self, mock_list):
        mock_list.side_effect = Exception("DB error")

        with pytest.raises(Exception, match="DB error"):
            await WorkflowService.list_workflows(USER_ID)


# ===========================================================================
# WorkflowService.update_workflow tests
# ===========================================================================


class TestUpdateWorkflow:
    """Tests for WorkflowService.update_workflow."""

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.update_for_user", new_callable=AsyncMock)
    async def test_update_title_success(self, mock_update, mock_get):
        wf = _make_workflow()
        updated_wf = _make_workflow()
        updated_wf.title = "Updated Title"
        mock_get.side_effect = [wf, updated_wf]
        mock_update.return_value = _make_workflow_doc(updated_wf)

        request = _make_update_request(title="Updated Title")
        result = await WorkflowService.update_workflow(WORKFLOW_ID, request, USER_ID)

        assert result is not None
        assert result.title == "Updated Title"

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.update_for_user", new_callable=AsyncMock)
    async def test_making_results_silent_drops_their_channel(self, mock_update, mock_get):
        wf = _make_workflow()
        mock_get.side_effect = [wf, wf]
        mock_update.return_value = _make_workflow_doc(wf)

        await WorkflowService.update_workflow(
            WORKFLOW_ID, _make_update_request(delivery=WorkflowDelivery.SILENT), USER_ID
        )

        written = mock_update.await_args.args[2].model_dump(exclude_unset=True)
        assert written["delivery"] is WorkflowDelivery.SILENT
        assert "delivery_channel" in written and written["delivery_channel"] is None

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.update_for_user", new_callable=AsyncMock)
    async def test_a_channel_for_results_that_are_never_sent_is_refused(
        self, mock_update, mock_get
    ):
        wf = _make_workflow()
        wf.delivery = WorkflowDelivery.BRIEF
        mock_get.return_value = wf

        with pytest.raises(AppError) as refused:
            await WorkflowService.update_workflow(
                WORKFLOW_ID,
                _make_update_request(delivery_channel=NotificationChannel.WHATSAPP),
                USER_ID,
            )

        assert refused.value.status_code == 422
        assert refused.value.message == "Only a workflow whose results are sent now has a channel"
        assert refused.value.why == "delivery is 'brief', which sends nothing anywhere"
        assert refused.value.fix == "send delivery 'now' with the channel, or leave the channel out"
        assert refused.value.meta == {"workflow_id": WORKFLOW_ID}
        mock_update.assert_not_awaited()

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.update_for_user", new_callable=AsyncMock)
    async def test_an_edit_that_leaves_delivery_alone_never_clears_the_channel(
        self, mock_update, mock_get
    ):
        wf = _make_workflow()
        wf.delivery = WorkflowDelivery.BRIEF
        mock_get.side_effect = [wf, wf]
        mock_update.return_value = _make_workflow_doc(wf)

        await WorkflowService.update_workflow(
            WORKFLOW_ID, _make_update_request(title="Renamed"), USER_ID
        )

        written = mock_update.await_args.args[2].model_dump(exclude_unset=True)
        assert "delivery_channel" not in written

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.update_for_user", new_callable=AsyncMock)
    async def test_email_is_refused_as_where_results_go(self, mock_update, mock_get):
        mock_get.return_value = _make_workflow()

        with pytest.raises(AppError) as refused:
            await WorkflowService.update_workflow(
                WORKFLOW_ID,
                _make_update_request(delivery_channel=NotificationChannel.EMAIL),
                USER_ID,
            )

        assert refused.value.status_code == 422
        assert refused.value.message == "A workflow's result cannot be sent by email"
        assert refused.value.why == "the email channel renders no workflow result"
        assert refused.value.fix == "pick a chat app, or leave the channel out"
        assert refused.value.meta == {"workflow_id": WORKFLOW_ID}
        mock_update.assert_not_awaited()

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    async def test_update_workflow_not_found(self, mock_get):
        mock_get.return_value = None

        request = _make_update_request(title="Updated")
        result = await WorkflowService.update_workflow("nonexistent", request, USER_ID)

        assert result is None

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.update_for_user", new_callable=AsyncMock, return_value=None)
    async def test_update_matched_count_zero_returns_none(self, _mock_update, mock_get):
        mock_get.return_value = _make_workflow()

        request = _make_update_request(title="Updated")
        result = await WorkflowService.update_workflow(WORKFLOW_ID, request, USER_ID)

        assert result is None

    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.update_for_user", new_callable=AsyncMock)
    async def test_update_trigger_config_reschedules(self, mock_update, mock_get, mock_scheduler):
        next_run = datetime.now(UTC) + timedelta(hours=2)
        old_trigger = _make_trigger_config(
            trigger_type=TriggerType.SCHEDULE,
            cron_expression="0 8 * * *",
        )
        new_trigger = _make_trigger_config(
            trigger_type=TriggerType.SCHEDULE,
            cron_expression="0 10 * * *",
            next_run=next_run,
        )
        wf = _make_workflow(trigger_config=old_trigger, activated=True)
        updated_wf = _make_workflow(trigger_config=new_trigger)
        mock_get.side_effect = [wf, updated_wf]
        mock_update.return_value = _make_workflow_doc(updated_wf)
        mock_scheduler.reschedule_workflow = AsyncMock(return_value=True)

        request = _make_update_request(trigger_config=new_trigger)
        result = await WorkflowService.update_workflow(
            WORKFLOW_ID, request, USER_ID, user_timezone="UTC"
        )

        mock_scheduler.reschedule_workflow.assert_awaited_once()
        assert result is not None

    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.update_for_user", new_callable=AsyncMock)
    async def test_a_timezone_move_reschedules_from_the_given_base(
        self, mock_update, mock_get, mock_scheduler
    ):
        """Same cron on a new clock is a new schedule, counted from next_run_base."""
        old_trigger = _make_trigger_config(
            trigger_type=TriggerType.SCHEDULE, cron_expression="0 8 * * *"
        ).model_copy(update={"timezone": "UTC"})
        new_trigger = old_trigger.model_copy(update={"timezone": "Asia/Kolkata"})
        wf = _make_workflow(trigger_config=old_trigger, activated=True)
        mock_get.side_effect = [wf, _make_workflow(trigger_config=new_trigger)]
        mock_update.return_value = _make_workflow_doc(wf)
        mock_scheduler.reschedule_workflow = AsyncMock(return_value=True)
        base = datetime(2026, 10, 13, 18, 30, tzinfo=UTC)  # 14 Oct, local midnight

        await WorkflowService.update_workflow(
            WORKFLOW_ID,
            _make_update_request(trigger_config=new_trigger),
            USER_ID,
            next_run_base=base,
        )

        workflow_id, next_run = last_await(mock_scheduler.reschedule_workflow).args
        assert workflow_id == WORKFLOW_ID
        assert next_run == datetime(2026, 10, 14, 2, 30, tzinfo=UTC)  # 08:00 IST that day

    @pytest.mark.parametrize(
        ("activated", "new_cron", "rearmed"),
        [(True, "0 9 * * *", True), (True, "0 8 * * *", False), (False, "0 9 * * *", False)],
        ids=["a changed schedule", "an untouched schedule", "a switched-off workflow"],
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.update_for_user", new_callable=AsyncMock)
    async def test_only_a_changed_schedule_on_a_live_workflow_is_rearmed(
        self,
        mock_update,
        mock_get,
        mock_scheduler,
        activated: bool,
        new_cron: str,
        rearmed: bool,
    ):
        trigger = _make_trigger_config(
            trigger_type=TriggerType.SCHEDULE, cron_expression="0 8 * * *"
        ).model_copy(update={"timezone": "UTC"})
        wf = _make_workflow(trigger_config=trigger, activated=activated)
        mock_get.side_effect = [wf, wf]
        mock_update.return_value = _make_workflow_doc(wf)
        mock_scheduler.reschedule_workflow = AsyncMock(return_value=True)

        await WorkflowService.update_workflow(
            WORKFLOW_ID,
            _make_update_request(
                trigger_config=trigger.model_copy(update={"cron_expression": new_cron})
            ),
            USER_ID,
        )

        assert mock_scheduler.reschedule_workflow.await_count == int(rearmed)

    @patch(
        "app.services.workflow.service.TriggerService.unregister_triggers",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch(
        "app.services.workflow.service.TriggerService.register_triggers",
        new_callable=AsyncMock,
        return_value=["new_trigger_id"],
    )
    @patch(
        "app.services.workflow.service.WorkflowService._register_integration_triggers",
        new_callable=AsyncMock,
        return_value=["new_trigger_id"],
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.update_for_user", new_callable=AsyncMock)
    async def test_update_integration_trigger_re_registers(
        self,
        mock_update,
        mock_get,
        mock_scheduler,
        mock_register_int,
        mock_register,
        mock_unregister,
    ):
        old_trigger = _make_trigger_config(
            trigger_type=TriggerType.INTEGRATION,
            trigger_name="slack_new_message",
            composio_trigger_ids=["old_id_1"],
        )
        new_trigger = _make_trigger_config(
            trigger_type=TriggerType.INTEGRATION,
            trigger_name="slack_new_message",
        )
        wf = _make_workflow(trigger_config=old_trigger, activated=True)
        updated_wf = _make_workflow(trigger_config=new_trigger)
        mock_get.side_effect = [wf, updated_wf]
        mock_update.return_value = _make_workflow_doc(updated_wf)

        request = _make_update_request(trigger_config=new_trigger)
        result = await WorkflowService.update_workflow(WORKFLOW_ID, request, USER_ID)

        # New triggers registered, old unregistered
        mock_register_int.assert_awaited_once()
        mock_unregister.assert_awaited_once_with(
            USER_ID, "slack_new_message", ["old_id_1"], WORKFLOW_ID
        )
        assert result is not None


_GAIA_GATE = AuthoredGate(condition="the email is from a customer", author=GateAuthor.GAIA)


def _gated_gmail_workflow() -> Workflow:
    workflow = _make_workflow(
        trigger_config=_make_trigger_config(
            trigger_type=TriggerType.INTEGRATION, trigger_name="gmail_new_message"
        ),
        activated=False,
    )
    workflow.gate = _GAIA_GATE
    return workflow


class TestUpdateWorkflowGate:
    """The gate is a sibling of trigger_config: absent keeps it, null removes it, a value replaces it."""

    @pytest.fixture
    def repo(self):
        current = _gated_gmail_workflow()
        with (
            patch(
                "app.services.workflow.service.WorkflowService.get_workflow",
                AsyncMock(return_value=current),
            ),
            patch(
                f"{_REPO}.update_for_user", AsyncMock(return_value=_make_workflow_doc(current))
            ) as update,
            patch("app.services.workflow.service.workflow_scheduler"),
        ):
            yield update

    @pytest.fixture(autouse=True)
    def gate_capture(self):
        with patch("app.services.triggers.gate_edits.capture") as capture:
            yield capture

    @staticmethod
    def _written(update: AsyncMock) -> dict[str, object]:
        """Return the update the repository was handed, as it serialises it."""
        return last_await(update).args[2].model_dump(exclude_unset=True)

    async def test_turning_the_gate_off_keeps_its_condition_and_author(
        self, repo: AsyncMock, gate_capture: MagicMock
    ) -> None:
        request = UpdateWorkflowRequest.model_validate({"gate": {"enabled": False}})

        await WorkflowService.update_workflow(WORKFLOW_ID, request, USER_ID)

        assert (
            self._written(repo)["gate"]
            == _GAIA_GATE.model_copy(update={"enabled": False}).model_dump()
        )
        gate_capture.assert_called_once_with(
            UserId(USER_ID),
            TriggerGateEdited(owner_type="workflow", action="disabled", gate_kind="authored"),
        )

    async def test_an_edit_that_leaves_the_gate_alone_reports_nothing(
        self, repo: AsyncMock, gate_capture: MagicMock
    ) -> None:
        await WorkflowService.update_workflow(
            WORKFLOW_ID, _make_update_request(title="Renamed"), USER_ID
        )

        gate_capture.assert_not_called()

    async def test_an_edit_that_names_no_gate_keeps_it(self, repo: AsyncMock) -> None:
        await WorkflowService.update_workflow(
            WORKFLOW_ID, _make_update_request(title="Renamed"), USER_ID
        )

        # Whose words the description is does not change with the title.
        assert self._written(repo) == {"title": "Renamed", "titled_by_gaia": False}

    async def test_a_trigger_rebuilt_from_the_editor_keeps_the_gate(self, repo: AsyncMock) -> None:
        request = _make_update_request(
            trigger_config=_make_trigger_config(
                trigger_type=TriggerType.INTEGRATION, trigger_name="gmail_new_message"
            )
        )

        await WorkflowService.update_workflow(WORKFLOW_ID, request, USER_ID)

        assert "gate" not in self._written(repo)

    async def test_a_null_gate_removes_it(self, repo: AsyncMock) -> None:
        await WorkflowService.update_workflow(WORKFLOW_ID, _make_update_request(gate=None), USER_ID)

        assert self._written(repo)["gate"] is None

    async def test_a_sent_condition_is_stored_as_the_users(self, repo: AsyncMock) -> None:
        request = UpdateWorkflowRequest.model_validate(
            {"gate": {"condition": "the email is about an invoice", "author": "gaia"}}
        )

        await WorkflowService.update_workflow(WORKFLOW_ID, request, USER_ID)

        stored = self._written(repo)["gate"]
        assert Workflow.model_validate(
            {**_gated_gmail_workflow().model_dump(), "gate": stored}
        ).gate == AuthoredGate(condition="the email is about an invoice", author=GateAuthor.USER)

    async def test_an_unchanged_condition_keeps_its_author(self, repo: AsyncMock) -> None:
        request = UpdateWorkflowRequest.model_validate(
            {"gate": {"condition": _GAIA_GATE.condition, "enabled": False}}
        )

        await WorkflowService.update_workflow(WORKFLOW_ID, request, USER_ID)

        stored = self._written(repo)["gate"]
        assert Workflow.model_validate(
            {**_gated_gmail_workflow().model_dump(), "gate": stored}
        ).gate == AuthoredGate(
            condition=_GAIA_GATE.condition, author=GateAuthor.GAIA, enabled=False
        )

    async def test_moving_off_an_integration_trigger_drops_the_gate_in_the_same_write(
        self, repo: AsyncMock
    ) -> None:
        request = _make_update_request(
            trigger_config=_make_trigger_config(trigger_type=TriggerType.MANUAL)
        )

        await WorkflowService.update_workflow(WORKFLOW_ID, request, USER_ID)

        assert self._written(repo)["gate"] is None
        written_trigger = last_await(repo).args[2].trigger_config
        assert written_trigger is not None
        assert written_trigger.type is TriggerType.MANUAL

    @pytest.mark.parametrize(
        "request_fields",
        [
            {"trigger_config": {"type": "manual"}, "gate": {"condition": "always"}},
            {"gate": {"condition": "always"}},
        ],
        ids=["with-the-trigger-change", "on-a-manual-workflow"],
    )
    async def test_a_gate_on_a_trigger_with_no_event_is_refused(
        self, repo: AsyncMock, request_fields: dict[str, object]
    ) -> None:
        manual = _make_workflow(
            trigger_config=_make_trigger_config(trigger_type=TriggerType.MANUAL)
        )
        request = UpdateWorkflowRequest.model_validate(request_fields)

        with (
            patch(
                "app.services.workflow.service.WorkflowService.get_workflow",
                AsyncMock(
                    return_value=manual
                    if "trigger_config" not in request_fields
                    else _gated_gmail_workflow()
                ),
            ),
            pytest.raises(AppError) as refused,
        ):
            await WorkflowService.update_workflow(WORKFLOW_ID, request, USER_ID)

        assert (
            refused.value.status_code,
            refused.value.message,
            refused.value.why,
            refused.value.fix,
            refused.value.meta,
        ) == (
            422,
            "Only a workflow started by an integration event can have a gate",
            "a gate reads the event that fired the workflow; this trigger has none",
            "send gate null, or switch the trigger to an integration event",
            {"workflow_id": WORKFLOW_ID},
        )
        repo.assert_not_awaited()


class TestCreateWorkflowGate:
    """A create's runs_only_when is GAIA's drafted condition, whatever author the client claims."""

    @pytest.fixture
    def stored(self):
        with (
            patch("app.utils.auth_utils.user_repository.get", new=users_get),
            patch(
                "app.services.oauth.oauth_service.check_integration_status",
                AsyncMock(return_value=True),
            ),
            patch(
                "app.services.workflow.integration_requirements.get_all_integrations_status",
                AsyncMock(return_value={"gmail": True}),
            ),
            patch(
                "app.services.workflow.service.TriggerService.register_triggers",
                AsyncMock(return_value=["trigger_1"]),
            ),
            patch("app.services.workflow.service.workflow_scheduler"),
            patch(f"{_REPO}.create", new_callable=_stores) as create,
        ):
            yield create

    @staticmethod
    def _request(**fields: object) -> CreateWorkflowRequest:
        return CreateWorkflowRequest.model_validate(
            {
                "title": "Billing replies",
                "prompt": "Draft a reply to the billing email",
                "trigger_config": {"type": "integration", "trigger_name": "gmail_new_message"},
                "steps": [{"id": "s1", "title": "Draft", "description": "Draft the reply"}],
                "delivery": "now",
                **fields,
            }
        )

    async def test_a_drafted_condition_is_stored_as_gaias_gate(self, stored: AsyncMock) -> None:
        await _create(self._request(runs_only_when="the email is about billing"), USER_ID)

        assert last_await(stored).args[0].gate == AuthoredGate(
            condition="the email is about billing", author=GateAuthor.GAIA
        )

    async def test_a_client_sent_author_is_ignored(self, stored: AsyncMock) -> None:
        request = self._request(
            runs_only_when="the email is about billing",
            author="user",
            gate={"kind": "authored", "condition": "anything", "author": "user"},
        )

        await _create(request, USER_ID)

        assert last_await(stored).args[0].gate == AuthoredGate(
            condition="the email is about billing", author=GateAuthor.GAIA
        )

    async def test_a_create_with_no_condition_has_no_gate(self, stored: AsyncMock) -> None:
        await _create(self._request(), USER_ID)

        assert last_await(stored).args[0].gate is None

    def test_a_condition_on_a_trigger_with_no_event_is_refused_at_the_request(self) -> None:
        with pytest.raises(ValidationError) as refused:
            self._request(trigger_config={"type": "manual"}, runs_only_when="always")

        assert (
            refused.value.errors()[0]["msg"]
            == "Value error, runs_only_when needs an integration trigger"
        )


# ===========================================================================
# WorkflowService.delete_workflow tests
# ===========================================================================


class TestDeleteWorkflow:
    """Tests for WorkflowService.delete_workflow."""

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.delete_for_user", new_callable=AsyncMock, return_value=True)
    async def test_delete_success(self, mock_delete, mock_get):
        mock_get.return_value = _make_workflow()

        result = await WorkflowService.delete_workflow(WORKFLOW_ID, USER_ID)
        assert result is True
        mock_delete.assert_awaited_once()

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.delete_for_user", new_callable=AsyncMock, return_value=False)
    async def test_delete_not_found(self, _mock_delete, mock_get):
        mock_get.return_value = None

        result = await WorkflowService.delete_workflow("nonexistent", USER_ID)
        assert result is False

    @patch(
        "app.services.workflow.service.TriggerService.unregister_triggers",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.delete_for_user", new_callable=AsyncMock, return_value=True)
    async def test_delete_with_integration_triggers_unregisters(
        self, _mock_delete, mock_get, mock_unregister
    ):
        trigger = _make_trigger_config(
            trigger_type=TriggerType.INTEGRATION,
            trigger_name="calendar_event_created",
            composio_trigger_ids=["tid_1", "tid_2"],
        )
        wf = _make_workflow(trigger_config=trigger)
        mock_get.return_value = wf

        result = await WorkflowService.delete_workflow(WORKFLOW_ID, USER_ID)
        assert result is True
        mock_unregister.assert_awaited_once()

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.delete_for_user", new_callable=AsyncMock, return_value=True)
    async def test_delete_scheduled_workflow_no_scheduler_teardown(self, mock_delete, mock_get):
        """A scheduled workflow's liveness is governed by the claim gate, so delete does no scheduler teardown."""
        trigger = _make_trigger_config(
            trigger_type=TriggerType.SCHEDULE,
            cron_expression="0 9 * * *",
        )
        mock_get.return_value = _make_workflow(trigger_config=trigger)

        result = await WorkflowService.delete_workflow(WORKFLOW_ID, USER_ID)
        assert result is True
        mock_delete.assert_awaited_once()

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.delete_for_user", new_callable=AsyncMock)
    async def test_delete_db_error_raises(self, mock_delete, mock_get):
        mock_get.return_value = _make_workflow()
        mock_delete.side_effect = Exception("DB error")

        with pytest.raises(Exception, match="DB error"):
            await WorkflowService.delete_workflow(WORKFLOW_ID, USER_ID)

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.delete_for_user", new_callable=AsyncMock, return_value=True)
    async def test_delete_with_triggers_but_no_trigger_name_skips_unregister(
        self, _mock_delete, mock_get
    ):
        """If trigger_ids exist but trigger_name is None, unregister is skipped."""
        trigger = _make_trigger_config(
            trigger_type=TriggerType.INTEGRATION,
            trigger_name=None,
            composio_trigger_ids=["tid_1"],
        )
        wf = _make_workflow(trigger_config=trigger)
        mock_get.return_value = wf

        result = await WorkflowService.delete_workflow(WORKFLOW_ID, USER_ID)
        assert result is True


# ===========================================================================
# WorkflowService.execute_workflow tests
# ===========================================================================


class TestExecuteWorkflow:
    """Tests for WorkflowService.execute_workflow."""

    @patch(
        "app.services.workflow.service.WorkflowQueueService.queue_workflow_execution",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.touch", new_callable=AsyncMock)
    async def test_execute_success(self, mock_touch, mock_get, mock_queue):
        wf = _make_workflow(activated=True)
        mock_get.return_value = wf
        mock_touch.return_value = _make_workflow_doc(wf)

        request = WorkflowExecutionRequest(context={"key": "value"})
        result = await WorkflowService.execute_workflow(WORKFLOW_ID, request, USER_ID)

        assert isinstance(result, WorkflowExecutionResponse)
        assert result.execution_id.startswith("exec_")
        assert result.message == "Workflow execution started"
        context = last_await(mock_queue).args[2]
        assert context["key"] == "value"

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    async def test_execute_workflow_not_found(self, mock_get):
        mock_get.return_value = None

        request = WorkflowExecutionRequest()
        with pytest.raises(ValueError, match="not found"):
            await WorkflowService.execute_workflow("nonexistent", request, USER_ID)

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    async def test_execute_deactivated_workflow(self, mock_get):
        wf = _make_workflow(activated=False)
        mock_get.return_value = wf

        request = WorkflowExecutionRequest()
        with pytest.raises(ValueError, match="deactivated"):
            await WorkflowService.execute_workflow(WORKFLOW_ID, request, USER_ID)

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    async def test_execute_no_steps_workflow(self, mock_get):
        wf = _make_workflow(steps=[])
        mock_get.return_value = wf

        request = WorkflowExecutionRequest()
        with pytest.raises(ValueError, match="no steps"):
            await WorkflowService.execute_workflow(WORKFLOW_ID, request, USER_ID)

    @patch(
        "app.services.workflow.service.WorkflowQueueService.queue_workflow_execution",
        new_callable=AsyncMock,
        return_value=False,
    )
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.touch", new_callable=AsyncMock)
    async def test_execute_queue_failure(self, mock_touch, mock_get, mock_queue):
        wf = _make_workflow(activated=True)
        mock_get.return_value = wf
        mock_touch.return_value = _make_workflow_doc(wf)

        request = WorkflowExecutionRequest()
        with pytest.raises(ValueError, match="Failed to queue"):
            await WorkflowService.execute_workflow(WORKFLOW_ID, request, USER_ID)

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.touch", new_callable=AsyncMock, return_value=None)
    async def test_execute_update_timestamp_failure(self, _mock_touch, mock_get):
        wf = _make_workflow(activated=True)
        mock_get.return_value = wf

        request = WorkflowExecutionRequest()
        with pytest.raises(ValueError, match="Failed to update"):
            await WorkflowService.execute_workflow(WORKFLOW_ID, request, USER_ID)


@pytest.mark.usefixtures("fake_redis")
class TestExecuteWorkflowCounting:
    @pytest.fixture
    def queue(self) -> Iterator[AsyncMock]:
        wf = _make_workflow(activated=True)
        with (
            patch(
                "app.services.workflow.service.WorkflowService.get_workflow",
                new=AsyncMock(return_value=wf),
            ),
            patch(f"{_REPO}.touch", new=AsyncMock(return_value=_make_workflow_doc(wf))),
            patch(
                "app.services.workflow.service.WorkflowQueueService.queue_workflow_execution",
                new=AsyncMock(return_value=True),
            ) as queue,
        ):
            yield queue

    @staticmethod
    def _by(actor: Actor) -> AnalyticsContext:
        return AnalyticsContext(
            attribution=Attribution(
                actor=actor, trigger=Trigger.INTERACTIVE, surface=EntrySurface.WEB
            )
        )

    @staticmethod
    def _named(events: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
        return [e for e in events if e["event"] == name]

    async def test_a_run_the_user_starts_is_counted_and_marks_them_active(
        self, queue, posthog_events
    ):
        with analytics_context(self._by(Actor.USER)):
            await WorkflowService.execute_workflow(WORKFLOW_ID, WorkflowExecutionRequest(), USER_ID)
        await drain_at_most_once_sends()

        [counted] = self._named(posthog_events, "workflow:executed")
        assert (counted["distinct_id"], counted["properties"]["actor"]) == (USER_ID, "user")
        assert len(self._named(posthog_events, "user:active")) == 1

    async def test_a_run_the_agent_starts_is_counted_without_marking_the_user_active(
        self, queue, posthog_events
    ):
        with analytics_context(self._by(Actor.AGENT)):
            await WorkflowService.execute_workflow(WORKFLOW_ID, WorkflowExecutionRequest(), USER_ID)
        await drain_at_most_once_sends()

        [counted] = self._named(posthog_events, "workflow:executed")
        assert counted["properties"]["actor"] == "agent"
        assert self._named(posthog_events, "user:active") == []

    async def test_a_run_now_is_queued_as_manual_whatever_trigger_type_the_client_sends(
        self, queue
    ):
        request = WorkflowExecutionRequest(
            context={"trigger_type": TriggerType.INTEGRATION.value, "key": "value"}
        )

        await WorkflowService.execute_workflow(WORKFLOW_ID, request, USER_ID)

        queued_context = queue.await_args.args[2]
        assert queued_context["trigger_type"] == TriggerType.MANUAL.value
        assert queued_context["key"] == "value"

    async def test_a_run_that_could_not_be_queued_is_not_counted(self, queue, posthog_events):
        queue.return_value = False

        with pytest.raises(ValueError, match="Failed to queue"):
            await WorkflowService.execute_workflow(WORKFLOW_ID, WorkflowExecutionRequest(), USER_ID)

        assert self._named(posthog_events, "workflow:executed") == []


# ===========================================================================
# WorkflowService.get_workflow_status tests
# ===========================================================================


class TestGetWorkflowStatus:
    """Tests for WorkflowService.get_workflow_status."""

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    async def test_status_success(self, mock_get):
        wf = _make_workflow(activated=True)
        mock_get.return_value = wf

        result = await WorkflowService.get_workflow_status(WORKFLOW_ID, USER_ID)
        assert isinstance(result, WorkflowStatusResponse)
        assert result.workflow_id == WORKFLOW_ID
        assert result.activated is True
        assert result.total_steps == 1

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    async def test_status_not_found(self, mock_get):
        mock_get.return_value = None

        with pytest.raises(ValueError, match="not found"):
            await WorkflowService.get_workflow_status("nonexistent", USER_ID)

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    async def test_status_with_error_message(self, mock_get):
        wf = _make_workflow(error_message="Generation failed")
        mock_get.return_value = wf

        result = await WorkflowService.get_workflow_status(WORKFLOW_ID, USER_ID)
        assert result.error_message == "Generation failed"


# ===========================================================================
# WorkflowService.activate_workflow tests
# ===========================================================================


class TestActivateWorkflow:
    """Tests for WorkflowService.activate_workflow."""

    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.activate", new_callable=AsyncMock)
    async def test_activate_manual_workflow(self, mock_activate, mock_get, mock_scheduler):
        wf = _make_workflow(activated=False)
        activated_wf = _make_workflow(activated=True)
        mock_get.side_effect = [wf, activated_wf]
        mock_activate.return_value = _make_workflow_doc(activated_wf)

        result = await WorkflowService.activate_workflow(WORKFLOW_ID, USER_ID)
        assert result is not None
        assert result.activated is True

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    async def test_activate_not_found(self, mock_get):
        mock_get.return_value = None

        result = await WorkflowService.activate_workflow("nonexistent", USER_ID)
        assert result is None

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.activate", new_callable=AsyncMock, return_value=None)
    async def test_activate_db_update_no_match_returns_none(self, _mock_activate, mock_get):
        wf = _make_workflow(activated=False)
        mock_get.return_value = wf

        result = await WorkflowService.activate_workflow(WORKFLOW_ID, USER_ID)
        assert result is None

    @patch(
        "app.services.oauth.oauth_service.check_integration_status",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch(
        "app.services.workflow.integration_requirements.get_all_integrations_status",
        new_callable=AsyncMock,
        return_value={"gmail": True},
    )
    @patch(
        "app.services.workflow.service.TriggerService.register_triggers",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    async def test_activate_trigger_registration_failure_raises(
        self, mock_get, mock_register, _mock_status, _mock_check_status
    ):
        trigger = _make_trigger_config(
            trigger_type=TriggerType.INTEGRATION,
            trigger_name="gmail_new_message",
        )
        wf = _make_workflow(activated=False, trigger_config=trigger)
        mock_get.return_value = wf
        mock_register.side_effect = TriggerRegistrationError(
            "Failed", trigger_name="gmail_new_message"
        )

        with pytest.raises(TriggerRegistrationError):
            await WorkflowService.activate_workflow(WORKFLOW_ID, USER_ID)

    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.activate", new_callable=AsyncMock)
    async def test_activate_schedule_workflow_schedules_execution(
        self, mock_activate, mock_get, mock_scheduler
    ):
        next_run = datetime.now(UTC) + timedelta(hours=1)
        trigger = _make_trigger_config(
            trigger_type=TriggerType.SCHEDULE,
            cron_expression="0 9 * * *",
            next_run=next_run,
        )
        wf = _make_workflow(activated=False, trigger_config=trigger)
        activated_wf = _make_workflow(activated=True, trigger_config=trigger)
        mock_get.side_effect = [wf, activated_wf]
        mock_activate.return_value = _make_workflow_doc(activated_wf)
        mock_scheduler.schedule_workflow_execution = AsyncMock(return_value=True)

        result = await WorkflowService.activate_workflow(WORKFLOW_ID, USER_ID)
        assert result is not None
        mock_scheduler.schedule_workflow_execution.assert_awaited_once()


# ===========================================================================
# WorkflowService.deactivate_workflow tests
# ===========================================================================


class TestDeactivateWorkflow:
    """Tests for WorkflowService.deactivate_workflow."""

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.deactivate", new_callable=AsyncMock)
    async def test_deactivate_success(self, mock_deactivate, mock_get):
        wf = _make_workflow(activated=True)
        deactivated_wf = _make_workflow(activated=False)
        mock_get.side_effect = [wf, deactivated_wf]
        mock_deactivate.return_value = _make_workflow_doc(deactivated_wf)

        result = await WorkflowService.deactivate_workflow(WORKFLOW_ID, USER_ID)
        assert result is not None
        mock_deactivate.assert_awaited_once_with(
            WORKFLOW_ID, USER_ID, reason=None, blocked_on_integrations=None
        )

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.deactivate", new_callable=AsyncMock)
    async def test_a_system_pause_hands_its_reason_and_blockers_to_the_one_write(
        self, mock_deactivate, mock_get
    ):
        wf = _make_workflow(activated=True)
        mock_get.side_effect = [wf, _make_workflow(activated=False)]
        mock_deactivate.return_value = _make_workflow_doc(_make_workflow(activated=False))

        await WorkflowService.deactivate_workflow(
            WORKFLOW_ID,
            USER_ID,
            reason=DeactivationReason.INTEGRATION_NEVER_CONNECTED,
            blocked_on_integrations=["github"],
        )

        mock_deactivate.assert_awaited_once_with(
            WORKFLOW_ID,
            USER_ID,
            reason=DeactivationReason.INTEGRATION_NEVER_CONNECTED,
            blocked_on_integrations=["github"],
        )

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    async def test_deactivate_not_found(self, mock_get):
        mock_get.return_value = None

        result = await WorkflowService.deactivate_workflow("nonexistent", USER_ID)
        assert result is None

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.deactivate", new_callable=AsyncMock, return_value=None)
    async def test_deactivate_db_update_no_match(self, _mock_deactivate, mock_get):
        wf = _make_workflow(activated=True)
        mock_get.side_effect = [wf]

        result = await WorkflowService.deactivate_workflow(WORKFLOW_ID, USER_ID)
        assert result is None

    @patch(
        "app.services.workflow.service.TriggerService.unregister_triggers",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.deactivate", new_callable=AsyncMock)
    async def test_deactivate_with_integration_triggers_unregisters(
        self, mock_deactivate, mock_get, mock_unregister
    ):
        trigger = _make_trigger_config(
            trigger_type=TriggerType.INTEGRATION,
            trigger_name="calendar_event_created",
            composio_trigger_ids=["tid_1"],
        )
        wf = _make_workflow(activated=True, trigger_config=trigger)
        deactivated_wf = _make_workflow(activated=False, trigger_config=trigger)
        mock_get.side_effect = [wf, deactivated_wf]
        mock_deactivate.return_value = _make_workflow_doc(deactivated_wf)

        result = await WorkflowService.deactivate_workflow(WORKFLOW_ID, USER_ID)
        assert result is not None
        mock_unregister.assert_awaited_once()


# ===========================================================================
# WorkflowService.regenerate_workflow_steps tests
# ===========================================================================


class TestRegenerateWorkflowSteps:
    """Tests for WorkflowService.regenerate_workflow_steps."""

    @patch(
        "app.services.workflow.service.WorkflowGenerationService.generate_steps_with_llm",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.set_steps", new_callable=AsyncMock)
    async def test_regenerate_success(self, mock_set_steps, mock_get, mock_gen):
        wf = _make_workflow()
        mock_get.return_value = wf
        new_steps = [
            WorkflowStep(id="step_0", title="New Step", category="gaia", description="New")
        ]
        mock_gen.return_value = new_steps
        mock_set_steps.return_value = _make_workflow_doc(wf, steps=new_steps)

        result = await WorkflowService.regenerate_workflow_steps(WORKFLOW_ID, USER_ID)
        assert result is not None
        mock_gen.assert_awaited_once()

    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    async def test_regenerate_not_found(self, mock_get):
        mock_get.return_value = None

        result = await WorkflowService.regenerate_workflow_steps("nonexistent", USER_ID)
        assert result is None

    @patch(
        "app.services.workflow.service.WorkflowGenerationService.generate_steps_with_llm",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    async def test_regenerate_llm_failure_raises(self, mock_get, mock_gen):
        wf = _make_workflow()
        mock_get.return_value = wf
        mock_gen.side_effect = RuntimeError("LLM failed")

        with pytest.raises(RuntimeError, match="LLM failed"):
            await WorkflowService.regenerate_workflow_steps(WORKFLOW_ID, USER_ID)

    @patch(
        "app.services.workflow.service.WorkflowGenerationService.generate_steps_with_llm",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.set_steps", new_callable=AsyncMock, return_value=None)
    async def test_regenerate_db_returns_none(self, _mock_set_steps, mock_get, mock_gen):
        wf = _make_workflow()
        mock_get.return_value = wf
        mock_gen.return_value = [
            WorkflowStep(id="step_0", title="T", category="c", description="d")
        ]

        result = await WorkflowService.regenerate_workflow_steps(WORKFLOW_ID, USER_ID)
        assert result is None


# ===========================================================================
# WorkflowService._generate_workflow_steps tests
# ===========================================================================


class TestGenerateWorkflowSteps:
    """Tests for WorkflowService._generate_workflow_steps (internal)."""

    @patch("app.services.workflow.service.handle_workflow_error", new_callable=AsyncMock)
    @patch(
        "app.services.workflow.service.WorkflowGenerationService.generate_steps_with_llm",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.set_steps", new_callable=AsyncMock)
    @patch(f"{_REPO}.touch", new_callable=AsyncMock)
    async def test_generate_steps_success(
        self, mock_touch, mock_set_steps, mock_get, mock_gen, mock_error_handler
    ):
        wf = _make_workflow()
        mock_get.return_value = wf
        steps_data = [WorkflowStep(id="step_0", title="S", category="gaia", description="D")]
        mock_gen.return_value = steps_data
        mock_touch.return_value = _make_workflow_doc(wf)

        await WorkflowService._generate_workflow_steps(WORKFLOW_ID, USER_ID)

        mock_gen.assert_awaited_once()
        # Heartbeat at start, then persist the generated steps.
        mock_touch.assert_awaited_once()
        mock_set_steps.assert_awaited_once()

    @patch("app.services.workflow.service.handle_workflow_error", new_callable=AsyncMock)
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.touch", new_callable=AsyncMock, return_value=None)
    async def test_generate_steps_workflow_not_found_returns_early(
        self, _mock_touch, mock_get, mock_error_handler
    ):
        mock_get.return_value = None

        # Should not raise, just return
        await WorkflowService._generate_workflow_steps(WORKFLOW_ID, USER_ID)
        mock_error_handler.assert_not_awaited()

    @patch("app.services.workflow.service.handle_workflow_error", new_callable=AsyncMock)
    @patch(
        "app.services.workflow.service.WorkflowGenerationService.generate_steps_with_llm",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
    )
    @patch(f"{_REPO}.set_error_message", new_callable=AsyncMock)
    @patch(f"{_REPO}.touch", new_callable=AsyncMock)
    async def test_generate_steps_llm_failure_persists_error(
        self, mock_touch, mock_set_error, mock_get, mock_gen, mock_error_handler
    ):
        wf = _make_workflow()
        mock_get.return_value = wf
        mock_gen.side_effect = RuntimeError("LLM quota exceeded")
        mock_touch.return_value = _make_workflow_doc(wf)

        await WorkflowService._generate_workflow_steps(WORKFLOW_ID, USER_ID)

        # The failure message is persisted via the repository, then the shared
        # error handler runs.
        mock_set_error.assert_awaited_once()
        assert mock_set_error.await_args.args[2] == "LLM quota exceeded"
        mock_error_handler.assert_awaited_once()


# ===========================================================================
# WorkflowService._register_integration_triggers tests
# ===========================================================================


class TestRegisterIntegrationTriggers:
    """Tests for WorkflowService._register_integration_triggers."""

    async def test_non_integration_trigger_returns_empty(self):
        trigger = _make_trigger_config(trigger_type=TriggerType.MANUAL)
        result = await WorkflowService._register_integration_triggers(WORKFLOW_ID, USER_ID, trigger)
        assert result == []

    async def test_integration_trigger_without_name_raises(self):
        trigger = _make_trigger_config(trigger_type=TriggerType.INTEGRATION, trigger_name=None)
        with pytest.raises(TriggerRegistrationError, match="trigger_name"):
            await WorkflowService._register_integration_triggers(WORKFLOW_ID, USER_ID, trigger)

    @patch(
        "app.services.oauth.oauth_service.check_integration_status",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch(
        "app.services.workflow.service.TriggerService.register_triggers",
        new_callable=AsyncMock,
        return_value=["tid_1"],
    )
    async def test_integration_trigger_success(self, mock_register, _mock_check_status):
        trigger = _make_trigger_config(
            trigger_type=TriggerType.INTEGRATION, trigger_name="calendar_event_created"
        )
        result = await WorkflowService._register_integration_triggers(WORKFLOW_ID, USER_ID, trigger)
        assert result == ["tid_1"]
        mock_register.assert_awaited_once()


# ===========================================================================
# generation_service helper tests
# ===========================================================================


class TestEnrichSteps:
    """Tests for enrich_steps."""

    def test_enrich_gives_each_step_its_own_id(self):
        steps = [
            GeneratedStep(title="Step A", category="gmail", description="Send email"),
            GeneratedStep(title="Step B", category="gaia", description="Summarize"),
        ]
        result = enrich_steps(steps)
        assert len(result) == 2
        assert result[0].id and result[1].id and result[0].id != result[1].id
        assert result[0].title == "Step A"
        assert result[0].category == "gmail"

    def test_enrich_empty_list(self):
        result = enrich_steps([])
        assert result == []


class TestBuildTriggerHint:
    """Tests for _build_trigger_hint."""

    def test_no_config_returns_default(self):
        result = _build_trigger_hint(None)
        assert "No trigger selected" in result

    def test_schedule_with_cron(self):
        config = PromptTriggerHint(type="schedule", cron_expression="0 9 * * *")
        result = _build_trigger_hint(config)
        assert "scheduled trigger" in result
        assert "0 9 * * *" in result

    def test_schedule_without_cron(self):
        config = PromptTriggerHint(type="schedule")
        result = _build_trigger_hint(config)
        assert "scheduled trigger" in result

    def test_manual(self):
        result = _build_trigger_hint(PromptTriggerHint(type="manual"))
        assert "manual trigger" in result

    def test_integration_with_name(self):
        config = PromptTriggerHint(type="integration", trigger_name="gmail_new_message")
        result = _build_trigger_hint(config)
        assert "gmail_new_message" in result

    def test_unknown_type(self):
        result = _build_trigger_hint(PromptTriggerHint(type="webhook"))
        assert "webhook" in result


class TestBuildAvailableTriggers:
    """Tests for _build_available_triggers."""

    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    def test_empty_integrations(self):
        result = _build_available_triggers()
        assert result == ""


# ===========================================================================
# WorkflowGenerationService.generate_steps_with_llm tests
# ===========================================================================


class TestGenerateStepsWithLLM:
    """Tests for WorkflowGenerationService.generate_steps_with_llm."""

    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    @patch(
        "app.services.workflow.generation_service.ainvoke_structured",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.workflow.generation_service.get_tool_registry",
        new_callable=AsyncMock,
    )
    async def test_generate_success(
        self, mock_registry_fn: AsyncMock, mock_structured: AsyncMock
    ) -> None:
        # Setup tool registry mock
        mock_registry = MagicMock()
        mock_category = MagicMock()
        mock_tool = MagicMock()
        mock_tool.name = "test_tool"
        mock_category.get_tool_objects.return_value = [mock_tool]
        mock_registry.get_all_category_objects.return_value = {"test_cat": mock_category}
        mock_registry.get_core_tools.return_value = []
        mock_registry_fn.return_value = mock_registry

        mock_structured.return_value = GeneratedWorkflow(
            steps=[GeneratedStep(title="Step 1", category="gaia", description="Do something")]
        )

        result = await WorkflowGenerationService.generate_steps_with_llm(
            "Test prompt", "Test Title", user_id="test-user"
        )

        assert len(result) == 1
        assert result[0].id
        assert result[0].title == "Step 1"
        assert last_await(mock_structured)[0][0] is GeneratedWorkflow

    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    @patch(
        "app.services.workflow.generation_service.ainvoke_structured",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.workflow.generation_service.get_tool_registry",
        new_callable=AsyncMock,
    )
    async def test_generate_llm_error_propagates(
        self, mock_registry_fn: AsyncMock, mock_structured: AsyncMock
    ) -> None:
        """Provider errors surface as WorkflowStepGenerationError; retry lives in ainvoke_llm, not the service."""
        mock_registry = MagicMock()
        mock_registry.get_all_category_objects.return_value = {}
        mock_registry.get_core_tools.return_value = []
        mock_registry_fn.return_value = mock_registry

        mock_structured.side_effect = RuntimeError("provider down")

        with pytest.raises(WorkflowStepGenerationError) as excinfo:
            await WorkflowGenerationService.generate_steps_with_llm(
                "Test prompt", "Test Title", user_id="test-user"
            )

        # The reason names the underlying failure so the modal can show it.
        assert excinfo.value.reason == "RuntimeError: provider down"
        assert isinstance(excinfo.value.__cause__, RuntimeError)
        # Called exactly once — re-asking lives in ainvoke_llm.
        assert mock_structured.await_count == 1

    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    @patch(
        "app.services.workflow.generation_service.ainvoke_structured",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.workflow.generation_service.get_tool_registry",
        new_callable=AsyncMock,
    )
    async def test_generate_with_description(
        self, mock_registry_fn: AsyncMock, mock_structured: AsyncMock
    ) -> None:
        """Description should be appended to the prompt context."""
        mock_registry = MagicMock()
        mock_registry.get_all_category_objects.return_value = {}
        mock_registry.get_core_tools.return_value = []
        mock_registry_fn.return_value = mock_registry

        mock_structured.return_value = GeneratedWorkflow(
            steps=[GeneratedStep(title="S1", category="gaia", description="D")]
        )

        await WorkflowGenerationService.generate_steps_with_llm(
            "Prompt text", "Title", description="Short description", user_id="test-user"
        )

        # Verify description was included in the formatted prompt
        formatted_prompt = last_await(mock_structured)[0][1]
        assert "Short description" in formatted_prompt


class TestGenerateWorkflowPrompt:
    """Tests for WorkflowGenerationService.generate_workflow_prompt."""

    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    @patch(
        "app.services.workflow.generation_service.ainvoke_structured",
        new_callable=AsyncMock,
    )
    async def test_generate_prompt_success(self, mock_structured: AsyncMock) -> None:
        mock_structured.return_value = GeneratedPromptOutput(
            instructions="Step-by-step instructions here",
            trigger_type="schedule",
            cron_expression="0 9 * * 1-5",
        )

        result = await WorkflowGenerationService.generate_workflow_prompt(
            WorkflowPromptRequest(title="Morning Briefing", description="Daily summary"),
            user_id="test-user",
        )

        assert result["prompt"] == "Step-by-step instructions here"
        assert result["suggested_trigger"] is not None
        assert result["suggested_trigger"].type == "schedule"
        assert result["suggested_trigger"].cron_expression == "0 9 * * 1-5"

    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    @patch(
        "app.services.workflow.generation_service.ainvoke_structured",
        new_callable=AsyncMock,
    )
    async def test_generate_prompt_manual_suggested_trigger(
        self, mock_structured: AsyncMock
    ) -> None:
        mock_structured.return_value = GeneratedPromptOutput(
            instructions="Manual instructions",
            trigger_type="manual",
        )

        result = await WorkflowGenerationService.generate_workflow_prompt(
            WorkflowPromptRequest(title="Task"), user_id="test-user"
        )

        assert result["prompt"] == "Manual instructions"
        assert result["suggested_trigger"] is not None
        assert result["suggested_trigger"].type == "manual"

    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    @patch(
        "app.services.workflow.generation_service.ainvoke_structured",
        new_callable=AsyncMock,
    )
    async def test_generate_prompt_invalid_trigger_type_no_suggestion(
        self, mock_structured: AsyncMock
    ) -> None:
        mock_structured.return_value = GeneratedPromptOutput(
            instructions="Instructions",
            trigger_type="webhook",  # Not in the valid set
        )

        result = await WorkflowGenerationService.generate_workflow_prompt(
            WorkflowPromptRequest(title="Task"), user_id="test-user"
        )

        assert result["prompt"] == "Instructions"
        assert result["suggested_trigger"] is None

    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    @patch(
        "app.services.workflow.generation_service.ainvoke_structured",
        new_callable=AsyncMock,
    )
    async def test_generate_prompt_parse_failure_propagates(
        self, mock_structured: AsyncMock
    ) -> None:
        """OutputParserException from ainvoke_structured propagates — no fallback."""
        mock_structured.side_effect = OutputParserException("LLM unavailable")

        with pytest.raises(OutputParserException, match="LLM unavailable"):
            await WorkflowGenerationService.generate_workflow_prompt(
                WorkflowPromptRequest(title="Test"), user_id="test-user"
            )


# ===========================================================================
# WorkflowScheduler tests
# ===========================================================================


class TestWorkflowScheduler:
    """Tests for WorkflowScheduler."""

    def test_get_job_name(self):
        scheduler = WorkflowScheduler()
        assert scheduler.get_job_name() == "execute_workflow_by_id"

    # get_task / update_task_status now delegate to workflow_repository —
    # shape/codec is the repository's contract (tests/contracts). Here we verify
    # delegation, the owner-scoped vs global get, and the fail-loud-swallow contract.
    @patch("app.services.workflow.scheduler.workflow_repository")
    async def test_get_task_found_uses_global_get(self, mock_repo):
        mock_repo.get = AsyncMock(return_value=_make_workflow())
        mock_repo.get_for_user = AsyncMock()

        result = await WorkflowScheduler().get_task(WORKFLOW_ID)

        assert isinstance(result, Workflow)
        mock_repo.get.assert_awaited_once_with(WORKFLOW_ID)
        mock_repo.get_for_user.assert_not_awaited()

    @patch("app.services.workflow.scheduler.workflow_repository")
    async def test_get_task_not_found(self, mock_repo):
        mock_repo.get = AsyncMock(return_value=None)

        result = await WorkflowScheduler().get_task("nonexistent")
        assert result is None

    @patch("app.services.workflow.scheduler.workflow_repository")
    async def test_get_task_with_user_id_uses_owner_scoped_get(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(return_value=_make_workflow())

        await WorkflowScheduler().get_task(WORKFLOW_ID, user_id=USER_ID)

        mock_repo.get_for_user.assert_awaited_once_with(WORKFLOW_ID, USER_ID)

    @patch("app.services.workflow.scheduler.workflow_repository")
    async def test_get_task_db_error_returns_none(self, mock_repo):
        mock_repo.get = AsyncMock(side_effect=Exception("DB error"))

        result = await WorkflowScheduler().get_task(WORKFLOW_ID)
        assert result is None

    @patch("app.services.workflow.scheduler.workflow_repository")
    async def test_update_task_status_success(self, mock_repo):
        mock_repo.set_status = AsyncMock(return_value=True)

        result = await WorkflowScheduler().update_task_status(
            WORKFLOW_ID, ScheduledTaskStatus.EXECUTING
        )
        assert result is True

    @patch("app.services.workflow.scheduler.workflow_repository")
    async def test_update_task_status_not_found(self, mock_repo):
        mock_repo.set_status = AsyncMock(return_value=False)

        result = await WorkflowScheduler().update_task_status(
            "nonexistent", ScheduledTaskStatus.EXECUTING
        )
        assert result is False

    @patch("app.services.workflow.scheduler.workflow_repository")
    async def test_update_task_status_with_user_id(self, mock_repo):
        mock_repo.set_status = AsyncMock(return_value=True)

        await WorkflowScheduler().update_task_status(
            WORKFLOW_ID, ScheduledTaskStatus.SCHEDULED, user_id=USER_ID
        )

        assert mock_repo.set_status.call_args.kwargs["user_id"] == USER_ID

    @patch("app.services.workflow.scheduler.workflow_repository")
    async def test_update_task_status_db_error_returns_false(self, mock_repo):
        mock_repo.set_status = AsyncMock(side_effect=Exception("DB error"))

        result = await WorkflowScheduler().update_task_status(
            WORKFLOW_ID, ScheduledTaskStatus.EXECUTING
        )
        assert result is False

    @patch("app.services.workflow.scheduler.workflow_repository")
    async def test_update_task_status_omits_absent_rearm_fields_with_unset(self, mock_repo):
        mock_repo.set_status = AsyncMock(return_value=True)

        await WorkflowScheduler().update_task_status(WORKFLOW_ID, ScheduledTaskStatus.EXECUTING)

        rearm = mock_repo.set_status.call_args.kwargs["rearm"]
        # scheduled_at defaults to the UNSET sentinel (leave untouched),
        # NOT None — None is a meaningful clear used by the reap path.
        assert rearm.scheduled_at is UNSET
        assert rearm.occurrence_count is None

    @patch("app.services.workflow.scheduler.workflow_repository")
    async def test_find_stale_executing_materializes_and_passes_cutoff(self, mock_repo):
        stale = _make_workflow()
        # A lazy iterator, not a list: proves the method materializes the
        # repository's result with list(...) rather than returning it raw.
        mock_repo.find_stale_executing = AsyncMock(return_value=iter([stale]))
        cutoff = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)

        result = await WorkflowScheduler().find_stale_executing(cutoff)

        assert result == [stale]
        mock_repo.find_stale_executing.assert_awaited_once_with(cutoff)

    async def test_schedule_workflow_execution_success(self):
        scheduler = WorkflowScheduler()
        scheduler.schedule_task = AsyncMock(return_value=True)

        scheduled_at = datetime.now(UTC) + timedelta(hours=1)
        result = await scheduler.schedule_workflow_execution(
            WORKFLOW_ID, scheduled_at, repeat="0 9 * * *"
        )
        assert result is True
        scheduler.schedule_task.assert_awaited_once()

    async def test_schedule_workflow_execution_failure(self):
        scheduler = WorkflowScheduler()
        scheduler.schedule_task = AsyncMock(return_value=False)

        scheduled_at = datetime.now(UTC) + timedelta(hours=1)
        result = await scheduler.schedule_workflow_execution(WORKFLOW_ID, scheduled_at)
        assert result is False

    async def test_schedule_workflow_execution_exception_returns_false(self):
        scheduler = WorkflowScheduler()
        scheduler.schedule_task = AsyncMock(side_effect=Exception("Redis down"))

        scheduled_at = datetime.now(UTC) + timedelta(hours=1)
        result = await scheduler.schedule_workflow_execution(WORKFLOW_ID, scheduled_at)
        assert result is False

    async def test_reschedule_workflow_success(self):
        scheduler = WorkflowScheduler()
        scheduler.update_task_status = AsyncMock(return_value=True)
        scheduler.reschedule_task = AsyncMock(return_value=True)

        new_time = datetime.now(UTC) + timedelta(hours=2)
        result = await scheduler.reschedule_workflow(WORKFLOW_ID, new_time)
        assert result is True
        scheduler.update_task_status.assert_awaited_once_with(
            WORKFLOW_ID,
            ScheduledTaskStatus.SCHEDULED,
            TaskRearm(scheduled_at=new_time),
        )

    async def test_reschedule_workflow_db_failure(self):
        scheduler = WorkflowScheduler()
        scheduler.update_task_status = AsyncMock(return_value=False)

        new_time = datetime.now(UTC) + timedelta(hours=2)
        result = await scheduler.reschedule_workflow(WORKFLOW_ID, new_time)
        assert result is False

    async def test_reschedule_workflow_arq_failure(self):
        scheduler = WorkflowScheduler()
        scheduler.update_task_status = AsyncMock(return_value=True)
        scheduler.reschedule_task = AsyncMock(return_value=False)

        new_time = datetime.now(UTC) + timedelta(hours=2)
        result = await scheduler.reschedule_workflow(WORKFLOW_ID, new_time)
        assert result is False

    async def test_reschedule_workflow_exception_returns_false(self):
        scheduler = WorkflowScheduler()
        scheduler.update_task_status = AsyncMock(side_effect=Exception("Error"))

        new_time = datetime.now(UTC) + timedelta(hours=2)
        result = await scheduler.reschedule_workflow(WORKFLOW_ID, new_time)
        assert result is False

    # The recurring-due scan now lives on workflow_repository.find_pending_before, contract-tested against
    # real Postgres in tests/contracts/test_workflows_repository.py; verify the scheduler delegates the scan time.
    @patch("app.services.workflow.scheduler.workflow_repository.find_pending_before")
    async def test_get_pending_task_returns_workflows(self, mock_find_pending):
        mock_find_pending.return_value = [_make_workflow()]

        now = datetime.now(UTC)
        result = await WorkflowScheduler().get_pending_task(now)
        assert len(result) == 1
        mock_find_pending.assert_awaited_once_with(now)

    @patch("app.services.workflow.scheduler.workflow_repository.find_pending_before")
    async def test_get_pending_task_empty(self, mock_find_pending):
        mock_find_pending.return_value = []

        result = await WorkflowScheduler().get_pending_task(datetime.now(UTC))
        assert result == []

    @patch("app.services.workflow.scheduler.workflow_repository.find_pending_before")
    async def test_get_pending_task_propagates_db_error(self, mock_find_pending):
        # Fail-loud: the repository no longer swallows a scan failure into an empty
        # list (the old _query_pending_tasks did). A DB error propagates.
        mock_find_pending.side_effect = Exception("DB error")

        with pytest.raises(Exception, match="DB error"):
            await WorkflowScheduler().get_pending_task(datetime.now(UTC))

    async def test_execute_task_with_workflow(self):
        """execute_task with a valid Workflow should attempt execution."""
        scheduler = WorkflowScheduler()
        wf = _make_workflow()

        with patch(
            "app.workers.tasks.execute_workflow_as_chat", new_callable=AsyncMock
        ) as mock_exec:
            mock_exec.return_value = ["message1"]

            result = await scheduler.execute_task(wf)
            assert result.success is True

    async def test_execute_task_with_non_workflow_fails(self):
        """execute_task with a non-Workflow object should fail."""
        scheduler = WorkflowScheduler()
        fake_task = MagicMock()
        fake_task.id = "task_123"

        result = await scheduler.execute_task(fake_task)
        assert result.success is False


# ===========================================================================
# WorkflowQueueService tests
# ===========================================================================


class TestWorkflowQueueService:
    """Tests for WorkflowQueueService."""

    @pytest.fixture(autouse=True)
    def _route_enqueue_through_pool(self, route_enqueue_via_pool):
        """Route the wide-event enqueue wrapper through pool.enqueue_job so the tests' pool mocks stay authoritative."""
        return

    @patch("app.services.workflow.queue_service.RedisPoolManager")
    async def test_queue_generation_success(self, mock_redis):
        mock_pool = AsyncMock()
        mock_job = MagicMock()
        mock_job.job_id = "job_123"
        mock_pool.enqueue_job = AsyncMock(return_value=mock_job)
        mock_redis.get_pool = AsyncMock(return_value=mock_pool)

        result = await WorkflowQueueService.queue_workflow_generation(WORKFLOW_ID, USER_ID)
        assert result is True
        mock_pool.enqueue_job.assert_awaited_once_with(
            "generate_workflow_steps", WORKFLOW_ID, USER_ID
        )

    @patch("app.services.workflow.queue_service.RedisPoolManager")
    async def test_queue_generation_no_job(self, mock_redis):
        mock_pool = AsyncMock()
        mock_pool.enqueue_job = AsyncMock(return_value=None)
        mock_redis.get_pool = AsyncMock(return_value=mock_pool)

        result = await WorkflowQueueService.queue_workflow_generation(WORKFLOW_ID, USER_ID)
        assert result is False

    @patch("app.services.workflow.queue_service.RedisPoolManager")
    async def test_queue_generation_exception(self, mock_redis):
        mock_redis.get_pool = AsyncMock(side_effect=Exception("Redis down"))

        result = await WorkflowQueueService.queue_workflow_generation(WORKFLOW_ID, USER_ID)
        assert result is False

    @patch("app.services.workflow.queue_service.RedisPoolManager")
    async def test_queue_execution_success(self, mock_redis):
        import hashlib
        import json

        mock_pool = AsyncMock()
        mock_job = MagicMock()
        mock_job.job_id = "job_456"
        mock_pool.enqueue_job = AsyncMock(return_value=mock_job)
        mock_redis.get_pool = AsyncMock(return_value=mock_pool)

        result = await WorkflowQueueService.queue_workflow_execution(
            WORKFLOW_ID, USER_ID, context={"key": "val"}
        )
        assert result is True
        dedup_payload = json.dumps(
            {"workflow_id": WORKFLOW_ID, "user_id": USER_ID, "context": {"key": "val"}},
            sort_keys=True,
            default=str,
        )
        expected_job_id = (
            "execute_workflow_by_id:" + hashlib.sha256(dedup_payload.encode()).hexdigest()[:32]
        )
        mock_pool.enqueue_job.assert_awaited_once_with(
            "execute_workflow_by_id",
            WORKFLOW_ID,
            {"key": "val"},
            _job_id=expected_job_id,
            _defer_until=None,
        )

    @patch("app.services.workflow.queue_service.RedisPoolManager")
    async def test_queue_execution_no_context(self, mock_redis):
        import hashlib
        import json

        mock_pool = AsyncMock()
        mock_job = MagicMock()
        mock_job.job_id = "job_789"
        mock_pool.enqueue_job = AsyncMock(return_value=mock_job)
        mock_redis.get_pool = AsyncMock(return_value=mock_pool)

        result = await WorkflowQueueService.queue_workflow_execution(WORKFLOW_ID, USER_ID)
        assert result is True
        dedup_payload = json.dumps(
            {"workflow_id": WORKFLOW_ID, "user_id": USER_ID, "context": {}},
            sort_keys=True,
            default=str,
        )
        expected_job_id = (
            "execute_workflow_by_id:" + hashlib.sha256(dedup_payload.encode()).hexdigest()[:32]
        )
        # context defaults to empty dict
        mock_pool.enqueue_job.assert_awaited_once_with(
            "execute_workflow_by_id", WORKFLOW_ID, {}, _job_id=expected_job_id, _defer_until=None
        )

    @patch("app.services.workflow.queue_service.RedisPoolManager")
    async def test_queue_execution_failure(self, mock_redis):
        mock_pool = AsyncMock()
        mock_pool.enqueue_job = AsyncMock(return_value=None)
        mock_redis.get_pool = AsyncMock(return_value=mock_pool)

        result = await WorkflowQueueService.queue_workflow_execution(WORKFLOW_ID, USER_ID)
        # enqueue_job returning None means the job was deduped (already queued/running).
        # That is a success, not a failure.
        assert result is True

    @patch("app.services.workflow.queue_service.RedisPoolManager")
    async def test_queue_todo_workflow_generation_success(self, mock_redis):
        mock_pool = AsyncMock()
        mock_job = MagicMock()
        mock_job.job_id = "job_todo"
        mock_pool.enqueue_job = AsyncMock(return_value=mock_job)
        mock_pool.set = AsyncMock()
        mock_redis.get_pool = AsyncMock(return_value=mock_pool)

        result = await WorkflowQueueService.queue_todo_workflow_generation(
            "todo_123", USER_ID, "Buy groceries", "Weekly shopping"
        )
        assert result is True
        # Should set Redis flag
        mock_pool.set.assert_awaited_once()

    @patch("app.services.workflow.queue_service.RedisPoolManager")
    async def test_queue_todo_workflow_generation_failure(self, mock_redis):
        mock_pool = AsyncMock()
        mock_pool.enqueue_job = AsyncMock(return_value=None)
        mock_redis.get_pool = AsyncMock(return_value=mock_pool)

        result = await WorkflowQueueService.queue_todo_workflow_generation(
            "todo_123", USER_ID, "title"
        )
        assert result is False

    @patch("app.services.workflow.queue_service.RedisPoolManager")
    async def test_is_workflow_generating_true(self, mock_redis):
        mock_pool = AsyncMock()
        mock_pool.get = AsyncMock(return_value=b"1")
        mock_redis.get_pool = AsyncMock(return_value=mock_pool)

        result = await WorkflowQueueService.is_workflow_generating("todo_123")
        assert result is True

    @patch("app.services.workflow.queue_service.RedisPoolManager")
    async def test_is_workflow_generating_false(self, mock_redis):
        mock_pool = AsyncMock()
        mock_pool.get = AsyncMock(return_value=None)
        mock_redis.get_pool = AsyncMock(return_value=mock_pool)

        result = await WorkflowQueueService.is_workflow_generating("todo_123")
        assert result is False

    @patch("app.services.workflow.queue_service.RedisPoolManager")
    async def test_is_workflow_generating_exception_returns_false(self, mock_redis):
        mock_redis.get_pool = AsyncMock(side_effect=Exception("Redis error"))

        result = await WorkflowQueueService.is_workflow_generating("todo_123")
        assert result is False

    @patch("app.services.workflow.queue_service.RedisPoolManager")
    async def test_clear_workflow_generating_flag(self, mock_redis):
        mock_pool = AsyncMock()
        mock_pool.delete = AsyncMock()
        mock_redis.get_pool = AsyncMock(return_value=mock_pool)

        await WorkflowQueueService.clear_workflow_generating_flag("todo_123")
        mock_pool.delete.assert_awaited_once_with("todo_workflow_generating:todo_123")

    @patch("app.services.workflow.queue_service.RedisPoolManager")
    async def test_clear_workflow_generating_flag_exception_swallowed(self, mock_redis):
        mock_redis.get_pool = AsyncMock(side_effect=Exception("Redis error"))

        # Should not raise
        await WorkflowQueueService.clear_workflow_generating_flag("todo_123")


# ===========================================================================
# TriggerService tests
# ===========================================================================


class TestTriggerService:
    """Tests for TriggerService."""

    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_get_all_workflow_triggers_empty(self):
        result = await TriggerService.get_all_workflow_triggers()
        assert result == []

    # Safe-to-delete filtering moved to tests/unit/services/workflow/test_trigger_service_refcount.py when
    # the count became a sum over workflows AND todos — patching only workflow_repository here left three
    # of five tests passing vacuously (the unpatched todo call raised, caught, and returned an empty list).

    @patch("app.services.workflow.trigger_service.get_handler_by_name")
    async def test_register_triggers_no_handler_raises(self, mock_get_handler):
        mock_get_handler.return_value = None
        trigger = _make_trigger_config(trigger_type=TriggerType.INTEGRATION)

        with pytest.raises(
            TriggerRegistrationError, match="No handler found for trigger: unknown"
        ) as exc_info:
            await TriggerService.register_triggers(USER_ID, WORKFLOW_ID, "unknown", trigger)
        assert exc_info.value.trigger_name == "unknown"

    @patch("app.services.workflow.trigger_service.get_handler_by_name")
    async def test_register_triggers_success(self, mock_get_handler):
        mock_handler = MagicMock()
        mock_handler.register = AsyncMock(return_value=["tid_1", "tid_2"])
        mock_get_handler.return_value = mock_handler

        trigger = _make_trigger_config(trigger_type=TriggerType.INTEGRATION)
        result = await TriggerService.register_triggers(
            USER_ID, WORKFLOW_ID, "calendar_event", trigger
        )
        assert result == ["tid_1", "tid_2"]
        # The handler must receive user_id, owner_id, trigger_name and trigger_config
        # in exactly that positional order — dropping, nulling, or shuffling any of
        # them hands the provider the wrong owner or a null config.
        mock_handler.register.assert_awaited_once_with(
            USER_ID, WORKFLOW_ID, "calendar_event", trigger
        )

    @patch("app.services.workflow.trigger_service.get_handler_by_name")
    async def test_register_triggers_empty_result_is_a_success(self, mock_get_handler):
        mock_handler = MagicMock()
        mock_handler.register = AsyncMock(return_value=[])
        mock_get_handler.return_value = mock_handler

        trigger = _make_trigger_config(trigger_type=TriggerType.INTEGRATION)
        # Empty result is valid (e.g. account-level Gmail trigger has no per-workflow IDs).
        result = await TriggerService.register_triggers(
            USER_ID, WORKFLOW_ID, "calendar_event", trigger
        )
        assert result == []

    @patch("app.services.workflow.trigger_service.get_handler_by_name")
    async def test_register_triggers_type_error_re_raised(self, mock_get_handler):
        mock_handler = MagicMock()
        mock_handler.register = AsyncMock(side_effect=TypeError("Wrong type"))
        mock_get_handler.return_value = mock_handler

        trigger = _make_trigger_config(trigger_type=TriggerType.INTEGRATION)
        with pytest.raises(TypeError, match="Wrong type"):
            await TriggerService.register_triggers(USER_ID, WORKFLOW_ID, "trigger", trigger)

    @patch("app.services.workflow.trigger_service.get_handler_by_name")
    async def test_register_triggers_generic_exception_raises(self, mock_get_handler):
        mock_handler = MagicMock()
        mock_handler.register = AsyncMock(side_effect=RuntimeError("API down"))
        mock_get_handler.return_value = mock_handler

        trigger = _make_trigger_config(trigger_type=TriggerType.INTEGRATION)
        with pytest.raises(TriggerRegistrationError) as exc_info:
            await TriggerService.register_triggers(USER_ID, WORKFLOW_ID, "trigger", trigger)

        # The wrapper is what the caller sees, so it has to carry the original
        # failure forward: which trigger, what went wrong, and the cause chain.
        assert str(exc_info.value) == "Error registering triggers: RuntimeError: API down"
        assert exc_info.value.trigger_name == "trigger"
        assert isinstance(exc_info.value.__cause__, RuntimeError)

    async def test_unregister_triggers_empty_list(self):
        result = await TriggerService.unregister_triggers(USER_ID, "trigger", [])
        assert result is True

    @patch("app.services.workflow.trigger_service.get_handler_by_name")
    async def test_unregister_triggers_no_handler(self, mock_get_handler):
        mock_get_handler.return_value = None

        result = await TriggerService.unregister_triggers(USER_ID, "unknown", ["tid_1"])
        assert result is False

    @patch(
        "app.services.workflow.trigger_service.TriggerService.get_triggers_safe_to_delete",
        new_callable=AsyncMock,
        return_value=["tid_1"],
    )
    @patch("app.services.workflow.trigger_service.get_handler_by_name")
    async def test_unregister_triggers_success(self, mock_get_handler, mock_safe):
        mock_handler = MagicMock()
        mock_handler.unregister = AsyncMock(return_value=True)
        mock_get_handler.return_value = mock_handler

        result = await TriggerService.unregister_triggers(
            USER_ID, "calendar_event", ["tid_1"], workflow_id=WORKFLOW_ID
        )
        assert result is True
        mock_handler.unregister.assert_awaited_once_with(USER_ID, ["tid_1"])

    @patch(
        "app.services.workflow.trigger_service.TriggerService.get_triggers_safe_to_delete",
        new_callable=AsyncMock,
        return_value=[],
    )
    @patch("app.services.workflow.trigger_service.get_handler_by_name")
    async def test_unregister_triggers_none_safe_to_delete(self, mock_get_handler, mock_safe):
        mock_handler = MagicMock()
        mock_get_handler.return_value = mock_handler

        result = await TriggerService.unregister_triggers(USER_ID, "calendar_event", ["tid_1"])
        assert result is True
        # Handler.unregister should not be called
        mock_handler.unregister.assert_not_called()

    @patch(
        "app.services.workflow.trigger_service.TriggerService.get_triggers_safe_to_delete",
        new_callable=AsyncMock,
    )
    @patch("app.services.workflow.trigger_service.get_handler_by_name")
    async def test_unregister_triggers_exception_returns_false(self, mock_get_handler, mock_safe):
        mock_safe.side_effect = Exception("DB error")
        mock_handler = MagicMock()
        mock_get_handler.return_value = mock_handler

        result = await TriggerService.unregister_triggers(USER_ID, "trigger", ["tid_1"])
        assert result is False


# ===========================================================================
# Waits on a workflow's trigger being set up
# ===========================================================================


class TestTriggerConfiguredWaits:
    """Saving a workflow's trigger setup picks up whatever waited on the user doing it."""

    @staticmethod
    def _integration(trigger_name: str) -> TriggerConfig:
        return _make_trigger_config(trigger_type=TriggerType.INTEGRATION, trigger_name=trigger_name)

    @pytest.mark.parametrize(
        ("old", "new", "met"),
        [
            ("gmail_new_message", "calendar_event_created", True),
            ("gmail_new_message", "gmail_new_message", False),
        ],
        ids=["trigger-changed", "same-trigger-resaved"],
    )
    @patch("app.services.workflow.service.report_wait_met", new_callable=AsyncMock)
    @patch("app.services.workflow.service.WorkflowService.get_workflow", new_callable=AsyncMock)
    @patch(f"{_REPO}.update_for_user", new_callable=AsyncMock)
    async def test_only_a_changed_trigger_meets_the_wait(
        self,
        mock_update: AsyncMock,
        mock_get: AsyncMock,
        report: AsyncMock,
        old: str,
        new: str,
        met: bool,
    ) -> None:
        wf = _make_workflow(trigger_config=self._integration(old), activated=False)
        updated = _make_workflow(trigger_config=self._integration(new), activated=False)
        mock_get.side_effect = [wf, updated]
        mock_update.return_value = _make_workflow_doc(updated)

        await WorkflowService.update_workflow(
            WORKFLOW_ID, _make_update_request(trigger_config=self._integration(new)), USER_ID
        )

        if met:
            report.assert_awaited_once_with(
                USER_ID, WaitCondition.WORKFLOW_TRIGGER_CONFIGURED, WORKFLOW_ID
            )
        else:
            report.assert_not_awaited()

    @patch("app.services.workflow.service.report_wait_met", new_callable=AsyncMock)
    @patch("app.services.workflow.service.WorkflowService.get_workflow", new_callable=AsyncMock)
    @patch(f"{_REPO}.update_for_user", new_callable=AsyncMock)
    async def test_an_edit_that_leaves_the_trigger_alone_meets_nothing(
        self, mock_update: AsyncMock, mock_get: AsyncMock, report: AsyncMock
    ) -> None:
        wf = _make_workflow()
        mock_get.side_effect = [wf, wf]
        mock_update.return_value = _make_workflow_doc(wf)

        await WorkflowService.update_workflow(
            WORKFLOW_ID, _make_update_request(title="Renamed"), USER_ID
        )

        report.assert_not_awaited()

    @pytest.mark.parametrize("queued", [True, False])
    @patch("app.services.workflow.service.log")
    @patch(
        "app.services.workflow.service.WorkflowQueueService.queue_workflow_generation",
        new_callable=AsyncMock,
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_steps_left_for_later_are_queued_and_a_failed_queue_is_logged(
        self,
        _mock_create: AsyncMock,
        _mock_scheduler: MagicMock,
        mock_queue: AsyncMock,
        mock_log: MagicMock,
        queued: bool,
    ) -> None:
        mock_queue.return_value = queued
        request = _make_create_request().model_copy(
            update={"generate_immediately": False, "steps": None}
        )

        with patch("app.utils.auth_utils.user_repository.get", new=users_get):
            created = await _create(request, USER_ID)

        mock_queue.assert_awaited_once_with(created.id, USER_ID)
        failed_logs = [
            c
            for c in mock_log.error.call_args_list
            if "Failed to queue workflow generation" in c.args[0]
        ]
        assert len(failed_logs) == (0 if queued else 1)

    @patch(
        "app.services.workflow.service.WorkflowQueueService.queue_workflow_generation",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch(
        "app.services.workflow.service.WorkflowService.get_workflow",
        new_callable=AsyncMock,
        return_value=None,
    )
    @patch(
        "app.services.workflow.service.WorkflowService._generate_workflow_steps",
        new_callable=AsyncMock,
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_steps_generated_now_are_not_queued_again(
        self,
        _mock_create: AsyncMock,
        _mock_scheduler: MagicMock,
        mock_generate: AsyncMock,
        _mock_get: AsyncMock,
        mock_queue: AsyncMock,
    ) -> None:
        request = _make_create_request().model_copy(
            update={"generate_immediately": True, "steps": None}
        )

        with patch("app.utils.auth_utils.user_repository.get", new=users_get):
            await _create(request, USER_ID)

        workflow_id, user_id = last_await(mock_generate).args
        assert workflow_id and user_id == USER_ID
        _mock_get.assert_awaited_once_with(workflow_id, USER_ID)
        mock_queue.assert_not_awaited()

    @patch(
        "app.services.workflow.service.WorkflowService._generate_workflow_steps",
        new_callable=AsyncMock,
        side_effect=RuntimeError("generation failed"),
    )
    @patch("app.services.workflow.service.workflow_scheduler")
    @patch(f"{_REPO}.create", new_callable=_stores)
    async def test_a_step_generation_that_fails_after_the_write_is_raised(
        self,
        _mock_create: AsyncMock,
        _mock_scheduler: MagicMock,
        _mock_generate: AsyncMock,
    ) -> None:
        request = _make_create_request().model_copy(
            update={"generate_immediately": True, "steps": None}
        )

        with (
            patch("app.utils.auth_utils.user_repository.get", new=users_get),
            pytest.raises(RuntimeError, match="generation failed"),
        ):
            await _create(request, USER_ID)


# ---------------------------------------------------------------------------
# A trigger's integration counts as a requirement on every write path
# ---------------------------------------------------------------------------


def _gmail_triggered_workflow() -> Workflow:
    """Build a workflow whose trigger needs Gmail but whose steps need nothing."""
    return _make_workflow(
        activated=False,
        trigger_config=_make_trigger_config(
            trigger_type=TriggerType.INTEGRATION, trigger_name="gmail_new_message"
        ),
    )


@pytest.fixture
def _gmail_disconnected():
    status = AsyncMock(return_value={"gmail": False})
    with (
        patch("app.services.workflow.integration_requirements.get_all_integrations_status", status),
        patch("app.services.oauth.oauth_service.get_all_integrations_status", status),
    ):
        yield status


_GET_WORKFLOW = "app.services.workflow.service.WorkflowService.get_workflow"


@pytest.mark.usefixtures("_gmail_disconnected")
class TestTriggerIntegrationIsRequired:
    """Create, activate, regenerate and generate all ask the list view's question."""

    async def test_activate_names_the_trigger_integration(self) -> None:
        with (
            patch(_GET_WORKFLOW, new_callable=AsyncMock, return_value=_gmail_triggered_workflow()),
            patch(f"{_REPO}.activate", new_callable=AsyncMock) as activate,
            pytest.raises(ValueError, match=r"^Connect Gmail to enable this workflow\.$"),
        ):
            await WorkflowService.activate_workflow(WORKFLOW_ID, USER_ID)

        activate.assert_not_awaited()

    async def test_create_leaves_the_workflow_off(self, _gmail_disconnected: AsyncMock) -> None:
        request = _make_create_request(
            trigger_config=_gmail_triggered_workflow().trigger_config,
            steps=[WorkflowStep(id="s1", title="s", description="d")],
        )
        with (
            patch("app.utils.auth_utils.user_repository.get", new=users_get),
            patch("app.services.workflow.service.workflow_scheduler"),
            patch(f"{_REPO}.create", new_callable=_stores),
        ):
            result = await _create(request, USER_ID)

        assert result.activated is False
        # The gate asked about this user's connections, not anyone's.
        _gmail_disconnected.assert_awaited_with(USER_ID)

    async def test_regenerate_keeps_the_workflow_off(self) -> None:
        with (
            patch(_GET_WORKFLOW, new_callable=AsyncMock, return_value=_gmail_triggered_workflow()),
            patch.object(
                WorkflowGenerationService,
                "generate_steps_with_llm",
                new_callable=AsyncMock,
                return_value=[WorkflowStep(id="s1", title="s", description="d")],
            ),
            patch(f"{_REPO}.set_steps", new_callable=AsyncMock, return_value=None) as set_steps,
        ):
            await WorkflowService.regenerate_workflow_steps(WORKFLOW_ID, USER_ID)

        assert last_await(set_steps).kwargs["deactivate"] is True

    async def test_generate_keeps_the_workflow_off(self) -> None:
        with (
            patch(f"{_REPO}.touch", new_callable=AsyncMock),
            patch(_GET_WORKFLOW, new_callable=AsyncMock, return_value=_gmail_triggered_workflow()),
            patch.object(
                WorkflowGenerationService,
                "generate_steps_with_llm",
                new_callable=AsyncMock,
                return_value=[WorkflowStep(id="s1", title="s", description="d")],
            ),
            patch(f"{_REPO}.set_steps", new_callable=AsyncMock) as set_steps,
        ):
            await WorkflowService._generate_workflow_steps(WORKFLOW_ID, USER_ID)

        assert last_await(set_steps).kwargs["deactivate"] is True


_INVALIDATE_PAGES = "app.services.workflow.service.invalidate_public_pages"
_GET_WORKFLOW = "app.services.workflow.service.WorkflowService.get_workflow"
_GENERATE_STEPS = "app.services.workflow.service.WorkflowGenerationService.generate_steps_with_llm"


def _listed(is_public: bool) -> Workflow:
    workflow = _make_workflow()
    workflow.is_public = is_public
    return workflow


class TestPublicWorkflowWritesClearThePublicPages:
    """A write to a published workflow changes what /use-cases shows."""

    @pytest.mark.parametrize(
        ("public_before", "public_after", "clears"),
        [(True, True, True), (False, False, False), (False, True, True), (True, False, True)],
    )
    async def test_editing_a_workflow_clears_the_pages_when_it_is_published_at_either_end(
        self, public_before: bool, public_after: bool, clears: bool
    ) -> None:
        with (
            patch(_GET_WORKFLOW, AsyncMock(return_value=_listed(public_before))),
            patch(
                f"{_REPO}.update_for_user",
                AsyncMock(return_value=_make_workflow_doc(_listed(public_after))),
            ),
            patch(_INVALIDATE_PAGES, new_callable=AsyncMock) as invalidate_pages,
        ):
            await WorkflowService.update_workflow(
                WORKFLOW_ID, _make_update_request(title="Renamed"), USER_ID
            )

        expected = [call(PublicPageDomain.WORKFLOWS)] if clears else []
        assert invalidate_pages.await_args_list == expected

    async def test_an_edit_that_matched_no_workflow_leaves_the_pages_alone(self) -> None:
        with (
            patch(_GET_WORKFLOW, AsyncMock(return_value=_listed(True))),
            patch(f"{_REPO}.update_for_user", AsyncMock(return_value=None)),
            patch(_INVALIDATE_PAGES, new_callable=AsyncMock) as invalidate_pages,
        ):
            await WorkflowService.update_workflow(
                WORKFLOW_ID, _make_update_request(title="Renamed"), USER_ID
            )

        invalidate_pages.assert_not_awaited()

    @pytest.mark.parametrize(
        ("is_public", "deleted", "expected"),
        [
            (True, True, [call(PublicPageDomain.WORKFLOWS)]),
            (False, True, []),
            (True, False, []),
        ],
    )
    async def test_deleting_a_workflow_clears_the_pages_only_when_a_published_one_went(
        self, is_public: bool, deleted: bool, expected: list[object]
    ) -> None:
        with (
            patch(_GET_WORKFLOW, AsyncMock(return_value=_listed(is_public))),
            patch(f"{_REPO}.delete_for_user", AsyncMock(return_value=deleted)),
            patch(_INVALIDATE_PAGES, new_callable=AsyncMock) as invalidate_pages,
        ):
            await WorkflowService.delete_workflow(WORKFLOW_ID, USER_ID)

        assert invalidate_pages.await_args_list == expected

    @pytest.mark.parametrize("is_public", [True, False])
    async def test_regenerated_steps_clear_the_pages_only_for_a_published_workflow(
        self, is_public: bool
    ) -> None:
        workflow = _listed(is_public)
        steps = [WorkflowStep(id="step_0", title="New", category="gaia", description="New")]
        stored = _make_workflow_doc(workflow, steps=steps)
        with (
            patch(_GET_WORKFLOW, AsyncMock(return_value=workflow)),
            patch(_GENERATE_STEPS, AsyncMock(return_value=steps)),
            patch(f"{_REPO}.set_steps", AsyncMock(return_value=stored)),
            patch(_INVALIDATE_PAGES, new_callable=AsyncMock) as invalidate_pages,
        ):
            await WorkflowService.regenerate_workflow_steps(WORKFLOW_ID, USER_ID)

        expected = [call(PublicPageDomain.WORKFLOWS)] if is_public else []
        assert invalidate_pages.await_args_list == expected

    @pytest.mark.parametrize("is_public", [True, False])
    async def test_generated_steps_clear_the_pages_only_for_a_published_workflow(
        self, is_public: bool
    ) -> None:
        workflow = _listed(is_public)
        steps = [WorkflowStep(id="step_0", title="S", category="gaia", description="D")]
        stored = _make_workflow_doc(workflow, steps=steps)
        with (
            patch(_GET_WORKFLOW, AsyncMock(return_value=workflow)),
            patch(_GENERATE_STEPS, AsyncMock(return_value=steps)),
            patch(f"{_REPO}.touch", AsyncMock(return_value=_make_workflow_doc(workflow))),
            patch(f"{_REPO}.set_steps", AsyncMock(return_value=stored)),
            patch(_INVALIDATE_PAGES, new_callable=AsyncMock) as invalidate_pages,
        ):
            await WorkflowService._generate_workflow_steps(WORKFLOW_ID, USER_ID)

        expected = [call(PublicPageDomain.WORKFLOWS)] if is_public else []
        assert invalidate_pages.await_args_list == expected


class TestCommunityWorkflowsCacheKey:
    async def test_the_list_is_cached_under_the_prefix_a_workflow_change_clears(self) -> None:
        with (
            patch("app.decorators.caching.get_cache", AsyncMock(return_value=None)) as get_cache,
            patch("app.decorators.caching.set_cache", new_callable=AsyncMock) as set_cache,
            patch(f"{_REPO}.find_community", AsyncMock(return_value=[])),
            patch(f"{_REPO}.count_community", AsyncMock(return_value=0)),
        ):
            await WorkflowService.get_community_workflows(limit=100, offset=200)

        key = "workflows:community:100:200:None"
        assert last_await(get_cache).args[0] == key
        assert last_await(set_cache).kwargs["key"] == key
        assert key.startswith(f"{PUBLIC_LIST_CACHE_PREFIXES[PublicPageDomain.WORKFLOWS]}:")
