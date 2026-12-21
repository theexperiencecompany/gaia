"""generate_trigger_context: the trigger configuration the workflow-generation prompt carries."""

from datetime import UTC, datetime
import json

from app.agents.prompts.trigger_prompts import (
    generate_trigger_context,
    generate_trigger_specific_guidance,
)
from app.models.workflow_models import TriggerConfig, TriggerType


def test_the_prompt_embeds_the_trigger_config_as_indented_json() -> None:
    trigger = TriggerConfig(
        type=TriggerType.SCHEDULE,
        cron_expression="0 9 * * *",
        timezone="Asia/Kolkata",
        next_run=datetime(2026, 12, 10, 3, 30, tzinfo=UTC),
    )

    context = generate_trigger_context(trigger)

    expected = json.dumps(trigger.model_dump(mode="json"), indent=2)
    assert f"**Trigger Configuration:**\n{expected}\n" in context
    assert '"next_run": "2026-12-10T03:30:00Z"' in context


def test_no_trigger_is_described_as_a_manual_workflow() -> None:
    assert (
        generate_trigger_context(None)
        == "No trigger configuration provided - this is a manual workflow."
    )


def test_a_schedule_trigger_gets_the_scheduled_guidance() -> None:
    guidance = generate_trigger_specific_guidance(TriggerConfig(type=TriggerType.SCHEDULE))

    assert "**SCHEDULED TRIGGER:**" in guidance


def test_any_other_trigger_type_is_named_in_the_generic_guidance() -> None:
    guidance = generate_trigger_specific_guidance(TriggerConfig(type=TriggerType.INTEGRATION))

    assert "INTEGRATION TRIGGER:**" in guidance
    assert "SCHEDULED TRIGGER" not in guidance
