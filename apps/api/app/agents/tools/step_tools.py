"""
How an agent keeps track of its own steps, using InjectedState.

Two tools for agent self-organization during complex multi-step work:
- plan_steps: write the steps down
- update_steps: update their statuses and/or add new ones in a single call

Tools read/write the `todos` channel in graph state directly via
InjectedState and Command(update=...). No middleware, no markers,
no class — just pure functions with closures over `source`.

Streaming: Each mutation emits a `todo_progress` event via
current_stream_writer() so the frontend renders progress in real-time.

Each result carries the whole plan as it now stands, so the thread holds the
current plan where it last changed; the instructions live in the executor's
static prompt (TASKS_SYSTEM_PROMPT).
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, Literal, NotRequired
from uuid import uuid4

from langchain.tools import InjectedToolCallId
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, tool
from langgraph.prebuilt import InjectedState
from langgraph.types import Command
from typing_extensions import TypedDict

from app.agents.prompts.task_agent_prompts import (
    PLAN_STEPS_DESCRIPTION,
    UPDATE_STEPS_DESCRIPTION,
)
from app.models.agent_models import current_stream_writer
from app.models.todo_progress_card_models import (
    TodoProgressItem,
    TodoProgressSnapshot,
    TodoProgressStatus,
)

STEP_TOOL_NAMES: set[str] = {"plan_steps", "update_steps"}


class Step(TypedDict):
    """One step of an agent's own work; produced names what finishing it made (a draft id, a message id)."""

    id: str
    content: str
    status: TodoProgressStatus
    created_at: str
    produced: NotRequired[str]


#: A run's work-list item is open until it is completed or cancelled.
OPEN_STEP_STATUSES: frozenset[str] = frozenset({"pending", "in_progress"})


def open_steps(todos: Sequence[Step]) -> list[Step]:
    """Return the work-list items still open: what a run may not call done while they remain."""
    return [todo for todo in todos if todo.get("status") in OPEN_STEP_STATUSES]


class StepInput(TypedDict):
    """Input schema for plan_steps."""

    content: str


class StepUpdate(TypedDict, total=False):
    """Input schema for a single step update or new step.

    To update an existing step: provide step_id and status.
    To add a new step: provide only content (omit step_id and status).
    """

    step_id: str | None  # omit to add a new step
    content: str | None  # required when adding a new step
    status: Literal["in_progress", "completed", "cancelled"] | None  # required when updating
    produced: str | None  # the id of what completing the step made


def _emit_todo_progress(todos: list[Step], source: str, source_label: str | None = None) -> None:
    """Emit a todo_progress event via LangGraph stream_writer.

    `source` is the stable grouping key (e.g. a custom MCP integration id);
    `source_label` is its human-readable name, included so the frontend can
    show the integration's name instead of reverse-mapping the id.
    """
    snapshot = TodoProgressSnapshot(
        todos=[
            TodoProgressItem(id=todo["id"], content=todo["content"], status=todo["status"])
            for todo in todos
        ],
        source=source,
        integration_name=source_label or None,
    )
    current_stream_writer()({"todo_progress": snapshot.model_dump(mode="json")})


def format_work_list(todos: Sequence[Step]) -> str:
    """Render the plan as a tool result states it, and as a fold's summary carries it."""
    if not todos:
        return ""

    lines = ["## Your steps"]
    todo: Step
    for i, todo in enumerate(todos, 1):
        icon = {
            "completed": "\u2713",
            "in_progress": "\u2192",
            "cancelled": "\u2717",
            "pending": " ",
        }.get(todo["status"], " ")
        produced = f" (produced: {todo['produced']})" if todo.get("produced") else ""
        lines.append(f"[{icon}] {i}. ({todo['id']}) {todo['content']}{produced}")

    return "\n".join(lines)


def _with_plan(summary: str, todos: list[Step]) -> str:
    """Return a tool result's summary followed by the plan as it now stands, when there is one."""
    plan = format_work_list(todos)
    return f"{summary}\n\n{plan}" if plan else summary


def _by_id(todos: list[Step]) -> dict[str, Step]:
    """Return the plan's steps keyed by id."""
    by_id: dict[str, Step] = {}
    for todo in todos:
        step: Step = todo
        by_id[step["id"]] = step
    return by_id


def _batch_problems(updates: list[StepUpdate], todo_map: dict[str, Step]) -> list[str]:
    """Return why a batch cannot apply, checked whole: a partial apply would land valid additions twice on retry."""
    problems: list[str] = []
    if not updates:
        problems.append("the updates list was empty")
    for entry in updates:
        update: StepUpdate = entry
        step_id = update.get("step_id")
        if step_id:
            if step_id not in todo_map:
                problems.append(f"no step with id '{step_id}' exists")
            elif not update.get("status"):
                problems.append(f"step '{step_id}' was given no status to apply")
        elif not update.get("content"):
            problems.append("an entry had neither a step_id to update nor content to add")
    return problems


def _apply_updates(updates: list[StepUpdate], todos: list[Step]) -> tuple[list[Step], str]:
    """Return the plan with a validated batch applied, and a summary of what changed.

    Validation guarantees every entry updates a known step or adds one, so the
    summary is never empty.
    """
    now = datetime.now(UTC).isoformat()
    updated_todos: list[Step] = [t.copy() for t in todos]
    todo_map = _by_id(updated_todos)
    summary_parts: list[str] = []
    added: list[str] = []
    for entry in updates:
        update: StepUpdate = entry
        step_id = update.get("step_id")
        content = update.get("content")
        status = update.get("status")
        if step_id and status:
            todo_map[step_id]["status"] = status
            if produced := update.get("produced"):
                todo_map[step_id]["produced"] = produced
            summary_parts.append(f"{step_id}→{status}")
        elif content:
            new_todo: Step = Step(
                id=str(uuid4())[:8], content=content, status="pending", created_at=now
            )
            updated_todos.append(new_todo)
            added.append(content)
    if added:
        summary_parts.append(f"added: {', '.join(added)}")
    return updated_todos, "; ".join(summary_parts)


def create_step_tools(source: str = "executor", source_label: str | None = None) -> list[BaseTool]:
    """Create plan_steps and update_steps tools with `source` baked in.

    Each tool reads current tasks via InjectedState("tasks"), mutates,
    streams progress, and returns Command(update={"tasks": ...}).

    Args:
        source: Identifier for todo_progress events (e.g. "executor", "gmail")
        source_label: Human-readable name for the source (e.g. a custom MCP
            integration's display name). Streamed so the frontend shows the
            name instead of the raw id.

    Returns:
        List of two BaseTool instances
    """

    @tool(description=PLAN_STEPS_DESCRIPTION)
    async def plan_steps(
        steps: list[StepInput],
        tool_call_id: Annotated[str, InjectedToolCallId],
    ) -> Command[str]:
        """Plan the steps of multi-step work."""
        now = datetime.now(UTC).isoformat()
        new_todos: list[Step] = []

        step: StepInput
        for i, step in enumerate(steps):
            new_todos.append(
                Step(
                    id=str(uuid4())[:8],
                    content=step["content"],
                    status="in_progress" if i == 0 else "pending",
                    created_at=now,
                )
            )

        _emit_todo_progress(new_todos, source, source_label)

        first_step = next((todo["content"] for todo in new_todos), "none")
        return Command[str](
            update={
                "todos": new_todos,
                "messages": [
                    ToolMessage(
                        content=_with_plan(
                            f"Planned {len(new_todos)} steps. Starting: {first_step}",
                            new_todos,
                        ),
                        tool_call_id=tool_call_id,
                        name="plan_steps",
                        additional_kwargs={"todo_tool": True, "todo_source": source},
                    )
                ],
            }
        )

    @tool(description=UPDATE_STEPS_DESCRIPTION)
    async def update_steps(
        updates: list[StepUpdate],
        tool_call_id: Annotated[str, InjectedToolCallId],
        todos: Annotated[list[Step], InjectedState("todos")],
    ) -> Command[str]:
        """Update step statuses and/or add new steps in a single call."""
        todo_map = _by_id(todos)
        problems = _batch_problems(updates, todo_map)
        if problems:
            return Command[str](
                update={
                    "messages": [
                        ToolMessage(
                            content=(
                                "Updated nothing: " + "; ".join(problems) + ". "
                                "Nothing in this batch was applied; fix the entry and resend "
                                "the whole batch. Current step ids: "
                                + (", ".join(todo_map) if todo_map else "none")
                            ),
                            tool_call_id=tool_call_id,
                            name="update_steps",
                            status="error",
                            additional_kwargs={"todo_tool": True, "todo_source": source},
                        )
                    ]
                }
            )

        updated_todos, summary = _apply_updates(updates, todos)
        _emit_todo_progress(updated_todos, source, source_label)

        return Command[str](
            update={
                "todos": updated_todos,
                "messages": [
                    ToolMessage(
                        content=_with_plan(f"Updated steps: {summary}", updated_todos),
                        tool_call_id=tool_call_id,
                        name="update_steps",
                        additional_kwargs={"todo_tool": True, "todo_source": source},
                    )
                ],
            }
        )

    return [plan_steps, update_steps]
