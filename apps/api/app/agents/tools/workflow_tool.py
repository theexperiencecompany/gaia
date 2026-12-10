"""
Workflow tools for the executor and workflow subagent.

Provides tools for:
- Searching for integration triggers (with config_fields embedded)
- Creating and editing workflows (via the workflow assistant)
- Managing workflows (list, get, execute, pause, resume)

The create_workflow and edit_workflow tools invoke WorkflowSubagentRunner which
handles the subagent execution and returns structured JSON for streaming.

Direct creation: For simple, unambiguous workflows (manual/scheduled triggers),
we can create them directly without user confirmation. Integration triggers
always require confirmation due to config_fields (calendar_ids, channel_ids, etc).
"""

from typing import Annotated

from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import tool

from app.agents.prompts.workflow_prompts import (
    DRAFT_READY_INSTRUCTION,
    DRAFT_TRIGGER_SETTINGS_INSTRUCTION,
)
from app.agents.tools.workflow_shared_tools import (
    SUBAGENT_WORKFLOW_TOOLS as _SUBAGENT_WORKFLOW_TOOLS,
    list_workflows,
    search_triggers,
)
from app.constants.log_tags import LogTag
from app.constants.workflows import CREATE_DRAFTED_WORKFLOW_TOOL, WorkflowDelivery
from app.decorators import with_rate_limiting
from app.models.agent_models import (
    agent_configurable,
    current_stream_writer,
    get_user_id,
    read_agent_configurable,
)
from app.models.workflow_models import (
    DraftedWorkflow,
    WorkflowExecutionRequest,
)
from app.models.workflow_tool_models import (
    JsonObject,
    WorkflowActivationState,
    WorkflowExecutionStarted,
    WorkflowStatusData,
    WorkflowToolError,
    WorkflowToolSuccess,
)
from app.services.analytics_service import capture
from app.services.briefing.errors import BriefsOffError, refuse_a_missing_brief
from app.services.workflow.service import WorkflowService
from app.services.workflow.subagent_output import parse_subagent_response
from app.services.workflow.workflow_subagent import SubagentRunContext, WorkflowSubagentRunner
from app.services.workflow.workflow_utils import (
    apply_workflow_edit,
    build_edit_workflow_task,
    build_new_workflow_task,
    can_create_directly,
    create_drafted,
    create_workflow_directly,
    drafted_workflow,
    error_response,
    get_thread_id,
    success_response,
)
from app.utils.timezone import home_timezone_from_config
from shared.py.analytics import UserId
from shared.py.analytics.catalog.workflows import WorkflowCreated
from shared.py.wide_events import log

SUBAGENT_WORKFLOW_TOOLS = _SUBAGENT_WORKFLOW_TOOLS


@tool
@with_rate_limiting("workflow_operations")
async def create_workflow(
    config: RunnableConfig,
    user_request: Annotated[
        str,
        "The user's exact words describing what workflow they want. Pass verbatim.",
    ],
    delivery: Annotated[
        WorkflowDelivery,
        "How each run's result reaches the user, from what they said: 'now' when they "
        "want to be told as soon as it finishes (alerts, reminders, anything time-"
        "sensitive); 'brief' when they want it in their daily brief or it is a routine "
        "background check; 'silent' when they asked not to be notified.",
    ],
) -> WorkflowToolSuccess[WorkflowStatusData] | WorkflowToolError:
    """
    Create a workflow from the user's description. Delegates to the workflow assistant.

    IMPORTANT: Pass the user's request EXACTLY as stated. Do not interpret,
    parse schedules, extract steps, or determine trigger types yourself.

    The workflow assistant handles everything:
    - Understanding user intent
    - Searching for triggers (scheduled, integration-based)
    - Asking clarifying questions when needed
    - Creating the workflow draft for user confirmation

    EXAMPLES:

    User: "Create a workflow that checks my email every morning, put it in my brief"
    -> create_workflow(user_request="checks my email every morning", delivery="brief")

    User: "I want a workflow that notifies me on Slack when I get a GitHub PR"
    -> create_workflow(user_request="notifies me on Slack when I get a GitHub PR", delivery="now")

    DO NOT:
    - Parse cron expressions
    - Extract or guess step descriptions
    - Determine trigger types (manual/scheduled/integration)
    - Generate titles or descriptions
    - Fill in any other parameters

    Pass user_request and delivery; the workflow assistant handles everything
    else. To change an existing workflow, use edit_workflow instead.
    """
    log.set(tool={"name": "create_workflow", "action": "create"})

    if not user_request or not user_request.strip():
        return error_response(
            "missing_request",
            "user_request is required. Pass the user's words describing what workflow they want.",
        )

    writer = current_stream_writer()

    try:
        user_id = get_user_id(config)
        # The service's own rule, asked before the workflow assistant runs for nothing.
        try:
            await refuse_a_missing_brief(user_id, delivery)
        except BriefsOffError as refused:
            return error_response(
                refused.code,
                "The user gets no daily brief, so this workflow's results cannot go to a "
                f"brief. Ask them to pick instead: {refused.fix}.",
            )
        thread_id = get_thread_id(config) or ""
        user_name = read_agent_configurable(config).user_name
        # Home timezone (IANA, e.g. Asia/Kolkata) for the new workflow's schedule
        # default and the subagent's "now".
        user_timezone = home_timezone_from_config(config).value

        task_description = build_new_workflow_task(user_request.strip())

        log.info(f"{LogTag.TOOL} create_workflow: Executing")

        # Execute workflow subagent
        subagent_response = await WorkflowSubagentRunner.execute(
            task=task_description,
            user_id=user_id,
            thread_id=thread_id,
            context=SubagentRunContext(
                user_name=user_name,
                user_timezone=user_timezone,
                stream_writer=writer,
                base_configurable=agent_configurable(config),
            ),
        )

        result = parse_subagent_response(subagent_response)
        log.info(f"{LogTag.TOOL} create_workflow: parsed mode", mode=result.mode)

        if result.mode == "finalized" and result.draft:
            draft = result.draft

            # Check if we can create directly (simple, unambiguous workflows)
            if can_create_directly(draft):
                log.info(
                    f"{LogTag.TOOL} create_workflow: attempting direct creation",
                    draft_title=draft.title,
                )

                # Try to create the workflow directly
                direct_result = await create_workflow_directly(
                    draft=draft,
                    user_id=user_id,
                    writer=writer,
                    delivery=delivery,
                    user_timezone=user_timezone,
                )

                if direct_result is not None:
                    capture(
                        UserId(user_id),
                        WorkflowCreated(
                            origin="chat_agent",
                            trigger_type=draft.backend_trigger_type.value,
                            delivery=delivery.value,
                        ),
                    )
                    return direct_result

                # Fall through to draft card if direct creation failed
                log.info(
                    f"{LogTag.TOOL} create_workflow: Direct creation failed, falling back to draft"
                )

            drafted = drafted_workflow(draft, delivery, user_timezone)
            log.info(f"{LogTag.TOOL} create_workflow: drafted", draft_title=draft.title)
            return success_response(
                {"status": "drafted", "draft": drafted.model_dump(mode="json")},
                DRAFT_READY_INSTRUCTION.format(tool=CREATE_DRAFTED_WORKFLOW_TOOL)
                + (
                    DRAFT_TRIGGER_SETTINGS_INSTRUCTION
                    if draft.trigger_type == "integration"
                    else ""
                ),
            )

        if result.mode == "clarifying":
            # Subagent needs to ask the user a question.
            # Return the question text so the executor can relay it
            # through comms to the user.
            question = result.message or "The workflow assistant needs more information."
            return success_response(
                {
                    "status": "clarifying",
                    "question": question,
                },
                f"The workflow assistant needs clarification from the user: {question}",
            )

        if result.mode == "parse_error":
            # Subagent returned something we couldn't parse.
            # Let the executor know so it can inform the user or retry.
            log.warning(
                f"{LogTag.TOOL} create_workflow: parse error", parse_error=result.parse_error
            )
            return error_response(
                "parse_error",
                f"Failed to process the workflow assistant's response: {result.parse_error}. "
                "Please try again or rephrase your request.",
            )

        return success_response(
            {"status": "completed"},
            "Workflow creation completed.",
        )

    except Exception as e:
        log.error(
            f"{LogTag.TOOL} create_workflow: exception", error_type=type(e).__name__, exc_info=True
        )
        return error_response("subagent_failed", str(e))


@tool(CREATE_DRAFTED_WORKFLOW_TOOL, args_schema=DraftedWorkflow)
@with_rate_limiting("workflow_operations")
async def create_drafted_workflow(
    config: RunnableConfig, **fields: object
) -> WorkflowToolSuccess[WorkflowStatusData]:
    """Create a workflow create_workflow drafted, with the draft's fields exactly as it gave them.

    It always asks the user first; they may edit the draft before approving.
    """
    log.set(tool={"name": CREATE_DRAFTED_WORKFLOW_TOOL, "action": "create"})
    user_id = get_user_id(config)
    drafted = DraftedWorkflow.model_validate(fields)
    user_timezone = home_timezone_from_config(config).value
    created = await create_drafted(drafted, user_id, current_stream_writer(), user_timezone)
    capture(
        UserId(user_id),
        WorkflowCreated(
            origin="chat_agent",
            trigger_type=drafted.trigger_config.type.value,
            delivery=drafted.delivery.value,
        ),
    )
    return created


@tool
@with_rate_limiting("workflow_operations")
async def get_workflow(
    config: RunnableConfig,
    workflow_id: Annotated[str, "The ID of the workflow to retrieve"],
) -> WorkflowToolSuccess[JsonObject] | WorkflowToolError:
    """Get detailed information about a specific workflow."""
    try:
        log.set(tool={"name": "get_workflow", "action": "get"})
        user_id = get_user_id(config)
        workflow = await WorkflowService.get_workflow(workflow_id, user_id)
        if not workflow:
            return error_response("not_found", f"Workflow {workflow_id} not found")

        # mode="json": plain json.dumps'd twice (tool result + SSE frame), so a
        # native datetime would raise TypeError and wedge the agent in a retry loop.
        workflow_json: JsonObject = workflow.model_dump(mode="json")
        writer = current_stream_writer()
        writer({"workflow_data": {"action": "get", "workflow": workflow_json}})

        return success_response(workflow_json)

    except Exception as e:
        log.error(
            f"{LogTag.TOOL} Error getting workflow",
            workflow_id=workflow_id,
            error_type=type(e).__name__,
        )
        return error_response("fetch_failed", str(e))


@tool
@with_rate_limiting("workflow_operations")
async def execute_workflow(
    config: RunnableConfig,
    workflow_id: Annotated[str, "The ID of the workflow to execute"],
) -> WorkflowToolSuccess[WorkflowExecutionStarted] | WorkflowToolError:
    """Execute a workflow immediately (run now)."""
    try:
        log.set(tool={"name": "execute_workflow", "action": "execute"})
        user_id = get_user_id(config)
        result = await WorkflowService.execute_workflow(
            workflow_id, WorkflowExecutionRequest(), user_id
        )

        data: WorkflowExecutionStarted = {
            "workflow_id": workflow_id,
            "execution_id": result.execution_id,
            "message": result.message,
        }

        writer = current_stream_writer()
        writer({"workflow_execution": {"action": "started", "execution": data}})

        return success_response(data)

    except Exception as e:
        log.error(
            f"{LogTag.TOOL} Error executing workflow",
            workflow_id=workflow_id,
            error_type=type(e).__name__,
        )
        return error_response("execution_failed", str(e))


@tool
@with_rate_limiting("workflow_operations")
async def pause_workflow(
    config: RunnableConfig,
    workflow_id: Annotated[str, "The ID of the workflow to pause"],
) -> WorkflowToolSuccess[WorkflowActivationState] | WorkflowToolError:
    """Pause (deactivate) a workflow so its schedule and integration triggers stop firing.

    Reversible with resume_workflow. Use list_workflows or get_workflow first to
    find the workflow_id. Returns not_found if the workflow does not belong to the
    current user.
    """
    try:
        log.set(tool={"name": "pause_workflow", "action": "pause"})
        user_id = get_user_id(config)
        workflow = await WorkflowService.deactivate_workflow(workflow_id, user_id)
        if not workflow:
            return error_response("not_found", f"Workflow {workflow_id} not found")

        writer = current_stream_writer()
        writer(
            {"workflow_data": {"action": "paused", "workflow": workflow.model_dump(mode="json")}}
        )

        return success_response(
            {"workflow_id": workflow.id, "title": workflow.title, "activated": workflow.activated}
        )

    except Exception as e:
        log.error(
            f"{LogTag.TOOL} Error pausing workflow",
            workflow_id=workflow_id,
            error_type=type(e).__name__,
        )
        return error_response("pause_failed", str(e))


@tool
@with_rate_limiting("workflow_operations")
async def resume_workflow(
    config: RunnableConfig,
    workflow_id: Annotated[str, "The ID of the workflow to resume"],
) -> WorkflowToolSuccess[WorkflowActivationState] | WorkflowToolError:
    """Resume (reactivate) a paused workflow so its trigger fires again.

    Recomputes the next scheduled run from the cron. For integration triggers the
    underlying integration must be connected, or this returns an error explaining
    what to connect. Returns not_found if the workflow does not belong to the
    current user.
    """
    try:
        log.set(tool={"name": "resume_workflow", "action": "resume"})
        user_id = get_user_id(config)
        user_timezone = home_timezone_from_config(config).value
        workflow = await WorkflowService.activate_workflow(
            workflow_id, user_id, user_timezone=user_timezone
        )
        if not workflow:
            return error_response("not_found", f"Workflow {workflow_id} not found")

        writer = current_stream_writer()
        writer(
            {"workflow_data": {"action": "resumed", "workflow": workflow.model_dump(mode="json")}}
        )

        return success_response(
            {"workflow_id": workflow.id, "title": workflow.title, "activated": workflow.activated}
        )

    except Exception as e:
        log.error(
            f"{LogTag.TOOL} Error resuming workflow",
            workflow_id=workflow_id,
            error_type=type(e).__name__,
        )
        return error_response("resume_failed", str(e))


@tool
@with_rate_limiting("workflow_operations")
async def edit_workflow(
    config: RunnableConfig,
    workflow_id: Annotated[str, "The ID of the workflow to edit"],
    user_request: Annotated[
        str, "The user's change request in their words. Pass verbatim: do not parse it yourself."
    ],
) -> WorkflowToolSuccess[WorkflowStatusData] | WorkflowToolError:
    """Edit an existing workflow's behavior, schedule, or trigger.

    Delegates to the workflow assistant: pass the user's change request EXACTLY as
    stated. Use list_workflows or get_workflow first to resolve the workflow_id.
    Returns 'updated' on success, 'clarifying' if the assistant needs more info,
    or not_found if the workflow does not belong to the current user.

    Changing an integration trigger's config (which channels/repos/calendars) is
    done by the user in the app's workflow editor, not here.
    """
    log.set(tool={"name": "edit_workflow", "action": "edit"})
    writer = current_stream_writer()

    try:
        user_id = get_user_id(config)
        thread_id = get_thread_id(config) or ""
        user_name = read_agent_configurable(config).user_name
        user_timezone = home_timezone_from_config(config).value

        if not user_request or not user_request.strip():
            return error_response(
                "missing_request",
                "user_request is required: pass the user's change in their words.",
            )

        workflow = await WorkflowService.get_workflow(workflow_id, user_id)
        if not workflow:
            return error_response("not_found", f"Workflow {workflow_id} not found")

        task_description = build_edit_workflow_task(workflow, user_request.strip())
        subagent_response = await WorkflowSubagentRunner.execute(
            task=task_description,
            user_id=user_id,
            thread_id=thread_id,
            context=SubagentRunContext(
                user_name=user_name,
                user_timezone=user_timezone,
                stream_writer=writer,
                base_configurable=agent_configurable(config),
            ),
        )

        result = parse_subagent_response(subagent_response)
        log.info(f"{LogTag.TOOL} edit_workflow: parsed mode", mode=result.mode)

        if result.mode == "finalized" and result.draft:
            return await apply_workflow_edit(
                draft=result.draft,
                workflow=workflow,
                user_id=user_id,
                writer=writer,
                run=read_agent_configurable(config),
                user_timezone=user_timezone,
            )

        if result.mode == "clarifying":
            question = result.message or "The workflow assistant needs more information."
            return success_response(
                {"status": "clarifying", "question": question},
                f"The workflow assistant needs clarification from the user: {question}",
            )

        if result.mode == "parse_error":
            log.warning(f"{LogTag.TOOL} edit_workflow: parse error", parse_error=result.parse_error)
            return error_response(
                "parse_error",
                f"Failed to process the workflow assistant's response: {result.parse_error}. "
                "Please try again or rephrase the change.",
            )

        return success_response({"status": "completed"}, "Workflow edit completed.")

    except Exception as e:
        log.error(
            f"{LogTag.TOOL} edit_workflow: exception", error_type=type(e).__name__, exc_info=True
        )
        return error_response("edit_failed", str(e))


# Tools for the executor - directly accessible
EXECUTOR_WORKFLOW_TOOLS = [
    search_triggers,
    create_workflow,
    create_drafted_workflow,
    list_workflows,
    get_workflow,
    execute_workflow,
    pause_workflow,
    resume_workflow,
    edit_workflow,
]

# Default export for registry
tools = EXECUTOR_WORKFLOW_TOOLS
