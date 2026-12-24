"""workflow_utils: config extraction, the trigger diff, and the edit apply path.

The config helpers must fail loud when the key is absent; the edit helpers must
change exactly the trigger fields the draft actually changed, and no others.
"""

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.runnables.config import RunnableConfig
import pytest

from app.constants.log_tags import LogTag
from app.constants.notifications import NotificationChannel
from app.constants.trigger_gates import GateAuthor
from app.constants.waits import WaitCondition
from app.constants.workflows import WorkflowDelivery
from app.models.agent_config import AgentConfigurableView
from app.models.trigger_gate_models import AuthoredGate, GateEdit
from app.models.workflow_models import TriggerConfig, TriggerType, Workflow, WorkflowOrigin
from app.services.workflow.service import ByGaia
from app.services.workflow.subagent_output import FinalizedOutput
from app.services.workflow.workflow_utils import (
    WorkflowConfigError,
    _edited_trigger,
    _regenerated_after_prompt_edit,
    apply_workflow_edit,
    build_edit_workflow_task,
    create_drafted,
    create_workflow_directly,
    drafted_workflow,
    get_workflow_id,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.workflows import WorkflowCreated
from tests.helpers import last_await

USER_ID = "507f1f77bcf86cd799439011"
CONVERSATION_ID = "conv_workflow_request"
SERVICE = "app.services.workflow.service.WorkflowService"
UTILS = "app.services.workflow.workflow_utils"


def _draft(**overrides: object) -> FinalizedOutput:
    fields: dict[str, Any] = {
        "type": "finalized",
        "title": "Morning digest",
        "description": "A daily digest",
        "prompt": "Summarize my inbox",
        "trigger_type": "scheduled",
    }
    fields.update(overrides)
    return FinalizedOutput(**fields)


def _workflow(trigger_config: TriggerConfig, **overrides: object) -> Workflow:
    fields: dict[str, Any] = {
        "user_id": USER_ID,
        "title": "Morning digest",
        "description": "A daily digest",
        "prompt": "Summarize my inbox",
        "steps": [],
        "trigger_config": trigger_config,
        "delivery": WorkflowDelivery.NOW,
    }
    fields.update(overrides)
    return Workflow(**fields)


@pytest.mark.unit
class TestGetWorkflowId:
    def test_returns_the_configurable_workflow_id(self) -> None:
        config: RunnableConfig = {"configurable": {"workflow_id": "wf_9f674ef3558f"}}
        assert get_workflow_id(config) == "wf_9f674ef3558f"

    def test_a_config_without_a_workflow_id_says_workflow_runs_only(self) -> None:
        # The playbook tools are bound to the executor in chat runs too, so the
        # error is what the model reads when it calls one outside a workflow.
        config: RunnableConfig = {"configurable": {"user_id": "u1"}}
        with pytest.raises(WorkflowConfigError) as exc:
            get_workflow_id(config)
        assert str(exc.value) == (
            "No workflow in this run's config: this tool only works inside a workflow run."
        )

    def test_a_config_with_no_configurable_raises_the_same_error(self) -> None:
        with pytest.raises(WorkflowConfigError, match="workflow run"):
            get_workflow_id({})

    def test_an_empty_workflow_id_is_treated_as_missing(self) -> None:
        config: RunnableConfig = {"configurable": {"workflow_id": ""}}
        with pytest.raises(WorkflowConfigError, match="workflow run"):
            get_workflow_id(config)


@pytest.mark.unit
class TestEditedTrigger:
    """The assistant re-emits the FULL workflow on every edit, so this decides what actually changed."""

    def test_a_re_emitted_identical_trigger_is_not_reapplied(self) -> None:
        current = TriggerConfig(
            type=TriggerType.SCHEDULE,
            cron_expression="0 9 * * *",
            trigger_name="gmail_poll_inbox",
            timezone="Asia/Kolkata",
        )
        result = _edited_trigger(
            _draft(cron_expression="0 9 * * *", trigger_slug="gmail_poll_inbox"),
            _workflow(current),
            "UTC",
        )
        assert result == (None, False)

    def test_a_type_only_change_is_applied_with_the_users_timezone(self) -> None:
        # Slug and cron come back byte-identical; only the type moved.
        current = TriggerConfig(
            type=TriggerType.SCHEDULE, cron_expression="0 9 * * *", timezone=None
        )
        config, needs_editor = _edited_trigger(
            _draft(trigger_type="manual", cron_expression="0 9 * * *"),
            _workflow(current),
            "America/New_York",
        )
        assert needs_editor is False
        assert config is not None
        assert config.type == TriggerType.MANUAL
        # No zone was ever authored, so the asking user's zone is the fallback.
        assert config.timezone == "America/New_York"

    def test_a_cron_only_change_rebuilds_the_whole_config(self) -> None:
        current = TriggerConfig(
            type=TriggerType.SCHEDULE,
            cron_expression="0 9 * * *",
            trigger_name="gmail_poll_inbox",
            timezone="Asia/Kolkata",
        )
        config, needs_editor = _edited_trigger(
            _draft(cron_expression="0 8 * * *", trigger_slug="gmail_poll_inbox"),
            _workflow(current, activated=False),
            "UTC",
        )
        assert needs_editor is False
        assert config is not None
        assert config.type == TriggerType.SCHEDULE
        assert config.cron_expression == "0 8 * * *"
        assert config.trigger_name == "gmail_poll_inbox"
        # "Move it to 8am" means 8am where the workflow already runs.
        assert config.timezone == "Asia/Kolkata"

    def test_a_slug_only_change_on_an_integration_trigger_needs_the_editor(self) -> None:
        current = TriggerConfig(
            type=TriggerType.INTEGRATION, trigger_name="gmail_new_message", timezone="UTC"
        )
        result = _edited_trigger(
            _draft(trigger_type="integration", trigger_slug="gmail_new_labeled_email"),
            _workflow(current),
            "UTC",
        )
        # config_fields (labels, channels, repos) can't be set from here.
        assert result == (None, True)


@pytest.mark.unit
class TestRegeneratedAfterPromptEdit:
    """The update already committed, so regeneration is best-effort — the call and warning are load-bearing."""

    def _pieces(self) -> tuple[Workflow, Workflow]:
        current = TriggerConfig(type=TriggerType.SCHEDULE, cron_expression="0 9 * * *")
        return _workflow(current), _workflow(current, title="Morning digest — edited")

    async def test_regenerated_steps_replace_the_updated_workflow(self) -> None:
        workflow, updated = self._pieces()
        regenerated = _workflow(workflow.trigger_config, title="Regenerated")

        with patch(f"{SERVICE}.regenerate_workflow_steps", new_callable=AsyncMock) as mock_regen:
            mock_regen.return_value = regenerated
            result = await _regenerated_after_prompt_edit(workflow, USER_ID, updated)

        assert result is regenerated
        mock_regen.assert_awaited_once_with(
            workflow.id, USER_ID, regeneration_reason="prompt edited via assistant"
        )

    async def test_an_unsaved_workflow_regenerates_against_an_empty_id(self) -> None:
        workflow, updated = self._pieces()
        workflow = workflow.model_copy(update={"id": None})

        with patch(f"{SERVICE}.regenerate_workflow_steps", new_callable=AsyncMock) as mock_regen:
            mock_regen.return_value = None
            result = await _regenerated_after_prompt_edit(workflow, USER_ID, updated)

        mock_regen.assert_awaited_once_with(
            "", USER_ID, regeneration_reason="prompt edited via assistant"
        )
        # Nothing came back, so the committed update stands.
        assert result is updated

    async def test_a_regeneration_failure_keeps_the_update_and_is_reported(self) -> None:
        workflow, updated = self._pieces()

        with (
            patch(
                f"{SERVICE}.regenerate_workflow_steps",
                new_callable=AsyncMock,
                side_effect=RuntimeError("database down"),
            ),
            patch("app.services.workflow.workflow_utils.log.warning") as warning,
        ):
            result = await _regenerated_after_prompt_edit(workflow, USER_ID, updated)

        assert result is updated
        warning.assert_called_once_with(
            f"{LogTag.WORKFLOW} Step regeneration after edit failed for",
            id=workflow.id,
            error="database down",
            error_type="RuntimeError",
            user_id=USER_ID,
        )


@pytest.mark.unit
class TestApplyWorkflowEdit:
    async def test_a_trigger_only_edit_persists_just_the_trigger_config(self) -> None:
        current = TriggerConfig(
            type=TriggerType.SCHEDULE, cron_expression="0 9 * * *", timezone=None
        )
        workflow = _workflow(current)
        draft = _draft(cron_expression="0 8 * * *")
        writer = MagicMock()

        with patch(f"{SERVICE}.update_workflow", new_callable=AsyncMock) as mock_update:
            mock_update.return_value = workflow
            await apply_workflow_edit(
                draft=draft,
                workflow=workflow,
                user_id=USER_ID,
                writer=writer,
                run=AgentConfigurableView(conversation_id="chat-1"),
            )

        mock_update.assert_awaited_once()
        workflow_id, request, user_id = last_await(mock_update).args
        assert (workflow_id, user_id) == (workflow.id, USER_ID)
        # The default timezone reaches both the service call and the new config.
        assert last_await(mock_update).kwargs == {
            "user_timezone": "UTC",
            "by_gaia": ByGaia("chat-1"),
        }
        # exclude_unset is what keeps a trigger edit from rewriting the prompt.
        assert set(request.model_dump(exclude_unset=True)) == {"trigger_config"}
        assert request.trigger_config is not None
        assert request.trigger_config.cron_expression == "0 8 * * *"
        assert request.trigger_config.timezone == "UTC"

    async def test_an_edit_naming_a_chat_app_moves_delivery_there(self) -> None:
        workflow = _workflow(
            TriggerConfig(type=TriggerType.MANUAL), delivery=WorkflowDelivery.BRIEF
        )
        draft = _draft(trigger_type="manual", delivery_channel=NotificationChannel.TELEGRAM)

        with patch(f"{SERVICE}.update_workflow", new_callable=AsyncMock) as mock_update:
            mock_update.return_value = workflow
            await apply_workflow_edit(
                draft=draft,
                workflow=workflow,
                user_id=USER_ID,
                writer=MagicMock(),
                run=AgentConfigurableView(),
            )

        _, request, _ = last_await(mock_update).args
        assert request.model_dump(exclude_unset=True) == {
            "delivery": WorkflowDelivery.NOW,
            "delivery_channel": NotificationChannel.TELEGRAM,
        }

    async def test_an_edit_naming_no_chat_app_keeps_the_workflows_channel(self) -> None:
        workflow = _workflow(
            TriggerConfig(type=TriggerType.MANUAL), delivery_channel=NotificationChannel.TELEGRAM
        )
        draft = _draft(trigger_type="manual", title="Evening digest")

        with patch(f"{SERVICE}.update_workflow", new_callable=AsyncMock) as mock_update:
            mock_update.return_value = workflow
            await apply_workflow_edit(
                draft=draft,
                workflow=workflow,
                user_id=USER_ID,
                writer=MagicMock(),
                run=AgentConfigurableView(),
            )

        _, request, _ = last_await(mock_update).args
        assert request.model_dump(exclude_unset=True) == {"title": "Evening digest"}

    async def test_a_prompt_edit_regenerates_as_the_editing_user(self) -> None:
        """A dropped user_id would regenerate steps as nobody and fail auth checks."""
        current = TriggerConfig(type=TriggerType.SCHEDULE, cron_expression="0 9 * * *")
        workflow = _workflow(current)
        draft = _draft(prompt="Summarize my inbox and my calendar")
        writer = MagicMock()

        with (
            patch(f"{SERVICE}.update_workflow", new_callable=AsyncMock) as mock_update,
            patch(f"{SERVICE}.regenerate_workflow_steps", new_callable=AsyncMock) as mock_regen,
        ):
            mock_update.return_value = workflow
            mock_regen.return_value = None
            await apply_workflow_edit(
                draft=draft,
                workflow=workflow,
                user_id=USER_ID,
                writer=writer,
                run=AgentConfigurableView(),
            )

        mock_regen.assert_awaited_once_with(
            workflow.id, USER_ID, regeneration_reason="prompt edited via assistant"
        )

    async def test_an_applied_edit_says_the_integration_trigger_was_left_alone(self) -> None:
        """The title change lands but the trigger change silently does not; without this sentence the user believes both were applied."""
        current = TriggerConfig(type=TriggerType.INTEGRATION, trigger_name="gmail_new_message")
        workflow = _workflow(current)
        draft = _draft(
            title="Evening digest",
            trigger_type="integration",
            trigger_slug="gmail_new_labeled_email",
        )
        writer = MagicMock()

        with patch(f"{SERVICE}.update_workflow", new_callable=AsyncMock) as mock_update:
            mock_update.return_value = _workflow(current, title="Evening digest")
            result = await apply_workflow_edit(
                draft=draft,
                workflow=workflow,
                user_id=USER_ID,
                writer=writer,
                run=AgentConfigurableView(),
            )

        assert result["message"] == (
            "Workflow 'Evening digest' updated."
            " The integration trigger itself was left unchanged. Its config is set "
            "in the workflow editor in the app."
        )

    async def test_a_trigger_sent_to_the_editor_keeps_the_run_waiting_on_its_save(self) -> None:
        current = TriggerConfig(type=TriggerType.INTEGRATION, trigger_name="gmail_new_message")
        workflow = _workflow(current)
        draft = _draft(trigger_type="integration", trigger_slug="gmail_new_labeled_email")
        run = AgentConfigurableView(conversation_id="conv-1", execution_mode="interactive")

        with (
            patch(f"{SERVICE}.update_workflow", new_callable=AsyncMock),
            patch(
                "app.services.workflow.workflow_utils.wait_for_user", new_callable=AsyncMock
            ) as wait,
        ):
            await apply_workflow_edit(
                draft=draft, workflow=workflow, user_id=USER_ID, writer=MagicMock(), run=run
            )

        wait.assert_awaited_once_with(
            run, USER_ID, WaitCondition.WORKFLOW_TRIGGER_CONFIGURED, workflow.id, workflow.title
        )

    async def test_an_edit_the_agent_applies_itself_keeps_nothing_waiting(self) -> None:
        workflow = _workflow(TriggerConfig(type=TriggerType.MANUAL))
        draft = _draft(title="Renamed")
        run = AgentConfigurableView(conversation_id="conv-1", execution_mode="interactive")

        with (
            patch(f"{SERVICE}.update_workflow", new_callable=AsyncMock),
            patch(
                "app.services.workflow.workflow_utils.wait_for_user", new_callable=AsyncMock
            ) as wait,
        ):
            await apply_workflow_edit(
                draft=draft, workflow=workflow, user_id=USER_ID, writer=MagicMock(), run=run
            )

        wait.assert_not_awaited()

    async def test_an_integration_trigger_change_alone_is_sent_to_the_editor(self) -> None:
        current = TriggerConfig(type=TriggerType.INTEGRATION, trigger_name="gmail_new_message")
        workflow = _workflow(current)
        draft = _draft(trigger_type="integration", trigger_slug="gmail_new_labeled_email")
        writer = MagicMock()

        with patch(f"{SERVICE}.update_workflow", new_callable=AsyncMock) as mock_update:
            result = await apply_workflow_edit(
                draft=draft,
                workflow=workflow,
                user_id=USER_ID,
                writer=writer,
                run=AgentConfigurableView(),
            )

        mock_update.assert_not_awaited()
        writer.assert_not_called()
        assert result == {
            "success": False,
            "error": "needs_editor",
            "message": (
                "Changing an integration trigger needs its config (channels, repos, "
                "calendars, etc.), which is set in the workflow editor in the app. Ask "
                "the user to adjust the trigger there."
            ),
        }


_GMAIL = TriggerConfig(type=TriggerType.INTEGRATION, trigger_name="gmail_new_message")
_CUSTOMER = "The email is from a customer"


def _gated(gate: AuthoredGate | None = None) -> Workflow:
    workflow = _workflow(_GMAIL)
    workflow.gate = gate or AuthoredGate(condition=_CUSTOMER, author=GateAuthor.GAIA)
    return workflow


def _gmail_draft(**overrides: object) -> FinalizedOutput:
    return _draft(trigger_type="integration", trigger_slug="gmail_new_message", **overrides)


@pytest.mark.unit
class TestEditKeepsTheGate:
    @pytest.mark.parametrize("runs_only_when", [_CUSTOMER, None], ids=["re-emitted", "omitted"])
    async def test_an_edit_that_changes_only_the_prompt_keeps_the_gate(
        self, runs_only_when: str | None
    ) -> None:
        workflow = _gated()
        draft = _gmail_draft(prompt="Draft a reply in Gmail", runs_only_when=runs_only_when)

        with (
            patch(f"{SERVICE}.update_workflow", new_callable=AsyncMock) as mock_update,
            patch(f"{SERVICE}.regenerate_workflow_steps", new_callable=AsyncMock),
        ):
            mock_update.return_value = workflow
            await apply_workflow_edit(
                draft=draft,
                workflow=workflow,
                user_id=USER_ID,
                writer=MagicMock(),
                run=AgentConfigurableView(),
            )

        request = last_await(mock_update).args[1]
        assert set(request.model_dump(exclude_unset=True)) == {"prompt"}

    async def test_an_edit_that_names_a_new_condition_replaces_it_and_keeps_it_off(
        self,
    ) -> None:
        workflow = _gated(AuthoredGate(condition=_CUSTOMER, author=GateAuthor.USER, enabled=False))
        draft = _gmail_draft(runs_only_when="The email is from my boss")

        with patch(f"{SERVICE}.update_workflow", new_callable=AsyncMock) as mock_update:
            mock_update.return_value = workflow
            await apply_workflow_edit(
                draft=draft,
                workflow=workflow,
                user_id=USER_ID,
                writer=MagicMock(),
                run=AgentConfigurableView(),
            )

        request = last_await(mock_update).args[1]
        assert request.gate == GateEdit(condition="The email is from my boss", enabled=False)

    async def test_a_condition_drafted_for_a_trigger_the_editor_must_set_is_not_sent(
        self,
    ) -> None:
        """The schedule stays until the editor sets the new trigger, and a gate on a schedule is refused."""
        workflow = _workflow(TriggerConfig(type=TriggerType.SCHEDULE, cron_expression="0 9 * * *"))
        draft = _gmail_draft(title="Boss mail", runs_only_when="The email is from my boss")

        with patch(f"{SERVICE}.update_workflow", new_callable=AsyncMock) as mock_update:
            mock_update.return_value = workflow
            await apply_workflow_edit(
                draft=draft,
                workflow=workflow,
                user_id=USER_ID,
                writer=MagicMock(),
                run=AgentConfigurableView(),
            )

        request = last_await(mock_update).args[1]
        assert set(request.model_dump(exclude_unset=True)) == {"title"}

    async def test_a_condition_drafted_for_an_ungated_workflow_is_added_turned_on(
        self,
    ) -> None:
        workflow = _workflow(_GMAIL)
        draft = _gmail_draft(runs_only_when="The email is from my boss")

        with patch(f"{SERVICE}.update_workflow", new_callable=AsyncMock) as mock_update:
            mock_update.return_value = workflow
            await apply_workflow_edit(
                draft=draft,
                workflow=workflow,
                user_id=USER_ID,
                writer=MagicMock(),
                run=AgentConfigurableView(),
            )

        request = last_await(mock_update).args[1]
        assert request.gate == GateEdit(condition="The email is from my boss", enabled=True)

    async def test_a_condition_drafted_for_a_new_integration_trigger_is_not_sent(
        self,
    ) -> None:
        """The editor sets the new trigger; its condition must not land on the old one's events."""
        workflow = _gated()
        draft = _draft(
            trigger_type="integration",
            trigger_slug="slack_new_message",
            runs_only_when="The message mentions me",
        )

        with patch(f"{SERVICE}.update_workflow", new_callable=AsyncMock) as mock_update:
            mock_update.return_value = workflow
            await apply_workflow_edit(
                draft=draft,
                workflow=workflow,
                user_id=USER_ID,
                writer=MagicMock(),
                run=AgentConfigurableView(),
            )

        mock_update.assert_not_awaited()

    def test_the_assistant_is_shown_the_condition_it_must_keep(self) -> None:
        task = build_edit_workflow_task(_gated(), "reply more formally")

        assert f"- Runs only when: {_CUSTOMER}\n" in task

    def test_the_assistant_is_told_an_ungated_trigger_runs_on_every_event(self) -> None:
        task = build_edit_workflow_task(_workflow(_GMAIL), "reply more formally")

        assert (
            "- Trigger: integration (trigger: gmail_new_message)\n"
            "- Runs only when: null (every event runs)\n"
            "- Prompt:\n"
        ) in task

    def test_a_workflow_with_no_event_shows_the_assistant_no_condition(self) -> None:
        schedule = TriggerConfig(type=TriggerType.SCHEDULE, cron_expression="0 9 * * *")
        lines = build_edit_workflow_task(_workflow(schedule), "run it at ten").splitlines()

        assert lines[lines.index("- Prompt:") - 1].startswith("- Trigger: schedule ")


@pytest.mark.unit
class TestCreateWorkflowDirectly:
    async def test_the_card_description_is_not_the_execution_prompt(self) -> None:
        """Writing the prompt into both put the whole numbered instruction blob on every card."""
        draft = _draft(
            description="Priority-ordered digest of my unread Gmail",
            prompt=(
                "1. Use Gmail to fetch all unread emails\n"
                "2. Group them by how much they need my attention\n\n"
                "Expected output: a digest I can scan quickly."
            ),
            cron_expression="0 9 * * *",
        )
        writer = MagicMock()

        with patch(f"{SERVICE}.create_workflow", new_callable=AsyncMock) as mock_create:
            mock_create.return_value = _workflow(
                TriggerConfig(type=TriggerType.SCHEDULE, cron_expression="0 9 * * *")
            )
            await create_workflow_directly(
                draft=draft,
                user_id=USER_ID,
                writer=writer,
                delivery=WorkflowDelivery.NOW,
                source_conversation_id=CONVERSATION_ID,
            )

        request = last_await(mock_create).kwargs["request"]
        assert request.description == "Priority-ordered digest of my unread Gmail"
        assert request.prompt == draft.prompt
        assert request.description != request.prompt

    async def test_a_draft_with_no_description_falls_back_to_the_title(self) -> None:
        draft = _draft(description="", prompt="Summarize my inbox")
        writer = MagicMock()

        with patch(f"{SERVICE}.create_workflow", new_callable=AsyncMock) as mock_create:
            mock_create.return_value = _workflow(TriggerConfig(type=TriggerType.MANUAL))
            await create_workflow_directly(
                draft=draft,
                user_id=USER_ID,
                writer=writer,
                delivery=WorkflowDelivery.NOW,
                source_conversation_id=CONVERSATION_ID,
            )

        request = last_await(mock_create).kwargs["request"]
        assert request.description == "Morning digest"
        assert request.prompt == "Summarize my inbox"

    async def test_a_draft_with_no_prompt_falls_back_to_the_description(self) -> None:
        """The description beats the title; only a draft missing both lands on the title."""
        draft = _draft(description="Summarize my unread Gmail", prompt="")
        writer = MagicMock()

        with patch(f"{SERVICE}.create_workflow", new_callable=AsyncMock) as mock_create:
            mock_create.return_value = _workflow(TriggerConfig(type=TriggerType.MANUAL))
            await create_workflow_directly(
                draft=draft,
                user_id=USER_ID,
                writer=writer,
                delivery=WorkflowDelivery.NOW,
                source_conversation_id=CONVERSATION_ID,
            )

        request = last_await(mock_create).kwargs["request"]
        assert request.prompt == "Summarize my unread Gmail"
        assert request.description == "Summarize my unread Gmail"

    async def test_the_agents_delivery_choice_is_saved(self) -> None:
        draft = _draft()
        workflow = _workflow(
            TriggerConfig(type=TriggerType.MANUAL),
            id="wf_1",
            delivery=WorkflowDelivery.BRIEF,
        )

        with patch(f"{SERVICE}.create_workflow", new_callable=AsyncMock) as mock_create:
            mock_create.return_value = workflow
            await create_workflow_directly(
                draft=draft,
                user_id=USER_ID,
                writer=MagicMock(),
                delivery=WorkflowDelivery.BRIEF,
                source_conversation_id=CONVERSATION_ID,
            )

        assert last_await(mock_create).kwargs["request"].delivery is WorkflowDelivery.BRIEF

    def test_a_chat_app_named_for_results_is_the_workflows_delivery(self) -> None:
        """Prod 2026-12-10: "tell me ... in the notification of whatsapp" lived in a brief workflow's prompt."""
        drafted = drafted_workflow(
            _draft(delivery_channel=NotificationChannel.WHATSAPP), WorkflowDelivery.BRIEF, "UTC"
        )

        assert (drafted.delivery, drafted.delivery_channel) == (
            WorkflowDelivery.NOW,
            NotificationChannel.WHATSAPP,
        )

    def test_no_named_chat_app_keeps_the_agents_delivery(self) -> None:
        drafted = drafted_workflow(_draft(), WorkflowDelivery.BRIEF, "UTC")

        assert (drafted.delivery, drafted.delivery_channel) == (WorkflowDelivery.BRIEF, None)

    async def test_the_workflow_is_filed_as_the_chat_agents_from_its_conversation(self) -> None:
        with patch(f"{SERVICE}.create_workflow", new_callable=AsyncMock) as mock_create:
            mock_create.return_value = _workflow(TriggerConfig(type=TriggerType.MANUAL))
            await create_workflow_directly(
                draft=_draft(),
                user_id=USER_ID,
                writer=MagicMock(),
                delivery=WorkflowDelivery.NOW,
                source_conversation_id=CONVERSATION_ID,
            )

        created = last_await(mock_create).kwargs
        assert created["source_conversation_id"] == CONVERSATION_ID
        assert created["created_via"] is WorkflowOrigin.CHAT_AGENT

    async def test_it_is_created_for_the_user_on_their_clock(self) -> None:
        with patch(f"{SERVICE}.create_workflow", new_callable=AsyncMock) as mock_create:
            mock_create.return_value = _workflow(TriggerConfig(type=TriggerType.MANUAL))
            await create_workflow_directly(
                draft=_draft(cron_expression="0 9 * * *"),
                user_id=USER_ID,
                writer=MagicMock(),
                delivery=WorkflowDelivery.NOW,
                user_timezone="Asia/Kolkata",
                source_conversation_id=None,
            )

        kwargs = last_await(mock_create).kwargs
        assert kwargs["user_id"] == USER_ID
        assert kwargs["user_timezone"] == "Asia/Kolkata"
        assert kwargs["request"].trigger_config.timezone == "Asia/Kolkata"


@pytest.mark.unit
class TestCreateDrafted:
    """The one creator behind both a direct create and an approved draft."""

    async def test_the_workflow_is_created_for_the_user_with_its_steps_planned_now(self) -> None:
        drafted = drafted_workflow(
            _draft(cron_expression="0 9 * * *"), WorkflowDelivery.NOW, "Asia/Kolkata"
        )

        with (
            patch(f"{SERVICE}.create_workflow", new_callable=AsyncMock) as mock_create,
            patch(f"{UTILS}.capture") as capture,
        ):
            mock_create.return_value = _workflow(
                TriggerConfig(type=TriggerType.SCHEDULE, cron_expression="0 9 * * *"), id="wf_1"
            )
            result = await create_drafted(
                drafted,
                USER_ID,
                MagicMock(),
                "Asia/Kolkata",
                source_conversation_id=CONVERSATION_ID,
            )

        kwargs = last_await(mock_create).kwargs
        assert kwargs["user_id"] == USER_ID
        assert kwargs["user_timezone"] == "Asia/Kolkata"
        assert kwargs["request"].generate_immediately is True
        assert kwargs["created_via"] is WorkflowOrigin.CHAT_AGENT
        assert kwargs["source_conversation_id"] == CONVERSATION_ID
        assert result["data"] == {"status": "created", "workflow_id": "wf_1"}
        assert "Morning digest" in result["message"]
        capture.assert_called_once_with(
            UserId(USER_ID),
            WorkflowCreated(origin="chat_agent", trigger_type="schedule", delivery="now"),
        )

    async def test_a_workflow_that_fails_to_save_is_not_counted(self) -> None:
        drafted = drafted_workflow(_draft(), WorkflowDelivery.NOW, "UTC")

        with (
            patch(f"{SERVICE}.create_workflow", AsyncMock(side_effect=RuntimeError("db down"))),
            patch(f"{UTILS}.capture") as capture,
            pytest.raises(RuntimeError, match="db down"),
        ):
            await create_drafted(drafted, USER_ID, MagicMock(), "UTC", source_conversation_id=None)

        capture.assert_not_called()
