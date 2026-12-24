"""Unit tests for TriggerConfig scheduling math — the workflow next-run truth.

This is the model-level computation behind the reported bug ("daily at 9 AM" ran
in UTC). It composes Timezone.parse + cron_utils.get_next_run_time, both covered
in test_timezone.py / test_cron_utils.py; here we assert the composition.
"""

from datetime import UTC, datetime
import re

from pydantic import ValidationError
import pytest

from app.constants.notifications import NotificationChannel
from app.constants.workflows import WorkflowDelivery
from app.models.workflow_models import (
    DraftedWorkflow,
    GeneratedPromptOutput,
    PlaybookDiscard,
    PublicWorkflowRow,
    PublicWorkflowStep,
    TriggerConfig,
    TriggerType,
    Workflow,
    WorkflowDocument,
    WorkflowStep,
    WorkflowUpdate,
    new_workflow_id,
    public_workflow_steps,
)
from tests.helpers import present

BASE = datetime(2025, 1, 1, 0, 0, tzinfo=UTC)  # midnight UTC


def _schedule(cron: str = "0 9 * * *", tz: str | None = None) -> TriggerConfig:
    return TriggerConfig(type=TriggerType.SCHEDULE, cron_expression=cron, timezone=tz)


class TestTriggerConfigCalculateNextRun:
    def test_daily_9am_in_kolkata_is_0330_utc(self) -> None:
        # The bug: this must NOT be 09:00 UTC.
        result = _schedule(tz="Asia/Kolkata").calculate_next_run(base_time=BASE)
        assert result == datetime(2025, 1, 1, 3, 30, tzinfo=UTC)

    def test_offset_zone_matches_iana(self) -> None:
        by_name = _schedule(tz="Asia/Kolkata").calculate_next_run(base_time=BASE)
        by_offset = _schedule(tz="+05:30").calculate_next_run(base_time=BASE)
        assert by_name == by_offset

    def test_user_timezone_param_overrides_stored(self) -> None:
        # activate/create pass an explicit user_timezone; it wins over stored.
        tc = _schedule(tz="UTC")
        result = tc.calculate_next_run(base_time=BASE, user_timezone="Asia/Kolkata")
        assert result == datetime(2025, 1, 1, 3, 30, tzinfo=UTC)

    def test_stored_timezone_used_when_no_param(self) -> None:
        result = present(_schedule(tz="Asia/Kolkata").calculate_next_run(base_time=BASE))
        assert (result.hour, result.minute) == (3, 30)

    def test_none_timezone_computes_in_utc(self) -> None:
        result = _schedule(tz=None).calculate_next_run(base_time=BASE)
        assert result == datetime(2025, 1, 1, 9, 0, tzinfo=UTC)

    def test_default_timezone_is_none_sentinel(self) -> None:
        # Default changed from "UTC" to None so create/update can distinguish a
        # user-chosen zone from an unset one. Omit timezone to exercise the model
        # default (not _schedule(), which passes timezone=None explicitly).
        assert TriggerConfig(type=TriggerType.SCHEDULE).timezone is None

    def test_non_schedule_trigger_returns_none(self) -> None:
        assert TriggerConfig(type=TriggerType.MANUAL).calculate_next_run(base_time=BASE) is None

    def test_no_cron_returns_none(self) -> None:
        assert TriggerConfig(type=TriggerType.SCHEDULE).calculate_next_run(base_time=BASE) is None

    def test_result_is_utc(self) -> None:
        result = _schedule(tz="America/New_York").calculate_next_run(base_time=BASE)
        assert present(result).tzinfo == UTC


class TestTriggerConfigUnknownTimezone:
    def test_an_unknown_zone_names_itself_in_the_error(self) -> None:
        with pytest.raises(ValueError, match="unknown timezone 'Mars/Olympus'"):
            _schedule().calculate_next_run(base_time=BASE, user_timezone="Mars/Olympus")


class TestTriggerConfigUpdateNextRun:
    def test_sets_next_run_and_reports_change(self) -> None:
        tc = _schedule(tz="Asia/Kolkata")
        assert tc.next_run is None
        changed = tc.update_next_run(base_time=BASE)
        assert changed is True
        assert tc.next_run == datetime(2025, 1, 1, 3, 30, tzinfo=UTC)

    def test_no_change_reported_when_value_stable(self) -> None:
        tc = _schedule(tz="Asia/Kolkata")
        tc.update_next_run(base_time=BASE)
        # Same base + zone => same next_run => no change on the second call.
        assert tc.update_next_run(base_time=BASE) is False


def _stored_workflow(last_playbook_discard: PlaybookDiscard | None = None) -> WorkflowDocument:
    return WorkflowDocument(
        delivery=WorkflowDelivery.NOW,
        id="wf_1",
        user_id="u_1",
        title="Daily agenda",
        steps=[],
        trigger_config=TriggerConfig(type=TriggerType.MANUAL),
        last_playbook_discard=last_playbook_discard,
    )


class TestThePlaybookDiscardAWorkflowRemembers:
    """The discard record is the only durable answer to "where did my shortcut go" — the worker's warning line ages out of log retention first."""

    DISCARD = PlaybookDiscard(
        playbook_id="pb_1",
        revision=3,
        reason="suspect_streak_exhausted",
        at=datetime(2025, 6, 1, 12, 0, tzinfo=UTC),
        details={"suspect_streak": "3"},
    )

    def test_it_survives_the_round_trip_through_a_stored_workflow(self) -> None:
        stored = _stored_workflow(last_playbook_discard=self.DISCARD)

        restored = WorkflowDocument.model_validate(stored.model_dump())

        assert restored.last_playbook_discard == self.DISCARD

    def test_a_workflow_that_never_lost_one_says_nothing(self) -> None:
        assert _stored_workflow().last_playbook_discard is None

    def test_the_update_carries_it_as_a_set_field(self) -> None:
        """The update carries only the fields the caller actually set, so a discard written elsewhere never reaches the stored row."""
        update = WorkflowUpdate(last_playbook_discard=self.DISCARD)

        assert update.model_dump(exclude_unset=True) == {
            "last_playbook_discard": self.DISCARD.model_dump()
        }


class TestPublicWorkflowSteps:
    def _row(self, *steps: WorkflowStep) -> PublicWorkflowRow:
        return PublicWorkflowRow(
            id="wf_1",
            user_id="u_1",
            title="Daily agenda",
            steps=list(steps),
            trigger_config=TriggerConfig(type=TriggerType.MANUAL),
            delivery=WorkflowDelivery.NOW,
        )

    def test_a_categorised_step_keeps_its_category(self) -> None:
        row = self._row(
            WorkflowStep(id="s1", title="Fetch mail", category="gmail", description="Read inbox")
        )

        assert public_workflow_steps(row) == [
            PublicWorkflowStep(
                id="s1", title="Fetch mail", description="Read inbox", category="gmail"
            )
        ]

    def test_an_uncategorised_step_reads_as_general(self) -> None:
        row = self._row(WorkflowStep(id="s1", title="Summarise", category="", description="Digest"))

        assert public_workflow_steps(row) == [
            PublicWorkflowStep(id="s1", title="Summarise", description="Digest", category="general")
        ]


def _workflow(trigger: TriggerConfig, **fields: object) -> Workflow:
    return Workflow.model_validate(
        {
            "user_id": "u1",
            "title": "Digest",
            "steps": [],
            "trigger_config": trigger,
            "delivery": WorkflowDelivery.NOW,
            **fields,
        }
    )


class TestWorkflowSchedule:
    NEXT = datetime(2026, 10, 9, 9, 0, tzinfo=UTC)

    def _cron_trigger(self) -> TriggerConfig:
        return TriggerConfig(
            type=TriggerType.SCHEDULE, cron_expression="0 9 * * *", next_run=self.NEXT
        )

    def test_the_schedule_is_read_from_the_trigger(self) -> None:
        workflow = _workflow(self._cron_trigger())

        assert (workflow.due_at, workflow.recurrence) == (self.NEXT, "0 9 * * *")

    def test_an_edited_trigger_moves_the_schedule_with_it(self) -> None:
        workflow = _workflow(self._cron_trigger())
        workflow.trigger_config.cron_expression = "0 7 * * *"

        assert workflow.recurrence == "0 7 * * *"

    def test_a_non_schedule_trigger_has_no_recurrence(self) -> None:
        workflow = _workflow(TriggerConfig(type=TriggerType.MANUAL, cron_expression="0 9 * * *"))

        assert (workflow.due_at, workflow.recurrence) == (None, None)


class TestStoredWorkflowsAreStrict:
    """A shape only the old store held is converted by the transfer, never coerced on read."""

    @staticmethod
    def _stored(**fields: object) -> dict[str, object]:
        return {
            "id": "wf_stored00001",
            "user_id": "user-1",
            "title": "Morning digest",
            "prompt": "Summarise my inbox",
            "trigger_config": {"type": "manual", "enabled": True},
            "steps": [],
            "delivery": "now",
            **fields,
        }

    def test_a_null_description_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="description"):
            WorkflowDocument.model_validate(self._stored(description=None))

    def test_a_record_with_no_delivery_is_refused_whatever_its_old_flag(self) -> None:
        stored = self._stored(notify_on_completion=False)
        del stored["delivery"]
        with pytest.raises(ValidationError, match="delivery"):
            WorkflowDocument.model_validate(stored)

    def test_a_missing_prompt_stays_empty_rather_than_borrowing_the_description(self) -> None:
        stored = self._stored(description="Sum my inbox")
        del stored["prompt"]
        assert WorkflowDocument.model_validate(stored).prompt == ""

    def test_a_trigger_key_no_column_holds_is_dropped(self) -> None:
        """The editor posts draft-only keys beside the config; none of them is stored."""
        trigger = TriggerConfig.model_validate({"type": "integration", "trigger_slug": "X"})
        assert "trigger_slug" not in trigger.model_dump()


class TestWorkflowIdentityAndOwnership:
    def test_a_minted_workflow_id_is_wf_plus_twelve_hex_digits(self) -> None:
        assert re.fullmatch(r"wf_[0-9a-f]{12}", new_workflow_id())

    def test_a_workflow_is_a_system_workflow_only_when_it_has_a_definition_key(self) -> None:
        manual = TriggerConfig(type=TriggerType.MANUAL)
        assert _workflow(manual, system_workflow_key="gmail:email_intelligence").is_system_workflow
        assert not _workflow(manual).is_system_workflow


class TestStoredWorkflowStateAgreesWithTheTable:
    """The table's CHECK constraints, refused at the model with the reason named."""

    @staticmethod
    def _stored(**fields: object) -> dict[str, object]:
        return TestStoredWorkflowsAreStrict._stored(**fields)

    def test_a_deactivation_time_on_an_activated_workflow_is_refused(self) -> None:
        stored = self._stored(activated=True, deactivated_at=BASE)
        with pytest.raises(
            ValidationError,
            match=r"Value error, deactivated_at is set only while the workflow is off \[",
        ):
            WorkflowDocument.model_validate(stored)

    def test_a_deactivation_time_on_a_switched_off_workflow_is_kept(self) -> None:
        stored = self._stored(activated=False, deactivated_at=BASE)
        assert WorkflowDocument.model_validate(stored).deactivated_at == BASE

    def test_an_activated_explore_template_is_refused(self) -> None:
        stored = self._stored(is_explore=True, activated=True, user_id=None)
        with pytest.raises(
            ValidationError, match=r"Value error, an explore template is never activated \["
        ):
            WorkflowDocument.model_validate(stored)

    def test_an_ownerless_workflow_must_be_an_explore_template(self) -> None:
        with pytest.raises(
            ValidationError, match=r"Value error, only an explore template has no owner \["
        ):
            WorkflowDocument.model_validate(self._stored(user_id=None))

    def test_an_ownerless_explore_template_is_accepted(self) -> None:
        stored = self._stored(is_explore=True, activated=False, user_id=None)
        assert WorkflowDocument.model_validate(stored).user_id is None

    def test_a_repeated_step_id_is_refused(self) -> None:
        step = {"id": "step_1", "title": "Read", "description": "Read mail", "category": "gmail"}
        with pytest.raises(
            ValidationError, match=r"Value error, a workflow lists each step once, by id \["
        ):
            WorkflowDocument.model_validate(self._stored(steps=[step, step]))


class TestOnlyASentResultHasAChannel:
    def test_a_workflow_that_sends_nothing_cannot_name_a_channel(self) -> None:
        with pytest.raises(
            ValidationError, match="a delivery channel needs delivery 'now', not 'brief'"
        ):
            _workflow(
                _schedule(),
                delivery=WorkflowDelivery.BRIEF,
                delivery_channel=NotificationChannel.WHATSAPP,
            )

    def test_a_draft_that_sends_nothing_cannot_name_a_channel(self) -> None:
        with pytest.raises(
            ValidationError, match="a delivery channel needs delivery 'now', not 'silent'"
        ):
            DraftedWorkflow(
                title="Digest",
                prompt="Summarize",
                trigger_config=_schedule(),
                delivery=WorkflowDelivery.SILENT,
                delivery_channel=NotificationChannel.TELEGRAM,
            )

    def test_a_result_cannot_be_sent_by_email(self) -> None:
        with pytest.raises(
            ValidationError,
            match=r"Value error, a workflow's result cannot be sent by email; pick a chat app \[type=value_error",
        ):
            _workflow(_schedule(), delivery_channel=NotificationChannel.EMAIL)

    def test_a_result_sent_now_may_name_its_channel(self) -> None:
        workflow = _workflow(_schedule(), delivery_channel=NotificationChannel.WHATSAPP)

        assert workflow.delivery_channel is NotificationChannel.WHATSAPP


class TestAGeneratedChannelIsAChatApp:
    def test_the_generator_cannot_pick_email(self) -> None:
        with pytest.raises(ValidationError, match="cannot be sent by email"):
            GeneratedPromptOutput(
                instructions="Summarize my mail.",
                trigger_type="manual",
                delivery_channel=NotificationChannel.EMAIL,
            )

    def test_the_generator_may_pick_a_chat_app(self) -> None:
        output = GeneratedPromptOutput(
            instructions="Summarize my mail.",
            trigger_type="manual",
            delivery_channel=NotificationChannel.WHATSAPP,
        )

        assert output.delivery_channel is NotificationChannel.WHATSAPP
