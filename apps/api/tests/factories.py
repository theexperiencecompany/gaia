"""Test data factories for GAIA API tests."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
import hashlib
from typing import Any, TypedDict, Unpack
from unittest.mock import MagicMock
from uuid import uuid4

from composio.types import Tool
import composio_client
from composio_client.types.tool_list_response import ItemDeprecated, ItemToolkit
import httpx
from langchain_core.tools import BaseTool, StructuredTool

from app.constants.chat import ConversationSource
from app.models.conversation_frame_models import EntryFrame, StateFrame
from app.models.conversation_log_models import DisplayState, Entry
from app.models.conversation_models import StoredConversation
from app.models.oauth_models import OAuthIntegration
from app.models.todo_models import TodoDocument
from app.models.user_models import AuthenticatedUser
from app.models.workflow_execution_models import RunEndReason, WorkflowExecutionStatus
from app.services.storage._vfs_common import TodoProjectionMeta
from app.services.storage.user_todos_vfs import UserTodoProjection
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


def make_todo(title: str, *labels: str, user_id: str | None = None, **fields: Any) -> TodoDocument:
    """Build a todo titled title, its id the stable id of fields' id or else the title; open unless fields say."""
    todo_id = fields.pop("id", title)
    return TodoDocument.model_validate(
        closed_when_completed(
            {
                "id": stable_object_id(todo_id),
                "user_id": user_id or make_user_id(),
                "title": title,
                "labels": list(labels),
                **fields,
            }
        )
    )


def closed_when_completed(fields: dict[str, Any]) -> dict[str, Any]:
    """Return todo fields that, when they mark it completed, also say when: the two always travel together."""
    if fields.get("completed") and fields.get("completed_at") is None:
        return {**fields, "completed_at": datetime.now(UTC)}
    if fields.get("completed_at") is not None:
        return {**fields, "completed": True}
    return fields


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


class TodoProjectionFields(TypedDict, total=False):
    """The todo meta fields a projection test sets; the rest keep their defaults."""

    completed: bool
    priority: str
    due_date: datetime | None
    created_at: datetime | None
    updated_at: datetime | None


def todo_projection_meta(title: str, **fields: Unpack[TodoProjectionFields]) -> TodoProjectionMeta:
    return {
        "title": title,
        "completed": False,
        "completed_at": None,
        "priority": "none",
        "due_date": None,
        "due_date_timezone": None,
        "labels": [],
        "project_id": None,
        "created_at": None,
        "updated_at": None,
        **fields,
    }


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


def make_user_todo_projection(
    doc_id: str,
    title: str = "Buy milk",
    *,
    description: str | None = None,
    **fields: Unpack[TodoProjectionFields],
) -> UserTodoProjection:
    return {
        "id": doc_id,
        "meta": {
            **todo_projection_meta(title, **fields),
            "description": description,
            "subtasks": [],
            "workflow_id": None,
        },
    }
