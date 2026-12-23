from datetime import UTC, datetime
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage

from app.agents.context.slots import TIME_CONTEXT_MARKER
from app.agents.templates.agent_template import (
    EXECUTOR_PROMPT_TEMPLATE,
    get_comms_static_prompt,
)
from app.agents.workspace.paths import safe_upload_filename
from app.constants.chat import UPLOADED_FILE_INLINE_SUMMARY_MAX_CHARS, ConversationSource
from app.models.message_models import FileData, SelectedCalendarEventData
from app.utils.timezone import Timezone
from shared.py.conversation_wire import ReplyToMessageData
from shared.py.wide_events import log


def create_system_message(
    user_id: str | None = None,
    user_name: str | None = None,
    agent_type: Literal["comms", "executor"] = "comms",
    source: ConversationSource | None = None,
) -> SystemMessage:
    """Return the STATIC main system prompt for the given agent.

    Byte-identical across every user on the same channel so the provider's prompt
    cache matches across users; comms variants embed the per-channel output-format
    addendum. All user/time/memory context is assembled by app.agents.context and
    delivered in its own messages, never in this static prefix.
    """
    del user_id, user_name  # intentionally unused — static prefix only
    if agent_type == "executor":
        return SystemMessage(content=EXECUTOR_PROMPT_TEMPLATE)
    if source is None:
        raise ValueError("a comms prompt needs the surface its reply is read on")
    return SystemMessage(content=get_comms_static_prompt(source))


def build_current_time_message(
    user_timezone: str | None = None,
) -> HumanMessage:
    """Return a tiny HumanMessage carrying the current UTC + local time.

    Written into the thread with the turn it dates and kept there, so a later
    turn's request extends this one instead of rewriting a shared clock.
    """
    utc_now = datetime.now(UTC).strftime("%A, %B %d, %Y, %H:%M UTC")
    parts = [f"[Current UTC Time: {utc_now}]"]
    if user_timezone:
        try:
            local_now = Timezone.parse_strict(user_timezone).now().strftime("%A, %B %d, %Y, %H:%M")
            parts.append(f"[User Local Time ({user_timezone}): {local_now}]")
        except Exception as e:
            log.warning(
                "Error formatting user local time", error=str(e), error_type=type(e).__name__
            )
    return HumanMessage(
        content="\n".join(parts),
        additional_kwargs={TIME_CONTEXT_MARKER: True},
    )


def format_tool_selection_message(
    selected_tool: str, existing_content: str, tool_category: str | None = None
) -> str:
    """Format tool selection message, handling both standalone and combined requests.

    The comms_agent delegates to executor via call_executor. The executor will
    activate the integration and run its tools itself.
    """
    tool_name = selected_tool.replace("_", " ").title()
    search_hint = f"{selected_tool} {tool_category}" if tool_category else selected_tool

    # If user provided content, append tool instruction to their message
    if existing_content:
        return f"""{existing_content}

**TOOL SELECTION:** The user has specifically selected the '{tool_name}' tool (category: {tool_category or "general"}).

Use call_executor to delegate this task. The executor should:
1. Use `activate_integration(integration_id="{tool_category}")` to load the integration (or `retrieve_tools(query="{search_hint}")` to find the tool first)
2. Run it via `execute(task_description="...", tool_name="{selected_tool}", data={{...}})` built from its schema

Execute immediately without asking for clarification."""

    # Pure tool execution without user message
    return f"""**TOOL EXECUTION REQUEST:** The user has selected the '{tool_name}' tool (category: {tool_category or "general"}).

Use call_executor to delegate this task. The executor should:
1. Use `activate_integration(integration_id="{tool_category}")` to load the integration (or `retrieve_tools(query="{search_hint}")` to find the tool first)
2. Run it via `execute(task_description="...", tool_name="{selected_tool}", data={{...}})` built from its schema

Execute immediately without asking for clarification."""


def format_calendar_event_context(
    selected_calendar_event: SelectedCalendarEventData, existing_content: str = ""
) -> str:
    """Format calendar event context for AI conversation."""
    event = selected_calendar_event

    # Format time
    if event.isAllDay:
        time = f"All day on {event.start.date or 'Unknown date'}"
    else:
        time = f"{event.start.dateTime or 'Unknown'} to {event.end.dateTime or 'Unknown'}"

    # Build context
    context = f"""**CALENDAR EVENT:** {event.summary}
Description: {event.description or "None"}
Time: {time}"""

    if event.calendarTitle:
        context += f"\nCalendar: {event.calendarTitle}"

    return f"{context}\n\n{existing_content}" if existing_content else context


def format_reply_context(reply_to_message: ReplyToMessageData, existing_content: str = "") -> str:
    """Format reply-to-message context for AI conversation.

    This adds context about which message the user is replying to,
    helping the AI understand the conversation thread context.
    """
    role_label = "their own" if reply_to_message.role == "user" else "your"

    context = f"""[The user is responding to {role_label} earlier message: "{reply_to_message.content}"]"""

    return f"{context}\n\n{existing_content}" if existing_content else context


def _uploaded_file_lines(
    file: FileData, conversation_id: str | None, include_processing_guide: bool
) -> tuple[list[str], bool] | None:
    """One file's lines and whether it is on disk; None for an unsafe filename."""
    try:
        on_disk = safe_upload_filename(file.filename)
    except ValueError:
        return None
    if conversation_id:
        path = f"/workspace/sessions/{conversation_id}/user-uploaded/{on_disk}"
    else:
        path = f"./user-uploaded/{on_disk}"
    # Only advertise the path when the file really reached the workspace (the
    # mirror needs JuiceFS); naming a path that doesn't exist sends the
    # executor into read/bash attempts that can only fail.
    on_disk_available = file.sandbox_path is not None
    lines: list[str] = []
    # The id is shown because `search_uploaded_files(file_id=...)` needs one;
    # without it an agent scoping to a single file can only guess the
    # filename, which matches nothing.
    if on_disk_available:
        lines.append(f"- {file.filename}  (id: {file.fileId})  →  `{path}`")
    else:
        lines.append(
            f"- {file.filename}  (id: {file.fileId}), not on disk, use `search_uploaded_files`"
        )
    if file.description:
        summary = file.description.strip()
        if len(summary) > UPLOADED_FILE_INLINE_SUMMARY_MAX_CHARS:
            summary = summary[:UPLOADED_FILE_INLINE_SUMMARY_MAX_CHARS].rstrip() + "…"
        lines.append(f"    summary: {summary}")
        if conversation_id and include_processing_guide and on_disk_available:
            lines.append(f"    full summary: `{path}.summary.md`")
    return lines, on_disk_available


def format_files_list(
    files_data: list[FileData] | None,
    file_ids: list[str] | None = None,
    conversation_id: str | None = None,
    *,
    include_processing_guide: bool = True,
) -> str:
    """Surface uploaded files to an agent with path and summary. Pure — no DB/FS access.

    include_processing_guide=True (executor) adds the full read/bash/scratch
    how-to; False (comms, which has no file tools) is a lean block that tells
    it to delegate real file work instead.
    """
    if not files_data or (file_ids is not None and not file_ids):
        return ""

    files = files_data if file_ids is None else [f for f in files_data if f.fileId in file_ids]
    if not files:
        return ""

    lines: list[str] = []
    any_on_disk = False
    for file in files:
        entry = _uploaded_file_lines(file, conversation_id, include_processing_guide)
        if entry is None:
            continue
        file_lines, on_disk_available = entry
        any_on_disk = any_on_disk or on_disk_available
        lines.extend(file_lines)

    if not lines:
        return ""

    file_block = "\n".join(lines)

    if not include_processing_guide:
        return (
            f"\n[Uploaded files]\n{file_block}\n\n"
            "Answer simple questions from these summaries directly; for the full "
            "contents or any work on the files, delegate to the executor.\n"
        )

    if not any_on_disk:
        # Nothing was mirrored into the workspace, so every read/bash instruction
        # below would send the agent at a path that does not exist.
        return (
            f"\n[Uploaded files]\n{file_block}\n\n"
            "These files are not present in the workspace, so read/bash cannot "
            "open them. Use `search_uploaded_files` to retrieve their extracted "
            "content, and answer from what it returns.\n"
        )

    return f"""
[Uploaded files]
{file_block}

How to work with these files:
- What is it? The `summary` above already says; read the `full summary` file
  for the complete write-up.
- Need the raw content? Read the file at its path with read/bash. Files shown
  without a path are not on disk; use `search_uploaded_files` for those.
- Searching across several uploaded files? Use `search_uploaded_files`.
The files live in `./user-uploaded/` (read-only). To process them: copy into
`./scratch/`, do your work, and write user-visible output into `./artifacts/`
Files written there render as cards in the chat immediately.

See `/workspace/sessions/{conversation_id or "<conv>"}/GUIDE.md` for the
full layout and conventions, and `/workspace/INDEX.md` for the top level.
"""
