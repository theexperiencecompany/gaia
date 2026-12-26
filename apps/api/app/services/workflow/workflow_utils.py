"""Workflow utility functions for GAIA workflow system."""

import asyncio
from collections.abc import Mapping

from langchain_core.runnables.config import RunnableConfig
from langgraph.types import StreamWriter

from app.constants.log_tags import LogTag
from app.constants.waits import WaitCondition
from app.constants.workflows import WorkflowDelivery
from app.models.agent_models import AgentConfigurableView, read_agent_configurable
from app.models.tool_card_registry import tool_card
from app.models.trigger_gate_models import GateEdit
from app.models.workflow_card_models import WorkflowCreatedData, WorkflowCreatedTriggerConfig
from app.models.workflow_models import (
    CreateWorkflowRequest,
    DraftedWorkflow,
    TriggerConfig,
    TriggerType,
    UpdateWorkflowRequest,
    Workflow,
    WorkflowOrigin,
)
from app.models.workflow_tool_models import (
    DataT,
    WorkflowStatusData,
    WorkflowToolError,
    WorkflowToolSuccess,
)
from app.services.analytics_service import capture
from app.services.wait_service import wait_for_user
from app.services.workflow.subagent_output import FinalizedOutput
from shared.py.analytics import UserId
from shared.py.analytics.catalog.workflows import WorkflowCreated
from shared.py.wide_events import log


class WorkflowConfigError(Exception):
    pass


async def handle_workflow_error(
    workflow_id: str,
    user_id: str,
    error: Exception,
    deactivate: bool = False,
) -> None:
    """Centralized error handling for workflow operations."""
    log.set(
        operation="handle_workflow_error",
        workflow_id=workflow_id,
        user_id=user_id,
        deactivate=deactivate,
    )
    try:
        # Imported lazily: workflow_utils is imported by app.services.workflow, which
        # the repository's vector/oauth chain reaches back into — a module-level
        # import would form a cycle.
        from app.db.repositories.workflows import workflow_repository

        await workflow_repository.mark_error(workflow_id, user_id, deactivate=deactivate)
        log.error(
            f"{LogTag.WORKFLOW} Workflow error",
            workflow_id=workflow_id,
            error=error,
            user_id=user_id,
        )
    except Exception as update_error:
        log.error(
            f"{LogTag.WORKFLOW} Failed to update workflow error state",
            workflow_id=workflow_id,
            error=str(update_error),
            error_type=type(update_error).__name__,
            user_id=user_id,
        )


def ensure_trigger_config_object(
    trigger_config: TriggerConfig | Mapping[str, object],
) -> TriggerConfig:
    """Convert a mapping to a TriggerConfig object if needed (an instance is returned as is)."""
    return TriggerConfig.model_validate(trigger_config)


def error_response(error_code: str, message: str) -> WorkflowToolError:
    """Return a standardized error response."""
    return {"success": False, "error": error_code, "message": message}


def success_response(data: DataT, message: str | None = None) -> WorkflowToolSuccess[DataT]:
    """Return a standardized success response."""
    response: WorkflowToolSuccess[DataT] = {"success": True, "data": data}
    if message:
        response["message"] = message
    return response


async def _partition_integration_ids(
    integration_ids: list[str] | None,
) -> tuple[list[str], list[str]]:
    """Split ids into (valid, unknown) by resolving each against real integrations.

    Resolve errors fail open (kept as valid) so a transient DB blip never
    drops a real integration.
    """
    from app.services.integrations.integration_resolver import IntegrationResolver

    if not integration_ids:
        return [], []
    seen = list(dict.fromkeys(i.strip().lower() for i in integration_ids if i.strip()))
    resolved = await asyncio.gather(
        *(IntegrationResolver.resolve(i) for i in seen), return_exceptions=True
    )
    valid: list[str] = []
    unknown: list[str] = []
    for iid, res in zip(seen, resolved, strict=True):
        if isinstance(res, BaseException):
            log.warning(f"{LogTag.WORKFLOW} integration_id resolve failed for", iid=iid, res=res)
            valid.append(iid)
        elif res is not None:
            valid.append(iid)
        else:
            unknown.append(iid)
    return valid, unknown


async def unknown_integration_ids(integration_ids: list[str] | None) -> list[str]:
    """Ids that do NOT resolve to any real integration in GAIA (hallucinated names)."""
    _, unknown = await _partition_integration_ids(integration_ids)
    return unknown


async def filter_existing_integration_ids(integration_ids: list[str] | None) -> list[str]:
    """Keep only integration ids that resolve to a real integration.

    Final backstop so a hallucinated id (a nonexistent service) never persists.
    """
    valid, unknown = await _partition_integration_ids(integration_ids)
    for iid in unknown:
        log.warning(f"{LogTag.WORKFLOW} Dropping unknown integration_id from workflow", iid=iid)
    return valid


def get_workflow_id(config: RunnableConfig) -> str:
    """Extract workflow_id from config. Raises error if missing."""
    workflow_id = read_agent_configurable(config).workflow_id
    if not workflow_id:
        raise WorkflowConfigError(
            "No workflow in this run's config: this tool only works inside a workflow run."
        )
    return workflow_id


def get_stream_id(config: RunnableConfig) -> str:
    """Return the run this tool call belongs to. Raises when the config carries none."""
    stream_id = read_agent_configurable(config).stream_id
    if not stream_id:
        raise WorkflowConfigError(
            "No stream id in this run's config: cannot tell which run this is."
        )
    return stream_id


def get_thread_id(config: RunnableConfig) -> str | None:
    """Extract thread_id from config."""
    return read_agent_configurable(config).thread_id


def can_create_directly(draft: FinalizedOutput) -> bool:
    """
    Check if workflow can be created directly without user confirmation.

    Returns True if direct_create flag is True and trigger type is not integration.
    Returns False if direct_create is False or trigger type is integration.
    """
    if not draft.direct_create:
        return False

    # Integration triggers ALWAYS need confirmation (have config_fields like calendar_ids, channel_ids)
    return draft.trigger_type != "integration"


def drafted_workflow(
    draft: FinalizedOutput, delivery: WorkflowDelivery, user_timezone: str
) -> DraftedWorkflow:
    """Return the workflow the workflow assistant drafted, as the user reviews and creates it."""
    # description is the one-line card copy, prompt the run's goal: collapsing them put the
    # whole numbered instruction blob on the card.
    return DraftedWorkflow(
        title=draft.title,
        description=draft.description or draft.title,
        prompt=draft.prompt or draft.description or draft.title,
        trigger_config=TriggerConfig(
            type=draft.backend_trigger_type,
            cron_expression=draft.cron_expression,
            trigger_name=draft.trigger_slug,
            timezone=user_timezone,
        ),
        runs_only_when=draft.runs_only_when,
        integration_ids=draft.integration_ids,
        # A channel the user named for results means they want each one sent there.
        delivery=WorkflowDelivery.NOW if draft.delivery_channel else delivery,
        delivery_channel=draft.delivery_channel,
    )


async def create_drafted(
    drafted: DraftedWorkflow,
    user_id: str,
    writer: StreamWriter,
    user_timezone: str,
    *,
    source_conversation_id: str | None,
) -> WorkflowToolSuccess[WorkflowStatusData]:
    """Create a drafted workflow the chat agent made and show its workflow_created card."""
    from app.services.workflow.service import WorkflowService

    request = CreateWorkflowRequest(**drafted.model_dump(), generate_immediately=True)
    workflow = await WorkflowService.create_workflow(
        request=request,
        user_id=user_id,
        user_timezone=user_timezone,
        created_via=WorkflowOrigin.CHAT_AGENT,
        source_conversation_id=source_conversation_id,
    )
    created = WorkflowCreatedData(
        id=workflow.id,
        title=workflow.title,
        description=workflow.description,
        trigger_config=WorkflowCreatedTriggerConfig(
            type=workflow.trigger_config.type,
            cron_expression=workflow.trigger_config.cron_expression,
            trigger_name=workflow.trigger_config.trigger_name,
            timezone=workflow.trigger_config.timezone,
        ),
        integration_ids=workflow.integration_ids,
        activated=workflow.activated,
    )
    writer(tool_card("workflow_created", created))
    log.info(f"{LogTag.WORKFLOW} Created workflow", id=workflow.id)
    capture(
        UserId(user_id),
        WorkflowCreated(
            origin="chat_agent",
            trigger_type=drafted.trigger_config.type.value,
            delivery=drafted.delivery.value,
        ),
    )
    return success_response(
        {"status": "created", "workflow_id": workflow.id},
        f"Workflow '{workflow.title}' created and activated.",
    )


async def create_workflow_directly(
    draft: FinalizedOutput,
    user_id: str,
    writer: StreamWriter,
    delivery: WorkflowDelivery,
    user_timezone: str = "UTC",
    *,
    source_conversation_id: str | None,
) -> WorkflowToolSuccess[WorkflowStatusData] | None:
    """Create a workflow straight from a finalized draft; None when that fails, so the draft is asked about instead."""
    log.set(
        operation="create_workflow_directly",
        user_id=user_id,
        workflow_title=draft.title,
        trigger_type=draft.trigger_type,
        user_timezone=user_timezone,
    )
    try:
        return await create_drafted(
            drafted_workflow(draft, delivery, user_timezone),
            user_id,
            writer,
            user_timezone,
            source_conversation_id=source_conversation_id,
        )
    except asyncio.CancelledError:
        raise
    except Exception as e:
        log.warning(
            f"{LogTag.WORKFLOW} Direct creation failed",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )
        return None


def build_new_workflow_task(user_request: str) -> str:
    """Build task description for a new workflow from natural language request."""
    return f"""Create a workflow based on this user request:
"{user_request}"

Your job:
1. Understand what the user wants
2. If the trigger is event-based (new email, PR created, etc.), call search_triggers to find the right trigger_slug
3. If anything is unclear, ask ONE clarifying question
4. When you have everything, output the finalized workflow JSON

Remember to include a JSON block in your response."""


def build_edit_workflow_task(workflow: Workflow, user_request: str) -> str:
    """Build the task for editing an existing workflow.

    Gives the assistant the current workflow so it can apply just the requested
    change and re-emit the FULL updated workflow as a finalized draft.
    """
    tc = workflow.trigger_config
    trigger_desc = tc.type.value
    if tc.cron_expression:
        trigger_desc += f" (cron: {tc.cron_expression}, timezone: {tc.timezone})"
    if tc.trigger_name:
        trigger_desc += f" (trigger: {tc.trigger_name})"
    gate_line = ""
    if tc.type is TriggerType.INTEGRATION:
        condition = workflow.gate.display_condition if workflow.gate else "null (every event runs)"
        gate_line = f"- Runs only when: {condition}\n"

    return f"""Edit an existing workflow.

Current workflow:
- Title: {workflow.title}
- Description: {workflow.description}
- Trigger: {trigger_desc}
{gate_line}- Prompt:
{workflow.prompt}

The user wants to change:
"{user_request}"

Your job:
1. Apply the requested change to produce the UPDATED workflow.
2. Keep everything the user did NOT ask to change exactly as it is.
3. If the change needs a different event trigger, call search_triggers for the right trigger_slug.
4. If anything is unclear, ask ONE clarifying question.
5. Output the finalized workflow JSON representing the FULL updated workflow.

Remember to include a JSON block in your response."""


def _edited_gate(draft: FinalizedOutput, workflow: Workflow) -> GateEdit | None:
    """Return the condition an edit draft names, or None to keep the gate as it is.

    A draft with no condition keeps the gate, which is turned off or removed in the
    editor. A trigger the editor has yet to set cannot take a gate, so none is sent.
    """
    current = workflow.gate
    if (
        draft.runs_only_when is None
        or _trigger_changed(draft, workflow.trigger_config)
        or (current is not None and draft.runs_only_when == current.display_condition)
    ):
        return None
    return GateEdit(condition=draft.runs_only_when, enabled=current.enabled if current else True)


async def _edited_fields(
    draft: FinalizedOutput, workflow: Workflow
) -> dict[str, str | list[str] | TriggerConfig | GateEdit]:
    """Return the fields an edit draft actually changes.

    The assistant re-emits the FULL workflow on every edit, so only persist
    fields that actually changed. This keeps a rename/schedule-only edit from
    rewriting the prompt and triggering an unnecessary step regeneration.
    """
    update_fields: dict[str, str | list[str] | TriggerConfig | GateEdit] = {}
    if draft.title and draft.title != workflow.title:
        update_fields["title"] = draft.title
    if draft.description and draft.description != (workflow.description or ""):
        update_fields["description"] = draft.description
    new_prompt = draft.prompt or draft.description
    if new_prompt and new_prompt != workflow.prompt:
        update_fields["prompt"] = new_prompt
    # An empty list means "the draft omitted the field", not "clear them" — a
    # draft that forgot to re-emit integration_ids must not silently strip
    # the workflow's dependencies. Integrations are removed in the editor.
    if draft.integration_ids:
        filtered_integration_ids = await filter_existing_integration_ids(draft.integration_ids)
        if filtered_integration_ids != (workflow.integration_ids or []):
            update_fields["integration_ids"] = filtered_integration_ids
    gate = _edited_gate(draft, workflow)
    if gate is not None:
        update_fields["gate"] = gate
    if draft.delivery_channel and draft.delivery_channel != workflow.delivery_channel:
        update_fields["delivery"] = WorkflowDelivery.NOW
        update_fields["delivery_channel"] = draft.delivery_channel
    return update_fields


def _trigger_changed(draft: FinalizedOutput, current: TriggerConfig) -> bool:
    """Whether an edit draft names a different trigger from the one the workflow has."""
    return (
        draft.backend_trigger_type != current.type
        or (draft.trigger_slug or None) != (current.trigger_name or None)
        or (draft.cron_expression or None) != (current.cron_expression or None)
    )


def _edited_trigger(
    draft: FinalizedOutput, workflow: Workflow, user_timezone: str
) -> tuple[TriggerConfig | None, bool]:
    """Return the trigger config an edit applies, and whether the change needs the editor.

    Integration triggers carry config_fields we can't set from here, so a
    change to one is reported as needing the editor instead of applied.
    """
    new_type = draft.backend_trigger_type
    current = workflow.trigger_config
    if not _trigger_changed(draft, current):
        return None, False
    if new_type == TriggerType.INTEGRATION:
        return None, True
    return (
        TriggerConfig(
            type=new_type,
            cron_expression=draft.cron_expression,
            trigger_name=draft.trigger_slug,
            # Keep the zone the schedule was authored in. "Move it to 8am"
            # means 8am where the workflow already runs, not 8am wherever the
            # user happens to be asking from.
            timezone=current.timezone or user_timezone,
        ),
        False,
    )


async def _regenerated_after_prompt_edit(
    workflow: Workflow, user_id: str, updated: Workflow
) -> Workflow:
    """Return the workflow with its steps regenerated for the new prompt.

    The update is already committed, so a regeneration failure is logged
    and updated stands.
    """
    from app.services.workflow.service import WorkflowService

    try:
        regenerated = await WorkflowService.regenerate_workflow_steps(
            workflow.id or "", user_id, regeneration_reason="prompt edited via assistant"
        )
        if regenerated:
            updated = regenerated
    except Exception as e:
        log.warning(
            f"{LogTag.WORKFLOW} Step regeneration after edit failed for",
            id=workflow.id,
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )
    return updated


async def apply_workflow_edit(
    draft: FinalizedOutput,
    workflow: Workflow,
    user_id: str,
    writer: StreamWriter,
    run: AgentConfigurableView,
    user_timezone: str = "UTC",
) -> WorkflowToolSuccess[WorkflowStatusData] | WorkflowToolError:
    """Apply a finalized edit draft to an existing workflow via WorkflowService.update_workflow.

    Applies title/description/prompt and manual/scheduled trigger changes directly.
    Integration-trigger changes are NOT applied here (their config — channels,
    repos, calendars — must be set in the app's workflow editor); the caller is
    told so the user can adjust it there, and run waits for the editor save.
    """
    from app.services.workflow.service import ByGaia, WorkflowService

    update_fields = await _edited_fields(draft, workflow)
    trigger_config, needs_editor = _edited_trigger(draft, workflow, user_timezone)
    if trigger_config is not None:
        update_fields["trigger_config"] = trigger_config
    if needs_editor and workflow.id:
        await wait_for_user(
            run, user_id, WaitCondition.WORKFLOW_TRIGGER_CONFIGURED, workflow.id, workflow.title
        )

    if not update_fields:
        if needs_editor:
            return error_response(
                "needs_editor",
                "Changing an integration trigger needs its config (channels, repos, "
                "calendars, etc.), which is set in the workflow editor in the app. Ask "
                "the user to adjust the trigger there.",
            )
        return success_response(
            {"status": "unchanged", "workflow_id": workflow.id},
            "No changes to apply.",
        )

    # Validating the mapping (rather than splatting it) is what gives the
    # request its ``exclude_unset`` semantics — only the keys set above are
    # persisted — without widening the narrow value type back to Any.
    updated = await WorkflowService.update_workflow(
        workflow.id or "",
        UpdateWorkflowRequest.model_validate(update_fields),
        user_id,
        user_timezone=user_timezone,
        by_gaia=ByGaia(run.conversation_id),
    )
    if not updated:
        return error_response("not_found", f"Workflow {workflow.id} not found")

    # A prompt change makes the existing steps stale; the field update
    # already committed, so a regen failure is logged but doesn't fail the edit.
    if "prompt" in update_fields:
        updated = await _regenerated_after_prompt_edit(workflow, user_id, updated)

    # mode="json" — the frame is json.dumps'd by the stream writer; a native
    # datetime would raise inside the edit tool and loop the agent on retries.
    writer({"workflow_data": {"action": "updated", "workflow": updated.model_dump(mode="json")}})

    message = f"Workflow '{updated.title}' updated."
    if needs_editor:
        message += (
            " The integration trigger itself was left unchanged. Its config is set "
            "in the workflow editor in the app."
        )
    return success_response({"status": "updated", "workflow_id": updated.id}, message)
