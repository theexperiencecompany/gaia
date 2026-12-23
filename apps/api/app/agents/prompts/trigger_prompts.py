"""Trigger context template for workflow generation, from raw trigger config data as JSON."""

import json

from app.models.workflow_models import TriggerConfig

TRIGGER_CONTEXT_TEMPLATE = """## TRIGGER CONTEXT:

**Trigger Configuration:**
{trigger_data}

**WORKFLOW DESIGN PRINCIPLES:**
- The LLM will have complete trigger context during execution
- Focus on EXTERNAL tool actions that work with the trigger data
- The LLM will intelligently extract info, understand context, and make decisions automatically
- Do NOT create steps for 'analyze trigger' or 'extract information' - the LLM does this inherently
- Consider what external actions should happen BASED ON the trigger context

**TRIGGER-SPECIFIC GUIDANCE:**
{trigger_specific_guidance}
"""


def generate_trigger_specific_guidance(trigger_config: TriggerConfig | None) -> str:
    """Generate specific guidance based on trigger type."""
    if not trigger_config:
        return "No specific trigger guidance - this is a manual workflow."

    trigger_type = trigger_config.type

    if trigger_type == "schedule":
        return """
**SCHEDULED TRIGGER:**
- This workflow runs on a schedule (cron expression)
- Focus on periodic tasks and maintenance actions
- Consider what data needs to be gathered and what actions need to be taken regularly
"""
    trigger_type_str = str(trigger_type).upper() if trigger_type else "UNKNOWN"
    return f"""
**{trigger_type_str} TRIGGER:**
- Consider what data is provided by this trigger type
- Focus on actions that utilize the trigger context
- Avoid redundant data fetching steps
"""


def generate_trigger_context(trigger_config: TriggerConfig | None = None) -> str:
    """Generate trigger context for workflow prompts."""
    if not trigger_config:
        return "No trigger configuration provided - this is a manual workflow."

    trigger_data = json.dumps(trigger_config.model_dump(mode="json"), indent=2)

    trigger_specific_guidance = generate_trigger_specific_guidance(trigger_config)

    return TRIGGER_CONTEXT_TEMPLATE.format(
        trigger_data=trigger_data, trigger_specific_guidance=trigger_specific_guidance
    )
