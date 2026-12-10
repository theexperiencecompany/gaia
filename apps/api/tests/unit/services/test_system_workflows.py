"""Unit tests for app/services/system_workflows/provisioner.py.

Covers:
- provision_system_workflows: no entries, idempotent skip, success, AlreadyExistsError, generic error
- _notify_workflows_provisioned: single vs multiple workflows, notification failure
- reset_system_workflow_to_default: not found, no registry key, success with trigger re-registration,
  trigger registration failure, old trigger unregister failure (non-fatal)
"""

from datetime import UTC
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.briefing import (
    DAILY_BRIEFING_WORKFLOW_KEY,
    WEEKLY_DIGEST_WORKFLOW_KEY,
)
from app.constants.log_tags import LogTag
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.errors import AlreadyExistsError
from app.models.briefing_state_models import BriefingStateDocument
from app.models.notification.notification_models import notification_id
from app.models.payment_models import PlanType
from app.models.quiet_hours_models import QuietHours
from app.models.scheduler_models import DeactivationReason
from app.models.user_models import UserDocument
from app.models.workflow_models import (
    TriggerConfig,
    TriggerType,
    WorkflowDocument,
    WorkflowOrigin,
)
from app.services.system_workflows.provisioner import (
    _notify_workflows_provisioned,
    _switch_on_or_wait_for_pro,
    provision_system_workflows,
    reset_system_workflow_to_default,
)
from app.workers.brief_slots import slot_minute

MODULE = "app.services.system_workflows.provisioner"


def _created(workflow_id: str, *, activated: bool) -> MagicMock:
    """Return a workflow as create_workflow does: switched on unless an integration was missing."""
    return MagicMock(id=workflow_id, activated=activated)


def _make_workflow_request(
    title: str = "Test Workflow",
    description: str = "A test workflow",
) -> MagicMock:
    """Build a mock CreateWorkflowRequest."""
    req = MagicMock()
    req.title = title
    req.description = description
    req.prompt = "do something"
    req.steps = []
    req.trigger_config = TriggerConfig(type=TriggerType.MANUAL)
    return req


def _make_factory(request: MagicMock | None = None) -> MagicMock:
    if request is None:
        request = _make_workflow_request()
    factory = MagicMock(return_value=request)
    return factory


def _existing_wf(
    key: str = "gmail_digest",
    composio_trigger_ids: list[str] | None = None,
    trigger_name: str | None = "gmail_new_message",
) -> MagicMock:
    """Build a stand-in WorkflowDocument as get_system_workflow_for_user returns it."""
    wf = MagicMock()
    wf.system_workflow_key = key
    wf.trigger_config = MagicMock()
    wf.trigger_config.composio_trigger_ids = composio_trigger_ids
    wf.trigger_config.trigger_name = trigger_name
    return wf


@pytest.fixture(autouse=True)
def _patch_log():
    with patch(f"{MODULE}.log") as mock_log:
        yield mock_log


class TestProvisionSystemWorkflows:
    @pytest.mark.asyncio
    @patch(f"{MODULE}.SYSTEM_WORKFLOWS_BY_INTEGRATION", {})
    async def test_no_entries_for_integration(self) -> None:
        from app.services.system_workflows.provisioner import provision_system_workflows

        # Should return without error
        await provision_system_workflows("user-1", "slack", "Slack")

    @pytest.mark.asyncio
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.WorkflowService")
    async def test_connecting_gmail_provisions_no_workflow(
        self, mock_workflow_svc: MagicMock, mock_repo: MagicMock
    ) -> None:
        """The Inbox desk tracked todo replaced the Inbox Triage workflow."""
        from app.services.system_workflows.provisioner import provision_system_workflows

        mock_repo.find_system_workflow = AsyncMock(return_value=None)
        mock_workflow_svc.create_workflow = AsyncMock()

        await provision_system_workflows("user-1", "gmail", "Gmail")

        mock_repo.find_system_workflow.assert_not_awaited()
        mock_workflow_svc.create_workflow.assert_not_awaited()

    @pytest.mark.asyncio
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.WorkflowService")
    async def test_idempotent_skip_existing(
        self,
        mock_workflow_svc: MagicMock,
        mock_repo: MagicMock,
    ) -> None:
        mock_repo.find_system_workflow = AsyncMock(return_value=MagicMock(spec=WorkflowDocument))
        factory = _make_factory()

        with patch.dict(
            f"{MODULE}.SYSTEM_WORKFLOWS_BY_INTEGRATION",
            {"gmail": [("gmail_digest", factory)]},
        ):
            from app.services.system_workflows.provisioner import (
                provision_system_workflows,
            )

            await provision_system_workflows("user-1", "gmail", "Gmail")

        mock_workflow_svc.create_workflow.assert_not_called()
        factory.assert_not_called()

    @pytest.mark.asyncio
    @patch(f"{MODULE}.install_recipe", new_callable=AsyncMock)
    @patch(f"{MODULE}._switch_on_or_wait_for_pro", new_callable=AsyncMock)
    @patch(f"{MODULE}._notify_workflows_provisioned", new_callable=AsyncMock)
    @patch(f"{MODULE}.WorkflowService")
    @patch(f"{MODULE}.workflow_repository")
    async def test_successful_provisioning(
        self,
        mock_repo: MagicMock,
        mock_workflow_svc: MagicMock,
        mock_notify: AsyncMock,
        _switch: AsyncMock,
        _install: AsyncMock,
    ) -> None:
        mock_repo.find_system_workflow = AsyncMock(return_value=None)
        mock_workflow_svc.create_workflow = AsyncMock()
        req = _make_workflow_request()
        factory = _make_factory(req)

        with patch.dict(
            f"{MODULE}.SYSTEM_WORKFLOWS_BY_INTEGRATION",
            {"gmail": [("gmail_digest", factory)]},
        ):
            from app.services.system_workflows.provisioner import (
                provision_system_workflows,
            )

            await provision_system_workflows("user-1", "gmail", "Gmail")

        mock_workflow_svc.create_workflow.assert_awaited_once_with(
            req, "user-1", created_via=WorkflowOrigin.SYSTEM
        )
        mock_notify.assert_awaited_once_with("user-1", "Gmail", [req])

    @pytest.mark.asyncio
    @patch(f"{MODULE}._notify_workflows_provisioned", new_callable=AsyncMock)
    @patch(f"{MODULE}.WorkflowService")
    @patch(f"{MODULE}.workflow_repository")
    async def test_duplicate_key_error_skipped(
        self,
        mock_repo: MagicMock,
        mock_workflow_svc: MagicMock,
        mock_notify: AsyncMock,
    ) -> None:
        mock_repo.find_system_workflow = AsyncMock(return_value=None)
        mock_workflow_svc.create_workflow = AsyncMock(side_effect=AlreadyExistsError("dup"))
        factory = _make_factory()

        with patch.dict(
            f"{MODULE}.SYSTEM_WORKFLOWS_BY_INTEGRATION",
            {"gmail": [("gmail_digest", factory)]},
        ):
            from app.services.system_workflows.provisioner import (
                provision_system_workflows,
            )

            with patch(f"{MODULE}.log") as log:
                await provision_system_workflows("user-1", "gmail", "Gmail")

        # No notification because nothing was created, and a concurrent create is no failure
        mock_notify.assert_not_awaited()
        log.error.assert_not_called()

    @pytest.mark.asyncio
    @patch(f"{MODULE}.install_recipe", new_callable=AsyncMock)
    @patch(f"{MODULE}._switch_on_or_wait_for_pro", new_callable=AsyncMock)
    @patch(f"{MODULE}._notify_workflows_provisioned", new_callable=AsyncMock)
    @patch(f"{MODULE}.WorkflowService")
    @patch(f"{MODULE}.workflow_repository")
    async def test_a_workflow_created_concurrently_does_not_stop_the_next_one(
        self,
        mock_repo: MagicMock,
        mock_workflow_svc: MagicMock,
        mock_notify: AsyncMock,
        _switch: AsyncMock,
        _install: AsyncMock,
    ) -> None:
        mock_repo.find_system_workflow = AsyncMock(return_value=None)
        mock_workflow_svc.create_workflow = AsyncMock(
            side_effect=[AlreadyExistsError("dup"), MagicMock()]
        )
        second = _make_workflow_request(title="Second")

        with patch.dict(
            f"{MODULE}.SYSTEM_WORKFLOWS_BY_INTEGRATION",
            {"gmail": [("first", _make_factory()), ("second", _make_factory(second))]},
        ):
            await provision_system_workflows("user-1", "gmail", "Gmail")

        mock_notify.assert_awaited_once_with("user-1", "Gmail", [second])

    @pytest.mark.asyncio
    @patch(f"{MODULE}._notify_workflows_provisioned", new_callable=AsyncMock)
    @patch(f"{MODULE}.WorkflowService")
    @patch(f"{MODULE}.workflow_repository")
    async def test_a_create_failure_fails_the_provisioning_loudly(
        self,
        mock_repo: MagicMock,
        mock_workflow_svc: MagicMock,
        mock_notify: AsyncMock,
    ) -> None:
        mock_repo.find_system_workflow = AsyncMock(return_value=None)
        mock_workflow_svc.create_workflow = AsyncMock(side_effect=RuntimeError("unexpected"))
        factory = _make_factory()

        with patch.dict(
            f"{MODULE}.SYSTEM_WORKFLOWS_BY_INTEGRATION",
            {"gmail": [("gmail_digest", factory)]},
        ):
            from app.services.system_workflows.provisioner import (
                provision_system_workflows,
            )

            with pytest.raises(RuntimeError, match="unexpected"):
                await provision_system_workflows("user-1", "gmail", "Gmail")

        mock_notify.assert_not_awaited()


@pytest.mark.parametrize(
    ("profile", "expected_timezone"),
    [
        (UserDocument(email="user@example.com", timezone="Asia/Kolkata"), "Asia/Kolkata"),
        (
            UserDocument(
                email="user@example.com",
            ),
            "UTC",
        ),
        (UserDocument(email="user@example.com", timezone="   "), "UTC"),
        (None, "UTC"),
    ],
    ids=["profile-timezone", "unset", "blank", "no-user"],
)
@patch(f"{MODULE}._notify_workflows_provisioned", new_callable=AsyncMock)
@patch(f"{MODULE}._switch_on_or_wait_for_pro", new_callable=AsyncMock)
@patch(f"{MODULE}.ensure_trigger_config_object")
@patch("app.services.user_service.get_user_by_id", new_callable=AsyncMock)
@patch(f"{MODULE}.WorkflowService")
@patch(f"{MODULE}.workflow_repository")
async def test_provisioning_stamps_the_profile_timezone_on_schedule_workflows(
    mock_repo: MagicMock,
    mock_service: MagicMock,
    mock_get_user: AsyncMock,
    mock_ensure: MagicMock,
    _activate: AsyncMock,
    _notify: AsyncMock,
    profile: UserDocument | None,
    expected_timezone: str,
) -> None:
    from app.services.system_workflows.provisioner import provision_system_workflows

    mock_repo.find_system_workflow = AsyncMock(return_value=None)
    mock_service.create_workflow = AsyncMock(return_value=MagicMock(id="wf-created"))
    mock_get_user.return_value = profile
    trigger_config = MagicMock(type=TriggerType.SCHEDULE, timezone=None)
    mock_ensure.return_value = trigger_config
    request = _make_workflow_request()
    with patch.dict(
        f"{MODULE}.SYSTEM_WORKFLOWS_BY_INTEGRATION",
        {"gmail": [("gmail_digest", _make_factory(request))]},
    ):
        await provision_system_workflows("user-1", "gmail", "Gmail", notify=False)

    mock_get_user.assert_awaited_once_with("user-1")
    assert request.trigger_config is trigger_config
    assert trigger_config.timezone == expected_timezone
    mock_service.create_workflow.assert_awaited_once_with(
        request, "user-1", created_via=WorkflowOrigin.SYSTEM
    )


class TestNotifyWorkflowsProvisioned:
    @pytest.mark.asyncio
    @patch(f"{MODULE}.NotificationService")
    async def test_single_workflow_title(self, mock_notif_cls: MagicMock) -> None:
        mock_svc = AsyncMock()
        mock_notif_cls.return_value = mock_svc

        from app.services.system_workflows.provisioner import (
            _notify_workflows_provisioned,
        )

        req = _make_workflow_request("Email Digest", "Daily digest of important emails")
        await _notify_workflows_provisioned("user-1", "Gmail", [req])

        mock_svc.notify.assert_awaited_once()
        call_args = mock_svc.notify.call_args
        notification = call_args[0][0]
        assert "I set up a workflow" in notification.content.title
        assert "Gmail" in notification.content.title

    @pytest.mark.asyncio
    @patch(f"{MODULE}.NotificationService")
    async def test_multiple_workflows_title(self, mock_notif_cls: MagicMock) -> None:
        mock_svc = AsyncMock()
        mock_notif_cls.return_value = mock_svc

        from app.services.system_workflows.provisioner import (
            _notify_workflows_provisioned,
        )

        req1 = _make_workflow_request("Digest", "desc1")
        req2 = _make_workflow_request("Sorter", "desc2")
        await _notify_workflows_provisioned("user-1", "Gmail", [req1, req2])

        notification = mock_svc.notify.call_args[0][0]
        assert "2 workflows" in notification.content.title

    @pytest.mark.asyncio
    @patch(f"{MODULE}.NotificationService")
    async def test_one_set_of_workflows_is_announced_under_one_id_in_any_order(
        self, mock_notif_cls: MagicMock
    ) -> None:
        mock_svc = AsyncMock()
        mock_notif_cls.return_value = mock_svc
        digest = _make_workflow_request("Digest", "desc1")
        sorter = _make_workflow_request("Sorter", "desc2")

        await _notify_workflows_provisioned("user-1", "Gmail", [sorter, digest])

        notification = mock_svc.notify.call_args[0][0]
        assert notification.id == notification_id(
            "user-1", "system_workflows_provisioned", "Gmail", "Digest,Sorter"
        )

    @pytest.mark.asyncio
    @patch(f"{MODULE}.NotificationService")
    async def test_the_body_lists_every_workflow_one_per_line_with_its_description(
        self, mock_notif_cls: MagicMock
    ) -> None:
        """The user only learns what was switched on from this body, so each workflow needs its own bulleted line."""
        mock_svc = AsyncMock()
        mock_notif_cls.return_value = mock_svc

        from app.services.system_workflows.provisioner import (
            _notify_workflows_provisioned,
        )

        req1 = _make_workflow_request("Digest", "Daily digest")
        req2 = _make_workflow_request("Sorter", "Files your mail")
        await _notify_workflows_provisioned("user-1", "Gmail", [req1, req2])

        notification = mock_svc.notify.call_args[0][0]
        assert notification.content.body == (
            "Here's what I've got running for you:\n\n"
            "\u2022 Digest: Daily digest\n"
            "\u2022 Sorter: Files your mail\n\n"
            "You can adjust or turn them off anytime."
        )

    @pytest.mark.asyncio
    @patch(f"{MODULE}.NotificationService")
    async def test_notification_failure_does_not_raise(self, mock_notif_cls: MagicMock) -> None:
        mock_svc = AsyncMock()
        mock_svc.notify = AsyncMock(side_effect=RuntimeError("notify fail"))
        mock_notif_cls.return_value = mock_svc

        from app.services.system_workflows.provisioner import (
            _notify_workflows_provisioned,
        )

        # Should not raise
        await _notify_workflows_provisioned("user-1", "Gmail", [_make_workflow_request()])


class TestResetSystemWorkflowToDefault:
    @pytest.mark.asyncio
    @patch(f"{MODULE}.workflow_repository")
    async def test_workflow_not_found(self, mock_repo: MagicMock) -> None:
        mock_repo.get_system_workflow_for_user = AsyncMock(return_value=None)

        from app.services.system_workflows.provisioner import (
            reset_system_workflow_to_default,
        )

        result = await reset_system_workflow_to_default("wf-1", "user-1")
        assert result is False

    @pytest.mark.asyncio
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {})
    async def test_no_registry_entry(self, mock_repo: MagicMock) -> None:
        mock_repo.get_system_workflow_for_user = AsyncMock(
            return_value=_existing_wf(
                key="unknown_key", composio_trigger_ids=None, trigger_name=None
            )
        )

        from app.services.system_workflows.provisioner import (
            reset_system_workflow_to_default,
        )

        result = await reset_system_workflow_to_default("wf-1", "user-1")
        assert result is False

    @pytest.mark.asyncio
    @patch(f"{MODULE}.install_recipe", new_callable=AsyncMock)
    @patch(f"{MODULE}.workflow_repository")
    async def test_a_reset_that_wrote_nothing_fails_and_stores_no_recipe(
        self, mock_repo: MagicMock, install: AsyncMock
    ) -> None:
        mock_repo.get_system_workflow_for_user = AsyncMock(
            return_value=_existing_wf(
                key="calendar:meeting_reminder", composio_trigger_ids=None, trigger_name=None
            )
        )
        mock_repo.reset_system_workflow = AsyncMock(return_value=None)
        request = _make_workflow_request()
        request.trigger_config = TriggerConfig(type=TriggerType.MANUAL, timezone="UTC")

        with patch.dict(
            f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY",
            {"calendar:meeting_reminder": MagicMock(return_value=request)},
        ):
            from app.services.system_workflows.provisioner import (
                reset_system_workflow_to_default,
            )

            result = await reset_system_workflow_to_default("wf-1", "user-1")

        assert result is False
        install.assert_not_awaited()

    @pytest.mark.asyncio
    @patch(f"{MODULE}.install_recipe", new_callable=AsyncMock)
    @patch(f"{MODULE}.workflow_repository")
    async def test_a_reset_stores_the_recipe_against_the_reset_workflow(
        self, mock_repo: MagicMock, install: AsyncMock
    ) -> None:
        """The reset rewrites prompt and steps, so the old playbook's hash is stale; the shipped recipe replaces it."""
        mock_repo.get_system_workflow_for_user = AsyncMock(
            return_value=_existing_wf(
                key="calendar:meeting_reminder", composio_trigger_ids=None, trigger_name=None
            )
        )
        reset_doc = MagicMock()
        mock_repo.reset_system_workflow = AsyncMock(return_value=reset_doc)
        request = _make_workflow_request()
        request.trigger_config = TriggerConfig(type=TriggerType.MANUAL, timezone="UTC")

        with patch.dict(
            f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY",
            {"calendar:meeting_reminder": MagicMock(return_value=request)},
        ):
            from app.services.system_workflows.provisioner import (
                reset_system_workflow_to_default,
            )

            result = await reset_system_workflow_to_default("wf-1", "user-1")

        assert result is True
        install.assert_awaited_once_with(
            "calendar:meeting_reminder", "wf-1", "user-1", reset_doc.prompt, reset_doc.steps
        )

    @pytest.mark.asyncio
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.TriggerService")
    @patch(f"{MODULE}.ensure_trigger_config_object")
    async def test_successful_reset_with_triggers(
        self,
        mock_ensure: MagicMock,
        mock_trigger_svc: MagicMock,
        mock_repo: MagicMock,
    ) -> None:
        # Existing workflow doc
        mock_repo.get_system_workflow_for_user = AsyncMock(
            return_value=_existing_wf(composio_trigger_ids=["old-t1"])
        )
        mock_repo.reset_system_workflow = AsyncMock()

        # Mock trigger config object
        trigger_config = MagicMock()
        trigger_config.trigger_name = "gmail_new_message"
        trigger_config.model_dump.return_value = {
            "type": "integration",
            "trigger_name": "gmail_new_message",
        }
        mock_ensure.return_value = trigger_config

        from app.models.workflow_models import TriggerType

        trigger_config.type = TriggerType.INTEGRATION

        mock_trigger_svc.register_triggers = AsyncMock(return_value=["new-t1"])
        mock_trigger_svc.unregister_triggers = AsyncMock()

        req = _make_workflow_request()
        req.steps = ["step-1"]
        factory = MagicMock(return_value=req)

        with patch.dict(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {"gmail_digest": factory}):
            from app.services.system_workflows.provisioner import (
                reset_system_workflow_to_default,
            )

            result = await reset_system_workflow_to_default("wf-1", "user-1")

        assert result is True

        # The workflow id and user id must flow through to both trigger calls.
        assert mock_trigger_svc.register_triggers.await_args.kwargs["user_id"] == "user-1"
        assert mock_trigger_svc.register_triggers.await_args.kwargs["owner_id"] == "wf-1"
        assert mock_trigger_svc.unregister_triggers.await_args.kwargs["user_id"] == "user-1"
        assert mock_trigger_svc.unregister_triggers.await_args.kwargs["workflow_id"] == "wf-1"
        assert mock_trigger_svc.unregister_triggers.await_args.kwargs["trigger_ids"] == ["old-t1"]

        # The definition re-applied to the document is assembled from the factory
        # request plus the freshly registered trigger ids.
        mock_repo.reset_system_workflow.assert_awaited_once()
        definition = mock_repo.reset_system_workflow.await_args.args[1]
        assert definition.title == req.title
        assert definition.description == req.description
        assert definition.prompt == req.prompt
        assert definition.steps == ["step-1"]
        assert definition.trigger_config is trigger_config
        assert definition.composio_trigger_ids == ["new-t1"]

    @pytest.mark.asyncio
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.TriggerService")
    @patch(f"{MODULE}.ensure_trigger_config_object")
    async def test_trigger_registration_failure_aborts(
        self,
        mock_ensure: MagicMock,
        mock_trigger_svc: MagicMock,
        mock_repo: MagicMock,
    ) -> None:
        mock_repo.get_system_workflow_for_user = AsyncMock(
            return_value=_existing_wf(composio_trigger_ids=[])
        )

        from app.models.workflow_models import TriggerType

        trigger_config = MagicMock()
        trigger_config.type = TriggerType.INTEGRATION
        trigger_config.trigger_name = "gmail_new_message"
        trigger_config.model_dump.return_value = {}
        mock_ensure.return_value = trigger_config

        mock_trigger_svc.register_triggers = AsyncMock(side_effect=RuntimeError("fail"))

        req = _make_workflow_request()
        factory = MagicMock(return_value=req)

        with patch.dict(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {"gmail_digest": factory}):
            from app.services.system_workflows.provisioner import (
                reset_system_workflow_to_default,
            )

            result = await reset_system_workflow_to_default("wf-1", "user-1")

        assert result is False
        mock_repo.reset_system_workflow = AsyncMock()
        # update_one should NOT have been called
        # (it wasn't set up as a call, so we just verify register was called)
        mock_trigger_svc.register_triggers.assert_awaited_once()

    @pytest.mark.asyncio
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.TriggerService")
    @patch(f"{MODULE}.ensure_trigger_config_object")
    async def test_empty_trigger_registration_aborts(
        self,
        mock_ensure: MagicMock,
        mock_trigger_svc: MagicMock,
        mock_repo: MagicMock,
    ) -> None:
        mock_repo.get_system_workflow_for_user = AsyncMock(
            return_value=_existing_wf(composio_trigger_ids=[], trigger_name="t")
        )

        from app.models.workflow_models import TriggerType

        trigger_config = MagicMock()
        trigger_config.type = TriggerType.INTEGRATION
        trigger_config.trigger_name = "gmail_new_message"
        trigger_config.model_dump.return_value = {}
        mock_ensure.return_value = trigger_config

        mock_trigger_svc.register_triggers = AsyncMock(return_value=[])

        req = _make_workflow_request()
        factory = MagicMock(return_value=req)

        with patch.dict(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {"gmail_digest": factory}):
            from app.services.system_workflows.provisioner import (
                reset_system_workflow_to_default,
            )

            result = await reset_system_workflow_to_default("wf-1", "user-1")

        assert result is False

    @pytest.mark.asyncio
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.TriggerService")
    @patch(f"{MODULE}.ensure_trigger_config_object")
    async def test_old_trigger_unregister_failure_nonfatal(
        self,
        mock_ensure: MagicMock,
        mock_trigger_svc: MagicMock,
        mock_repo: MagicMock,
    ) -> None:
        mock_repo.get_system_workflow_for_user = AsyncMock(
            return_value=_existing_wf(composio_trigger_ids=["old-t1"])
        )
        mock_repo.reset_system_workflow = AsyncMock()

        from app.models.workflow_models import TriggerType

        trigger_config = MagicMock()
        trigger_config.type = TriggerType.INTEGRATION
        trigger_config.trigger_name = "gmail_new_message"
        trigger_config.model_dump.return_value = {"type": "integration"}
        mock_ensure.return_value = trigger_config

        mock_trigger_svc.register_triggers = AsyncMock(return_value=["new-t1"])
        mock_trigger_svc.unregister_triggers = AsyncMock(
            side_effect=RuntimeError("unregister fail")
        )

        req = _make_workflow_request()
        req.steps = []
        factory = MagicMock(return_value=req)

        with patch.dict(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {"gmail_digest": factory}):
            from app.services.system_workflows.provisioner import (
                reset_system_workflow_to_default,
            )

            result = await reset_system_workflow_to_default("wf-1", "user-1")

        # Unregister failure is non-fatal — reset should still succeed
        assert result is True
        mock_repo.reset_system_workflow.assert_awaited_once()

    @pytest.mark.asyncio
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.ensure_trigger_config_object")
    async def test_manual_trigger_no_registration(
        self,
        mock_ensure: MagicMock,
        mock_repo: MagicMock,
    ) -> None:
        """Manual trigger workflows skip trigger registration entirely."""
        mock_repo.get_system_workflow_for_user = AsyncMock(
            return_value=_existing_wf(key="manual_wf", composio_trigger_ids=None, trigger_name=None)
        )
        mock_repo.reset_system_workflow = AsyncMock()

        from app.models.workflow_models import TriggerType

        trigger_config = MagicMock()
        trigger_config.type = TriggerType.MANUAL
        trigger_config.trigger_name = None
        trigger_config.model_dump.return_value = {"type": "manual"}
        mock_ensure.return_value = trigger_config

        req = _make_workflow_request()
        req.steps = []
        factory = MagicMock(return_value=req)

        with patch.dict(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {"manual_wf": factory}):
            from app.services.system_workflows.provisioner import (
                reset_system_workflow_to_default,
            )

            result = await reset_system_workflow_to_default("wf-1", "user-1")

        assert result is True
        mock_repo.reset_system_workflow.assert_awaited_once()

    @pytest.mark.asyncio
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.ensure_trigger_config_object")
    async def test_reset_restores_prompt(
        self,
        mock_ensure: MagicMock,
        mock_repo: MagicMock,
    ) -> None:
        """The run executes workflow.prompt, so reset must restore it too."""
        mock_repo.get_system_workflow_for_user = AsyncMock(
            return_value=_existing_wf(key="manual_wf", composio_trigger_ids=None, trigger_name=None)
        )
        mock_repo.reset_system_workflow = AsyncMock()

        from app.models.workflow_models import TriggerType

        trigger_config = MagicMock()
        trigger_config.type = TriggerType.MANUAL
        trigger_config.trigger_name = None
        trigger_config.model_dump.return_value = {"type": "manual"}
        mock_ensure.return_value = trigger_config

        req = _make_workflow_request()
        req.prompt = "the factory prompt"
        factory = MagicMock(return_value=req)

        with patch.dict(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {"manual_wf": factory}):
            from app.services.system_workflows.provisioner import (
                reset_system_workflow_to_default,
            )

            result = await reset_system_workflow_to_default("wf-1", "user-1")

        assert result is True
        definition = mock_repo.reset_system_workflow.await_args.args[1]
        assert definition.prompt == "the factory prompt"

    @pytest.mark.asyncio
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.ensure_trigger_config_object")
    async def test_reset_writes_the_factorys_title_description_steps_and_triggers(
        self,
        mock_ensure: MagicMock,
        mock_repo: MagicMock,
    ) -> None:
        """Every field SystemWorkflowDefinition is built from must be the factory's actual value, not a None or stale fallback."""
        mock_repo.get_system_workflow_for_user = AsyncMock(
            return_value=_existing_wf(key="manual_wf", composio_trigger_ids=None, trigger_name=None)
        )
        mock_repo.reset_system_workflow = AsyncMock()

        from app.models.workflow_models import TriggerType

        trigger_config = MagicMock()
        trigger_config.type = TriggerType.MANUAL
        trigger_config.trigger_name = None
        trigger_config.model_dump.return_value = {"type": "manual"}
        mock_ensure.return_value = trigger_config

        req = _make_workflow_request(title="Refreshed Title", description="Refreshed description")
        req.steps = [{"action": "noop"}]
        factory = MagicMock(return_value=req)

        with patch.dict(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {"manual_wf": factory}):
            from app.services.system_workflows.provisioner import (
                reset_system_workflow_to_default,
            )

            result = await reset_system_workflow_to_default("wf-1", "user-1")

        assert result is True
        definition = mock_repo.reset_system_workflow.await_args.args[1]
        assert definition.title == "Refreshed Title"
        assert definition.description == "Refreshed description"
        assert definition.steps == [{"action": "noop"}]
        assert definition.trigger_config is trigger_config
        # No integration trigger to re-register (MANUAL type) -> [], not None.
        assert definition.composio_trigger_ids == []

    @pytest.mark.asyncio
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.ensure_trigger_config_object")
    async def test_reset_preserves_a_genuinely_blank_description(
        self,
        mock_ensure: MagicMock,
        mock_repo: MagicMock,
    ) -> None:
        """request.description or "" only turns None into "" — a blank-but-not-None description must reach the definition unchanged."""
        mock_repo.get_system_workflow_for_user = AsyncMock(
            return_value=_existing_wf(key="manual_wf", composio_trigger_ids=None, trigger_name=None)
        )
        mock_repo.reset_system_workflow = AsyncMock()

        from app.models.workflow_models import TriggerType

        trigger_config = MagicMock()
        trigger_config.type = TriggerType.MANUAL
        trigger_config.trigger_name = None
        trigger_config.model_dump.return_value = {"type": "manual"}
        mock_ensure.return_value = trigger_config

        req = _make_workflow_request(title="Title", description="")
        req.steps = []
        factory = MagicMock(return_value=req)

        with patch.dict(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {"manual_wf": factory}):
            from app.services.system_workflows.provisioner import (
                reset_system_workflow_to_default,
            )

            result = await reset_system_workflow_to_default("wf-1", "user-1")

        assert result is True
        definition = mock_repo.reset_system_workflow.await_args.args[1]
        assert definition.description == ""

    @pytest.mark.asyncio
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.ensure_trigger_config_object")
    async def test_reregister_and_unregister_receive_this_workflow_and_user(
        self,
        mock_ensure: MagicMock,
        mock_repo: MagicMock,
    ) -> None:
        """The orchestrator's calls into the two trigger helpers must carry THIS reset's workflow_id and user_id, never None for either."""
        mock_repo.get_system_workflow_for_user = AsyncMock(
            return_value=_existing_wf(
                composio_trigger_ids=["old-t1"], trigger_name="gmail_new_message"
            )
        )
        mock_repo.reset_system_workflow = AsyncMock()

        from app.models.workflow_models import TriggerType

        trigger_config = MagicMock()
        trigger_config.type = TriggerType.INTEGRATION
        trigger_config.trigger_name = "gmail_new_message"
        trigger_config.model_dump.return_value = {"type": "integration"}
        mock_ensure.return_value = trigger_config

        req = _make_workflow_request()
        req.steps = []
        factory = MagicMock(return_value=req)

        reregister = AsyncMock(return_value=["new-t1"])
        unregister = AsyncMock()
        with (
            patch.dict(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {"gmail_digest": factory}),
            patch(f"{MODULE}._reregister_triggers_for_reset", reregister),
            patch(f"{MODULE}._unregister_old_triggers_for_reset", unregister),
        ):
            from app.services.system_workflows.provisioner import (
                reset_system_workflow_to_default,
            )

            result = await reset_system_workflow_to_default("wf-1", "user-1")

        assert result is True
        reregister.assert_awaited_once_with(trigger_config, "wf-1", "user-1")
        unregister.assert_awaited_once_with(["old-t1"], "gmail_new_message", "wf-1", "user-1")

    def _schedule_trigger_config(self) -> MagicMock:
        from datetime import datetime

        from app.models.workflow_models import TriggerType

        trigger_config = MagicMock()
        trigger_config.type = TriggerType.SCHEDULE
        trigger_config.trigger_name = None
        trigger_config.cron_expression = "0 8 * * *"
        trigger_config.timezone = None
        trigger_config.next_run = datetime(2026, 8, 25, 8, 0, tzinfo=UTC)
        trigger_config.model_dump.return_value = {"type": "schedule"}
        return trigger_config

    @pytest.mark.asyncio
    @patch("app.services.user_service.get_user_by_id")
    @patch(f"{MODULE}.workflow_scheduler")
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.ensure_trigger_config_object")
    async def test_reset_stamps_timezone_and_recomputes_next_run(
        self,
        mock_ensure: MagicMock,
        mock_repo: MagicMock,
        mock_scheduler: MagicMock,
        mock_get_user: MagicMock,
    ) -> None:
        """Schedule definitions carry no timezone; reset must stamp the profile timezone and recompute next_run from the cron."""
        existing = _existing_wf(key="sched_wf", composio_trigger_ids=None, trigger_name=None)
        existing.activated = False
        mock_repo.get_system_workflow_for_user = AsyncMock(return_value=existing)
        mock_repo.reset_system_workflow = AsyncMock()
        mock_get_user.return_value = UserDocument(email="user@example.com", timezone="Asia/Kolkata")
        mock_scheduler.schedule_workflow_execution = AsyncMock(return_value=True)

        trigger_config = self._schedule_trigger_config()
        mock_ensure.return_value = trigger_config

        factory = MagicMock(return_value=_make_workflow_request())

        with patch.dict(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {"sched_wf": factory}):
            from app.services.system_workflows.provisioner import (
                reset_system_workflow_to_default,
            )

            result = await reset_system_workflow_to_default("wf-1", "user-1")

        assert result is True
        assert trigger_config.timezone == "Asia/Kolkata"
        mock_get_user.assert_awaited_once_with("user-1")
        trigger_config.update_next_run.assert_called_once_with(user_timezone="Asia/Kolkata")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "profile",
        [
            UserDocument(
                email="user@example.com",
            ),
            UserDocument(email="user@example.com", timezone="   "),
        ],
    )
    @patch("app.services.user_service.get_user_by_id")
    @patch(f"{MODULE}.workflow_scheduler")
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.ensure_trigger_config_object")
    async def test_reset_timezone_falls_back_to_utc(
        self,
        mock_ensure: MagicMock,
        mock_repo: MagicMock,
        mock_scheduler: MagicMock,
        mock_get_user: MagicMock,
        profile: UserDocument,
    ) -> None:
        """A profile with a blank/missing timezone falls back to exactly UTC."""
        existing = _existing_wf(key="sched_wf", composio_trigger_ids=None, trigger_name=None)
        existing.activated = False
        mock_repo.get_system_workflow_for_user = AsyncMock(return_value=existing)
        mock_repo.reset_system_workflow = AsyncMock()
        mock_get_user.return_value = profile
        mock_scheduler.schedule_workflow_execution = AsyncMock(return_value=True)

        trigger_config = self._schedule_trigger_config()
        mock_ensure.return_value = trigger_config

        factory = MagicMock(return_value=_make_workflow_request())

        with patch.dict(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {"sched_wf": factory}):
            from app.services.system_workflows.provisioner import (
                reset_system_workflow_to_default,
            )

            result = await reset_system_workflow_to_default("wf-1", "user-1")

        assert result is True
        assert trigger_config.timezone == "UTC"
        trigger_config.update_next_run.assert_called_once_with(user_timezone="UTC")

    @pytest.mark.asyncio
    @patch("app.services.user_service.get_user_by_id")
    @patch(f"{MODULE}.workflow_scheduler")
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.ensure_trigger_config_object")
    async def test_reset_rearms_activated_schedule_workflow(
        self,
        mock_ensure: MagicMock,
        mock_repo: MagicMock,
        mock_scheduler: MagicMock,
        mock_get_user: MagicMock,
    ) -> None:
        """An activated workflow whose reset yields a schedule trigger must get a queued fire, or it sits with no future run."""
        existing = _existing_wf(key="sched_wf", composio_trigger_ids=None, trigger_name=None)
        existing.activated = True
        mock_repo.get_system_workflow_for_user = AsyncMock(return_value=existing)
        mock_repo.reset_system_workflow = AsyncMock()
        mock_get_user.return_value = UserDocument(email="user@example.com", timezone="UTC")
        mock_scheduler.schedule_workflow_execution = AsyncMock(return_value=True)

        trigger_config = self._schedule_trigger_config()
        mock_ensure.return_value = trigger_config

        factory = MagicMock(return_value=_make_workflow_request())

        with patch.dict(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {"sched_wf": factory}):
            from app.services.system_workflows.provisioner import (
                reset_system_workflow_to_default,
            )

            result = await reset_system_workflow_to_default("wf-1", "user-1")

        assert result is True
        mock_scheduler.schedule_workflow_execution.assert_awaited_once_with(
            "wf-1",
            trigger_config.next_run,
            repeat="0 8 * * *",
        )

    @pytest.mark.asyncio
    @patch("app.services.user_service.get_user_by_id")
    @patch(f"{MODULE}.workflow_scheduler")
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.ensure_trigger_config_object")
    async def test_reset_reports_failure_when_rearm_fails(
        self,
        mock_ensure: MagicMock,
        mock_repo: MagicMock,
        mock_scheduler: MagicMock,
        mock_get_user: MagicMock,
        _patch_log: MagicMock,
    ) -> None:
        """A reset whose re-arm could not queue a fire must not report success — the workflow would look reset but never run."""
        existing = _existing_wf(key="sched_wf", composio_trigger_ids=None, trigger_name=None)
        existing.activated = True
        mock_repo.get_system_workflow_for_user = AsyncMock(return_value=existing)
        mock_repo.reset_system_workflow = AsyncMock()
        mock_get_user.return_value = UserDocument(email="user@example.com", timezone="UTC")
        mock_scheduler.schedule_workflow_execution = AsyncMock(return_value=False)

        trigger_config = self._schedule_trigger_config()
        mock_ensure.return_value = trigger_config

        factory = MagicMock(return_value=_make_workflow_request())

        with patch.dict(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {"sched_wf": factory}):
            result = await reset_system_workflow_to_default("wf-1", "user-1")

        assert result is False
        _patch_log.error.assert_called_once_with(
            f"{LogTag.WORKFLOW} Reset applied but re-arming the schedule failed",
            workflow_id="wf-1",
            user_id="user-1",
        )

    @pytest.mark.asyncio
    @patch(f"{MODULE}.install_recipe", new_callable=AsyncMock)
    @patch("app.services.user_service.get_user_by_id")
    @patch(f"{MODULE}.workflow_scheduler")
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.ensure_trigger_config_object")
    async def test_a_failed_recipe_install_still_leaves_the_reset_schedule_armed(
        self,
        mock_ensure: MagicMock,
        mock_repo: MagicMock,
        mock_scheduler: MagicMock,
        mock_get_user: MagicMock,
        install: AsyncMock,
    ) -> None:
        """The recipe is only a shortcut: its failure surfaces, but the reset workflow still has its next fire queued."""
        existing = _existing_wf(key="sched_wf", composio_trigger_ids=None, trigger_name=None)
        existing.activated = True
        mock_repo.get_system_workflow_for_user = AsyncMock(return_value=existing)
        mock_repo.reset_system_workflow = AsyncMock()
        mock_get_user.return_value = UserDocument(email="user@example.com", timezone="UTC")
        mock_scheduler.schedule_workflow_execution = AsyncMock(return_value=True)
        install.side_effect = RuntimeError("recipe store down")
        trigger_config = self._schedule_trigger_config()
        mock_ensure.return_value = trigger_config
        factory = MagicMock(return_value=_make_workflow_request())

        with patch.dict(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {"sched_wf": factory}):
            with pytest.raises(RuntimeError, match="recipe store down"):
                await reset_system_workflow_to_default("wf-1", "user-1")

        mock_scheduler.schedule_workflow_execution.assert_awaited_once_with(
            "wf-1", trigger_config.next_run, repeat="0 8 * * *"
        )

    @pytest.mark.asyncio
    @patch("app.services.user_service.get_user_by_id")
    @patch(f"{MODULE}.workflow_scheduler")
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.ensure_trigger_config_object")
    async def test_reset_does_not_arm_deactivated_schedule_workflow(
        self,
        mock_ensure: MagicMock,
        mock_repo: MagicMock,
        mock_scheduler: MagicMock,
        mock_get_user: MagicMock,
    ) -> None:
        """Reset preserves liveness: a deactivated workflow must not gain a fire."""
        existing = _existing_wf(key="sched_wf", composio_trigger_ids=None, trigger_name=None)
        existing.activated = False
        mock_repo.get_system_workflow_for_user = AsyncMock(return_value=existing)
        mock_repo.reset_system_workflow = AsyncMock()
        mock_get_user.return_value = UserDocument(email="user@example.com", timezone="UTC")
        mock_scheduler.schedule_workflow_execution = AsyncMock(return_value=True)

        trigger_config = self._schedule_trigger_config()
        mock_ensure.return_value = trigger_config

        factory = MagicMock(return_value=_make_workflow_request())

        with patch.dict(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {"sched_wf": factory}):
            from app.services.system_workflows.provisioner import (
                reset_system_workflow_to_default,
            )

            result = await reset_system_workflow_to_default("wf-1", "user-1")

        assert result is True
        mock_scheduler.schedule_workflow_execution.assert_not_awaited()


class TestReregisterIntegrationTriggers:
    """The extracted helper that re-registers a reset's fresh integration triggers."""

    @staticmethod
    def _integration_config(trigger_name: str | None = "gmail_new_message") -> MagicMock:
        from app.models.workflow_models import TriggerType

        cfg = MagicMock()
        cfg.type = TriggerType.INTEGRATION
        cfg.trigger_name = trigger_name
        return cfg

    @pytest.mark.asyncio
    @patch(f"{MODULE}.TriggerService")
    async def test_registers_with_exact_arguments(self, mock_trigger_svc: MagicMock) -> None:
        mock_trigger_svc.register_triggers = AsyncMock(return_value=["new-t1"])
        cfg = self._integration_config()

        from app.services.system_workflows.provisioner import (
            _reregister_triggers_for_reset,
        )

        result = await _reregister_triggers_for_reset(cfg, "wf-1", "user-1")

        assert result == ["new-t1"]
        mock_trigger_svc.register_triggers.assert_awaited_once_with(
            user_id="user-1",
            owner_id="wf-1",
            trigger_name="gmail_new_message",
            trigger_config=cfg,
        )

    @pytest.mark.asyncio
    @patch(f"{MODULE}.TriggerService")
    async def test_non_integration_returns_empty_without_registering(
        self, mock_trigger_svc: MagicMock
    ) -> None:
        mock_trigger_svc.register_triggers = AsyncMock()
        # INTEGRATION type but no trigger_name — the `and` in the guard means this
        # is NOT a registerable integration, so it must short-circuit to [].
        cfg = self._integration_config(trigger_name=None)

        from app.services.system_workflows.provisioner import (
            _reregister_triggers_for_reset,
        )

        result = await _reregister_triggers_for_reset(cfg, "wf-1", "user-1")

        assert result == []
        mock_trigger_svc.register_triggers.assert_not_awaited()

    @pytest.mark.asyncio
    @patch(f"{MODULE}.TriggerService")
    async def test_registration_error_aborts_with_none_and_logs(
        self, mock_trigger_svc: MagicMock, _patch_log: MagicMock
    ) -> None:
        mock_trigger_svc.register_triggers = AsyncMock(side_effect=RuntimeError("boom"))
        cfg = self._integration_config()

        from app.services.system_workflows.provisioner import (
            _reregister_triggers_for_reset,
        )

        result = await _reregister_triggers_for_reset(cfg, "wf-1", "user-1")

        assert result is None
        _patch_log.error.assert_called_once_with(
            "[WORKFLOW] Failed to re-register triggers, aborting reset of",
            workflow_id="wf-1",
            error="boom",
            error_type="RuntimeError",
            user_id="user-1",
        )

    @pytest.mark.asyncio
    @patch(f"{MODULE}.TriggerService")
    async def test_empty_registration_aborts_with_none_and_logs(
        self, mock_trigger_svc: MagicMock, _patch_log: MagicMock
    ) -> None:
        mock_trigger_svc.register_triggers = AsyncMock(return_value=[])
        cfg = self._integration_config()

        from app.services.system_workflows.provisioner import (
            _reregister_triggers_for_reset,
        )

        result = await _reregister_triggers_for_reset(cfg, "wf-1", "user-1")

        assert result is None
        _patch_log.error.assert_called_once_with(
            "[WORKFLOW] New trigger registration returned an empty result, aborting reset "
            "to avoid leaving the workflow without triggers",
            workflow_id="wf-1",
            user_id="user-1",
        )


class TestUnregisterOldTriggers:
    """The extracted best-effort teardown of a reset's pre-existing triggers."""

    @pytest.mark.asyncio
    @patch(f"{MODULE}.TriggerService")
    async def test_unregisters_with_exact_arguments(self, mock_trigger_svc: MagicMock) -> None:
        mock_trigger_svc.unregister_triggers = AsyncMock()

        from app.services.system_workflows.provisioner import (
            _unregister_old_triggers_for_reset,
        )

        await _unregister_old_triggers_for_reset(["old-1"], "gmail_new_message", "wf-1", "user-1")

        mock_trigger_svc.unregister_triggers.assert_awaited_once_with(
            user_id="user-1",
            trigger_name="gmail_new_message",
            trigger_ids=["old-1"],
            workflow_id="wf-1",
        )

    @pytest.mark.asyncio
    @patch(f"{MODULE}.TriggerService")
    async def test_skips_when_no_old_triggers(self, mock_trigger_svc: MagicMock) -> None:
        mock_trigger_svc.unregister_triggers = AsyncMock()

        from app.services.system_workflows.provisioner import (
            _unregister_old_triggers_for_reset,
        )

        # No old ids but a trigger_name — the `and` guard means nothing to tear down.
        await _unregister_old_triggers_for_reset([], "gmail_new_message", "wf-1", "user-1")

        mock_trigger_svc.unregister_triggers.assert_not_awaited()

    @pytest.mark.asyncio
    @patch(f"{MODULE}.TriggerService")
    async def test_unregister_error_is_nonfatal_and_logged(
        self, mock_trigger_svc: MagicMock, _patch_log: MagicMock
    ) -> None:
        mock_trigger_svc.unregister_triggers = AsyncMock(side_effect=RuntimeError("nope"))

        from app.services.system_workflows.provisioner import (
            _unregister_old_triggers_for_reset,
        )

        # Must NOT raise — teardown failure is best-effort.
        await _unregister_old_triggers_for_reset(["old-1"], "gmail_new_message", "wf-1", "user-1")

        _patch_log.warning.assert_called_once_with(
            "[WORKFLOW] Failed to unregister old triggers during reset of (non-fatal)",
            workflow_id="wf-1",
            error="nope",
            error_type="RuntimeError",
            user_id="user-1",
        )


class TestResetDefinitionAssembly:
    """The definition re-applied on reset falls back correctly on empty fields."""

    @pytest.mark.asyncio
    @patch(f"{MODULE}.workflow_repository")
    @patch(f"{MODULE}.TriggerService")
    @patch(f"{MODULE}.ensure_trigger_config_object")
    async def test_empty_description_falls_back_to_empty_string(
        self,
        mock_ensure: MagicMock,
        mock_trigger_svc: MagicMock,
        mock_repo: MagicMock,
    ) -> None:
        mock_repo.get_system_workflow_for_user = AsyncMock(
            return_value=_existing_wf(composio_trigger_ids=["old-t1"])
        )
        mock_repo.reset_system_workflow = AsyncMock()

        from app.models.workflow_models import TriggerType

        trigger_config = MagicMock()
        trigger_config.type = TriggerType.INTEGRATION
        trigger_config.trigger_name = "gmail_new_message"
        mock_ensure.return_value = trigger_config

        mock_trigger_svc.register_triggers = AsyncMock(return_value=["new-t1"])
        mock_trigger_svc.unregister_triggers = AsyncMock()

        req = _make_workflow_request(description="")
        req.steps = []
        factory = MagicMock(return_value=req)

        with patch.dict(f"{MODULE}.SYSTEM_WORKFLOW_REGISTRY", {"gmail_digest": factory}):
            from app.services.system_workflows.provisioner import (
                reset_system_workflow_to_default,
            )

            result = await reset_system_workflow_to_default("wf-1", "user-1")

        assert result is True
        definition = mock_repo.reset_system_workflow.await_args.args[1]
        assert definition.description == ""
        assert definition.steps == []


class TestActivationForPayingUsers:
    """A Pro user's freshly provisioned system workflow is switched on at once; a free user's waits for Pro."""

    @patch(f"{MODULE}.WorkflowService")
    @patch(
        "app.decorators.entitlements.payment_service.get_user_subscription_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.decorators.entitlements.payment_service.get_cached_plan_type",
        new_callable=AsyncMock,
    )
    async def test_a_user_who_just_paid_is_activated_off_the_row_not_the_stale_cache(
        self, cached_plan: AsyncMock, fresh_status: AsyncMock, mock_service: MagicMock
    ) -> None:
        """Provisioning runs minutes after payment, exactly when the five-minute plan cache still says FREE; reading only the cache left the workflow dormant forever."""
        from app.services.system_workflows.provisioner import _switch_on_or_wait_for_pro

        cached_plan.return_value = PlanType.FREE
        fresh_status.return_value = MagicMock(plan_type=PlanType.PRO)
        mock_service.activate_workflow = AsyncMock()

        with patch("app.decorators.entitlements.invalidate_plan_cache", new_callable=AsyncMock):
            await _switch_on_or_wait_for_pro(_created("wf-9", activated=False), "user-1")

        mock_service.activate_workflow.assert_awaited_once_with("wf-9", "user-1")

    @patch(f"{MODULE}.WorkflowService")
    @patch(f"{MODULE}.is_paid", new_callable=AsyncMock)
    async def test_a_pro_user_gets_the_workflow_activated(
        self, is_active: AsyncMock, mock_service: MagicMock
    ) -> None:
        from app.services.system_workflows.provisioner import _switch_on_or_wait_for_pro

        is_active.return_value = True
        mock_service.activate_workflow = AsyncMock()

        await _switch_on_or_wait_for_pro(_created("wf-9", activated=False), "user-1")

        is_active.assert_awaited_once_with("user-1")
        mock_service.activate_workflow.assert_awaited_once_with("wf-9", "user-1")

    @pytest.mark.regression
    @patch(f"{MODULE}.WorkflowService")
    @patch(f"{MODULE}.is_paid", new_callable=AsyncMock, return_value=True)
    async def test_a_pro_users_workflow_created_switched_on_is_not_activated_again(
        self, _is_paid: AsyncMock, mock_service: MagicMock
    ) -> None:
        """Sentry GAIA-BACKEND-48X: the second activation re-armed the same occurrence and re-registered its triggers."""
        mock_service.activate_workflow = AsyncMock()

        await _switch_on_or_wait_for_pro(_created("wf-9", activated=True), "user-1")

        mock_service.activate_workflow.assert_not_awaited()

    @patch(f"{MODULE}.WorkflowService")
    @patch(f"{MODULE}.is_paid", new_callable=AsyncMock)
    async def test_a_free_users_waits_for_pro_as_a_lapsed_subscription(
        self, is_active: AsyncMock, mock_service: MagicMock
    ) -> None:
        """Left off with no reason, the restore on upgrade never switched it on."""
        from app.services.system_workflows.provisioner import _switch_on_or_wait_for_pro

        is_active.return_value = False
        mock_service.activate_workflow = AsyncMock()
        mock_service.deactivate_workflow = AsyncMock()

        await _switch_on_or_wait_for_pro(_created("wf-9", activated=True), "user-1")

        mock_service.activate_workflow.assert_not_awaited()
        mock_service.deactivate_workflow.assert_awaited_once_with(
            "wf-9", "user-1", reason=DeactivationReason.SUBSCRIPTION_LAPSED
        )

    @patch(f"{MODULE}.WorkflowService")
    @patch(f"{MODULE}.is_paid", new_callable=AsyncMock)
    async def test_an_activation_failure_fails_loud(
        self, is_active: AsyncMock, mock_service: MagicMock
    ) -> None:
        from app.services.system_workflows.provisioner import _switch_on_or_wait_for_pro

        is_active.return_value = True
        mock_service.activate_workflow = AsyncMock(side_effect=RuntimeError("composio down"))

        with pytest.raises(RuntimeError, match="composio down"):
            await _switch_on_or_wait_for_pro(_created("wf-9", activated=False), "user-1")

    @patch(f"{MODULE}.WorkflowService")
    @patch(f"{MODULE}.is_paid", new_callable=AsyncMock, return_value=True)
    async def test_a_workflow_gone_before_it_is_switched_on_fails_loud_naming_it(
        self, _is_paid: AsyncMock, mock_service: MagicMock
    ) -> None:
        mock_service.activate_workflow = AsyncMock(return_value=None)

        with pytest.raises(LookupError) as raised:
            await _switch_on_or_wait_for_pro(_created("wf-9", activated=False), "user-1")

        assert str(raised.value) == "System workflow wf-9 vanished right after it was created"

    @patch(f"{MODULE}.install_recipe", new_callable=AsyncMock)
    @patch(f"{MODULE}._notify_workflows_provisioned", new_callable=AsyncMock)
    @patch(f"{MODULE}._switch_on_or_wait_for_pro", new_callable=AsyncMock)
    @patch(f"{MODULE}.WorkflowService")
    @patch(f"{MODULE}.workflow_repository")
    async def test_provisioning_activates_each_created_workflow(
        self,
        mock_repo: MagicMock,
        mock_service: MagicMock,
        activate: AsyncMock,
        _notify: AsyncMock,
        install: AsyncMock,
    ) -> None:
        from app.services.system_workflows.provisioner import provision_system_workflows

        mock_repo.find_system_workflow = AsyncMock(return_value=None)
        created = MagicMock()
        created.id = "wf-created"
        mock_service.create_workflow = AsyncMock(return_value=created)
        request = MagicMock()
        request.trigger_config = TriggerConfig(type=TriggerType.MANUAL, timezone="UTC")
        with patch(
            f"{MODULE}.SYSTEM_WORKFLOWS_BY_INTEGRATION",
            {"googlecalendar": [("calendar:meeting_prep", lambda: request)]},
        ):
            await provision_system_workflows(
                "user-1", "googlecalendar", "Google Calendar", notify=False
            )

        activate.assert_awaited_once_with(created, "user-1")
        install.assert_awaited_once_with(
            "calendar:meeting_prep", "wf-created", "user-1", created.prompt, created.steps
        )


class TestTheDailyBriefFollowsQuietHours:
    """The brief is provisioned (or reset) at 08:00 local, or when quiet hours end."""

    @pytest.fixture(autouse=True)
    def _default_schedule(self):
        with patch.object(
            briefing_state_repository,
            "state_for",
            AsyncMock(side_effect=lambda uid: BriefingStateDocument(user_id=uid)),
        ):
            yield

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("quiet_hours", "cron"),
        [
            (QuietHours(enabled=True, start_hour=22, end_hour=8), "8 * * *"),
            (QuietHours(enabled=True, start_hour=0, end_hour=10), "10 * * *"),
        ],
        ids=["default", "quiet-until-10"],
    )
    async def test_provisioning_stamps_the_brief_hour_from_quiet_hours(
        self, _patch_log: MagicMock, quiet_hours: QuietHours, cron: str
    ) -> None:
        from app.services.system_workflows.provisioner import provision_briefing_workflows

        user = UserDocument(email="user@example.com", quiet_hours=quiet_hours)
        with (
            patch(f"{MODULE}.workflow_repository") as mock_repo,
            patch(f"{MODULE}.WorkflowService") as mock_service,
            patch(f"{MODULE}.user_repository") as mock_users,
            patch(
                f"{MODULE}.get_profile_timezone",
                new_callable=AsyncMock,
                return_value=MagicMock(value="Asia/Kolkata"),
            ),
            patch(f"{MODULE}._switch_on_or_wait_for_pro", new_callable=AsyncMock),
            patch(f"{MODULE}.resync_briefing_schedules", new_callable=AsyncMock) as resync,
        ):
            mock_repo.find_system_workflow = AsyncMock(return_value=None)
            mock_service.create_workflow = AsyncMock(return_value=MagicMock(id="wf-created"))
            mock_users.get = AsyncMock(return_value=user)

            await provision_briefing_workflows("user-1")

        _patch_log.set.assert_called_once_with(
            component="system_workflow_provisioner",
            operation="provision_briefing_workflows",
            user_id="user-1",
        )
        assert [call.args for call in mock_repo.find_system_workflow.await_args_list] == [
            ("user-1", DAILY_BRIEFING_WORKFLOW_KEY),
            ("user-1", WEEKLY_DIGEST_WORKFLOW_KEY),
        ]
        mock_users.get.assert_awaited_with("user-1")
        # Fitted afterwards to a briefing frequency the user may have set before the briefs existed.
        resync.assert_awaited_once_with(user)
        created = {
            call.args[0].system_workflow_key: call.args[0].trigger_config
            for call in mock_service.create_workflow.await_args_list
        }
        minute = slot_minute(user.id)
        assert created[DAILY_BRIEFING_WORKFLOW_KEY].cron_expression == f"{minute} {cron}"
        assert created[DAILY_BRIEFING_WORKFLOW_KEY].timezone == "Asia/Kolkata"
        assert created[WEEKLY_DIGEST_WORKFLOW_KEY].cron_expression == f"{minute} 17 * * 0"

    @pytest.mark.asyncio
    @patch(f"{MODULE}.get_profile_timezone", new_callable=AsyncMock)
    @patch(f"{MODULE}.user_repository")
    @patch(f"{MODULE}.workflow_scheduler")
    @patch(f"{MODULE}.workflow_repository")
    async def test_a_reset_brief_keeps_the_quiet_hours_slot(
        self,
        mock_repo: MagicMock,
        mock_scheduler: MagicMock,
        mock_users: MagicMock,
        mock_timezone: AsyncMock,
    ) -> None:
        from app.services.system_workflows.provisioner import reset_system_workflow_to_default

        existing = _existing_wf(
            key=DAILY_BRIEFING_WORKFLOW_KEY, composio_trigger_ids=None, trigger_name=None
        )
        existing.activated = False
        mock_repo.get_system_workflow_for_user = AsyncMock(return_value=existing)
        mock_repo.reset_system_workflow = AsyncMock()
        user = UserDocument(
            email="user@example.com",
            quiet_hours=QuietHours(enabled=True, start_hour=0, end_hour=10),
        )
        mock_users.get = AsyncMock(return_value=user)
        mock_timezone.return_value = MagicMock(value="UTC")

        assert await reset_system_workflow_to_default("wf-1", "user-1") is True

        definition = mock_repo.reset_system_workflow.await_args.args[1]
        assert definition.trigger_config.cron_expression == f"{slot_minute(user.id)} 10 * * *"

    @pytest.mark.asyncio
    async def test_a_user_gone_before_the_briefs_are_fitted_fails_loud_naming_them(
        self, _patch_log: MagicMock
    ) -> None:
        from app.services.system_workflows.provisioner import provision_briefing_workflows

        with (
            patch(f"{MODULE}._provision_entries", AsyncMock(return_value=["wf-created"])),
            patch(f"{MODULE}.user_repository") as mock_users,
            patch(f"{MODULE}.resync_briefing_schedules", new_callable=AsyncMock) as resync,
        ):
            mock_users.get = AsyncMock(return_value=None)
            with pytest.raises(LookupError) as raised:
                await provision_briefing_workflows("user-404")

        assert str(raised.value) == "Cannot fit the briefs to unknown user user-404"
        resync.assert_not_awaited()

    @pytest.mark.asyncio
    @patch(f"{MODULE}.get_profile_timezone", new_callable=AsyncMock)
    @patch(f"{MODULE}.user_repository")
    async def test_scheduling_the_brief_for_an_unknown_user_names_that_user(
        self, mock_users: MagicMock, mock_timezone: AsyncMock
    ) -> None:
        from app.services.system_workflows.provisioner import _stamp_user_schedule

        mock_users.get = AsyncMock(return_value=None)
        mock_timezone.return_value = MagicMock(value="UTC")
        trigger = TriggerConfig(type=TriggerType.SCHEDULE, cron_expression="0 8 * * *")

        with pytest.raises(LookupError, match="unknown user user-404"):
            await _stamp_user_schedule(DAILY_BRIEFING_WORKFLOW_KEY, trigger, "user-404")

        mock_users.get.assert_awaited_once_with("user-404")
