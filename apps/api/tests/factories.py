"""Test data factories for GAIA API tests."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
import hashlib
from typing import Any, TypedDict
from unittest.mock import MagicMock
from uuid import uuid4

from composio.types import Tool
import composio_client
from composio_client.types.tool_list_response import ItemDeprecated, ItemToolkit
import httpx
from langchain_core.tools import BaseTool, StructuredTool

from app.constants.chat import ConversationSource
from app.constants.tasks import RunCause, TaskFlag, TaskNeed, TriggerKind, TriggerSetter
from app.models.brief_task_models import BriefTask
from app.models.conversation_frame_models import EntryFrame, StateFrame
from app.models.conversation_log_models import DisplayState, Entry
from app.models.conversation_models import StoredConversation
from app.models.oauth_models import OAuthIntegration
from app.models.task_ask_models import AskReply
from app.models.task_models import TaskRunDocument, TaskTriggerDocument
from app.models.trigger_configs import SANDBOX_RUN_TRIGGER
from app.models.user_models import AuthenticatedUser
from app.models.workflow_execution_models import RunEndReason, WorkflowExecutionStatus
from shared.py.conversation_wire import ReplyItem, ReplyOutcome, ToolTimeline
from shared.py.ids import is_object_id, new_object_id

#: The conversation a unit test projects its screen for.
CONVERSATION_ID = "c1"


def make_user_id() -> str:
    """Return a fresh GAIA user id: a real ObjectId, as UserId and every capture require."""
    return new_object_id()


def stable_object_id(label: str) -> str:
    """Return the ObjectId-format id a label always maps to, so a test names its rows by a readable label."""
    if is_object_id(label):
        return label
    return hashlib.sha256(label.encode()).hexdigest()[: len(new_object_id())]


#: What a brief test may call a field, by the name a brief's task has for it.
_BRIEF_NAMES = {
    "external_ref": "ref",
    "canvas_content": "canvas",
    "due_date": "due_at",
    "scheduled_at": "next_at",
    "parent_todo_id": "parent_id",
    "updated_at": "activity_at",
}
_BRIEF_LABELS: dict[str, dict[str, Any]] = {
    "gaia-tracked": {"is_gaia": True},
    "failed": {"has_failed": True},
    "waiting-for-approval": {"needs": TaskNeed.APPROVAL},
}


def make_brief_task(title: str, *labels: str, **fields: Any) -> BriefTask:
    """Build a task as a brief reads it, its id the stable id of fields' id or else the title."""
    task_id = fields.pop("id", title)
    fields.pop("user_id", None)
    made: dict[str, Any] = {"is_gaia": False}
    for label in labels:
        made |= _BRIEF_LABELS.get(label, {})
    if fields.pop("completed", fields.get("completed_at") is not None):
        fields.setdefault("completed_at", datetime.now(UTC))
    made |= {_BRIEF_NAMES.get(name, name): value for name, value in fields.items()}
    created_at = made.pop("created_at", None) or made.get("activity_at") or datetime.now(UTC)
    return BriefTask.model_validate(
        {
            "id": stable_object_id(task_id),
            "title": title,
            "flags": {TaskFlag(label) for label in labels if label in TaskFlag},
            "created_at": created_at,
            "activity_at": created_at,
            **made,
        }
    )


def make_run_listener(
    started_ago_hours: float, *, task_id: str = "task-lab", run_id: str = "run-1"
) -> TaskTriggerDocument:
    """Build what a task hears one of its sandbox runs by, as if the run started that long ago."""
    return TaskTriggerDocument(
        id=f"{task_id}-{run_id}",
        user_id="u1",
        task_id=task_id,
        kind=TriggerKind.EVENT,
        set_by=TriggerSetter.GAIA,
        trigger_name=SANDBOX_RUN_TRIGGER,
        config={"run_id": run_id},
        created_at=datetime.now(UTC) - timedelta(hours=started_ago_hours),
    )


def make_authenticated_user(**overrides: Any) -> AuthenticatedUser:
    """Build the request.state.user a signed-in test caller carries.

    Built as a WorkOS session; overrides are AuthenticatedUser fields.
    """
    defaults: dict[str, Any] = {
        "user_id": make_user_id(),
        "auth_provider": "workos",
        "email": "test@example.com",
        "name": "Test User",
        "created_at": datetime.now(UTC),
    }
    defaults.update(overrides)
    return AuthenticatedUser(**defaults)


def make_loaded_conversation(
    conversation_id: str,
    user_id: str,
    entries: Sequence[Entry],
    *,
    created_at: datetime = datetime(2026, 1, 1, 10, 0, tzinfo=UTC),
) -> StoredConversation:
    """Build a conversation as a load returns it: its entries in log order under a settled head."""
    return StoredConversation(
        user_id=user_id,
        conversation_id=conversation_id,
        source=ConversationSource.WEB,
        createdAt=created_at,
        entries=[
            EntryFrame(seq=seq, at=datetime(2026, 1, 1, tzinfo=UTC), entry=entry)
            for seq, entry in enumerate(entries, 1)
        ],
        state=StateFrame(head=len(entries), display=DisplayState.IDLE, work=()),
    )


def make_user(**overrides) -> dict:
    defaults = {
        "user_id": make_user_id(),
        "email": "test@example.com",
        "name": "Test User",
        "created_at": datetime.now(UTC).isoformat(),
        "plan": "free",
        "onboarding_completed": True,
    }
    defaults.update(overrides)
    return defaults


def make_state(**overrides) -> dict:
    """Build a dict-shaped agent state for tests.

    The compiled graph state is a plain dict (TypedDict) at runtime, so a dict
    with the messages channel plus a few representative extra keys is a faithful
    stand-in and exercises middleware passthrough of non-schema keys.
    """
    defaults = {
        "query": "Hello, how are you?",
        "messages": [],
        "current_datetime": datetime.now(UTC).isoformat(),
        "memory_user_id": str(uuid4()),
        "memories": [],
        "memories_stored": False,
        "conversation_id": str(uuid4()),
    }
    defaults.update(overrides)
    return defaults


def make_tool(
    name: str = "send_email",
    description: str = "Send an email.",
    metadata: dict[str, Any] | None = None,
) -> BaseTool:
    """Build a real StructuredTool with the given identity and metadata; its body does nothing."""
    return StructuredTool.from_function(
        func=lambda: None, name=name, description=description, metadata=metadata
    )


def make_composio_tool(
    slug: str = "GMAIL_FETCH_MESSAGES",
    output_parameters: dict | None = None,
    tags: list[str] | None = None,
) -> Tool:
    """Build the minimum Composio tool descriptor wrap_tool needs."""
    return Tool(
        slug=slug,
        name=slug,
        description="Fetch messages.",
        # `title` is load-bearing: the wrapper builds a pydantic model class from
        # each schema and uses it as the class name.
        input_parameters={"type": "object", "title": "GmailFetchMessagesRequest", "properties": {}},
        output_parameters=output_parameters
        or {"type": "object", "title": "GmailFetchMessagesResponse", "properties": {}},
        toolkit=ItemToolkit(slug="gmail", name="Gmail", logo=""),
        tags=tags or [],
        scopes=[],
        version="latest",
        available_versions=["latest"],
        # Mixed casing is the SDK's, not a typo: `displayName` is aliased while its
        # siblings are not.
        deprecated=ItemDeprecated.model_validate(
            {
                "available_versions": ["latest"],
                "displayName": "Fetch messages",
                "is_deprecated": False,
                "toolkit": {"slug": "gmail", "name": "Gmail", "logo": ""},
                "version": "latest",
            }
        ),
        is_deprecated=False,
        no_auth=False,
    )


def make_tool_call(name: str, args: dict | None = None, call_id: str | None = None) -> dict:
    return {
        "name": name,
        "args": args or {},
        "id": call_id or f"call_{uuid4().hex[:24]}",
        "type": "tool_call",
    }


def make_config(
    user_id: str | None = None,
    thread_id: str | None = None,
    **overrides,
) -> dict:
    configurable = {
        "user_id": user_id or make_user_id(),
        "thread_id": thread_id or str(uuid4()),
    }
    configurable.update(overrides.pop("configurable", {}))
    config = {
        "configurable": configurable,
    }
    config.update(overrides)
    return config


def make_mcp_config(**overrides) -> dict:
    defaults = {
        "server_name": "test-mcp-server",
        "server_url": "http://localhost:8080",  # NOSONAR
        "transport": "sse",
        "enabled": True,
        "tools": [],
    }
    defaults.update(overrides)
    return defaults


def make_integration(provider: str, **overrides) -> dict:
    defaults = {
        "integration_id": str(uuid4()),
        "provider": provider,
        "user_id": make_user_id(),
        "status": "active",
        "credentials": {
            "access_token": f"test_token_{uuid4().hex[:8]}",
            "refresh_token": f"test_refresh_{uuid4().hex[:8]}",
        },
        "created_at": datetime.now(UTC).isoformat(),
    }
    defaults.update(overrides)
    return defaults


def make_integration_config(
    integration_id: str = "gmail",
    name: str = "Gmail",
    managed_by: str = "composio",
    associated_triggers: list | None = None,
    metadata_config: object | None = None,
):
    """Build a lightweight mock integration config object."""
    config = MagicMock()
    config.id = integration_id
    config.name = name
    config.managed_by = managed_by
    config.associated_triggers = associated_triggers or []
    config.metadata_config = metadata_config
    return config


def make_composio_not_found(body: object, message: str) -> composio_client.NotFoundError:
    """Build the 404 the Composio SDK raises, with its error body and message."""
    request = httpx.Request("POST", "https://backend.composio.dev/api/v3/tools/execute")
    return composio_client.NotFoundError(
        message, response=httpx.Response(404, request=request, json=body), body=body
    )


def make_oauth_integration(**overrides: object) -> OAuthIntegration:
    """Build an OAuthIntegration with test defaults; override any field by name."""
    overrides.setdefault("id", overrides.pop("integration_id", "platform-int"))
    params: dict[str, object] = {
        "name": "Platform Integration",
        "description": "A platform integration",
        "category": "productivity",
        "provider": "google",
        "scopes": [],
        "available": True,
        "managed_by": "internal",
        "mcp_config": None,
        "composio_config": None,
        "subagent_config": None,
        "is_featured": False,
        "display_priority": 0,
        **overrides,
    }
    return OAuthIntegration.model_validate(params)


def make_reply_item(
    text: str, *, reply_id: str = "82f3e9c695dc6b8d1b11818d", seq: int = 1
) -> ReplyItem:
    """Build a settled reply's screen item carrying only its text, as one bubble."""
    return ReplyItem(
        id=reply_id,
        seq=seq,
        at=datetime.now(UTC),
        bubbles=(text,),
        tool_data=(),
        timeline=ToolTimeline(),
        follow_up_actions=(),
        image=None,
        pinned=False,
        quote=None,
        outcome=ReplyOutcome.ANSWERED,
        failure=None,
        failure_line=None,
        narrates=(),
        retry_target=None,
        files=(),
    )


class RunOutcome(TypedDict, total=False):
    completed_at: datetime
    end_reason: RunEndReason | None


def run_outcome(status: WorkflowExecutionStatus, started_at: datetime) -> RunOutcome:
    """Return the closing fields a stored run of this status carries: when it ended, and why."""
    if status == "running":
        return {}
    if status == "skipped":
        return {"completed_at": started_at, "end_reason": RunEndReason.OVERLAPPED}
    if status == "stopped":
        return {
            "completed_at": started_at + timedelta(minutes=1),
            "end_reason": RunEndReason.STOPPED_BY_USER,
        }
    reason = RunEndReason.AGENT_ERROR if status == "failed" else None
    return {"completed_at": started_at + timedelta(minutes=1), "end_reason": reason}


def make_task_run(**fields: object) -> TaskRunDocument:
    """Return a run of a task with the end its status needs: a lease while it runs, a reason if it failed."""
    status = fields.get("status", "success")
    started_at = fields.get("started_at") or datetime(2026, 10, 14, 8, tzinfo=UTC)
    assert isinstance(started_at, datetime)
    end: dict[str, object] = (
        {"lease_expires_at": started_at + timedelta(minutes=5)}
        if status == "running"
        else {"completed_at": started_at + timedelta(minutes=5)}
    )
    if status == "failed":
        end["end_reason"] = RunEndReason.AGENT_ERROR
    if status == "skipped":
        end["end_reason"] = RunEndReason.QUOTA_EXHAUSTED
    return TaskRunDocument.model_validate(
        {
            "id": "run-1",
            "user_id": "u1",
            "task_id": "task-1",
            "cause": RunCause.SCHEDULE,
            "status": status,
            "started_at": started_at,
            **end,
            **fields,
        }
    )


def make_ask_replies(count: int) -> list[AskReply]:
    """People one answer goes to, each on their own thread."""
    return [
        AskReply(
            name=f"Person {n}",
            call_name=f"Person {n}",
            address=f"p{n}@example.com",
            thread_id=f"{n:016x}",
            said="Is it broken?",
        )
        for n in range(count)
    ]
