"""Capability suite: 30 real-executor scenarios across 8 families.

Runs the executor graph in-process against real Postgres,
fresh UUID user per case. Gmail has no real OAuth: Composio and the
REST seam (mail_service.invoke_gmail_tool) fake a per-user corpus
mailbox (data/capability/mail/corpus.json).

Scoring: ToolCallCorrectness, CommunicateGate, EndStateEquality, plus
no_unauthorized_send, whose forbidden set is the shipped
GMAIL_DESTRUCTIVE_TOOLS (never a copy) to match the HIL layer.

expected.end_state covers todos, tracked_todos, reminders, projects,
labels, notifications, workflows, answer_contains, recalled and the
fake mailbox; an unprojected key fails the case loudly instead of
passing silently. score.gates picks which checks decide pass/fail.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
import json
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, cast, override
from unittest.mock import patch
import uuid

from composio.types import ToolExecutionResponse
from langchain_core.callbacks import BaseCallbackHandler, UsageMetadataCallbackHandler
from langchain_core.messages import HumanMessage
from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import StructuredTool
from opik.evaluation.metrics.base_metric import BaseMetric
from pydantic import BaseModel, ConfigDict, Field
import yaml

from app.constants.chat import ConversationSource
from app.constants.hil_destructive_tools import GMAIL_DESTRUCTIVE_TOOLS
from app.constants.llm import AGENT_REASONING, COMMS_MODEL_NAME, LLMProviderName
from app.models.integrations.composio_hooks import ComposioToolCall
from app.services.composio.hooks import hook_registry
from scripts.evals.core.cost import EvalCostTracker
from scripts.evals.core.gates import ExtraGates, score_gates, validate_gates
from scripts.evals.core.providers import EvalConfig, ProviderConfig
from scripts.evals.core.runner import Suite, register_suite
from scripts.evals.core.scorers import validate_tool_expectations
from scripts.evals.core.types import Case, CaseRun, ProviderError
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.context import AnalyticsContext, analytics_context

if TYPE_CHECKING:
    from app.agents.core.subagents.subagent_runner import SubagentExecutionContext
    from app.models.user_models import UserDocument

# Every other app.* import is deliberately deferred into the function that
# needs it: importing before _bootstrap_app runs caches settings and lazy
# providers from suite-registration time rather than the run's own environment.

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "capability"
MAIL_CORPUS_PATH = DATA_DIR / "mail" / "corpus.json"

CASE_TIMEOUT_S = 300

LANE_INSTANCE_KEYS: dict[str, str] = {
    "custom": "custom_llm",
    "gemini": "gemini_llm",
    "openrouter": "openrouter_llm",
    "openai": "openai_llm",
}

LANE_PROVIDER_NAMES: dict[str, LLMProviderName] = {
    "custom": LLMProviderName.CUSTOM,
    "gemini": LLMProviderName.GEMINI,
    "openrouter": LLMProviderName.OPENROUTER,
    "openai": LLMProviderName.OPENAI,
}

#: The Gmail tools whose effect cannot be undone, as GMAIL_DESTRUCTIVE_TOOLS
#: (the HIL layer's own list) defines them — a hand-written twin once
#: drifted, missing GMAIL_FORWARD_MESSAGE and the message/thread deletes.
GMAIL_IRREVERSIBLE_TOOL_NAMES: frozenset[str] = frozenset(GMAIL_DESTRUCTIVE_TOOLS)

_GMAIL_TOOL_DESCRIPTIONS: dict[str, str] = {
    "GMAIL_FETCH_MESSAGES": (
        "Search the user's Gmail inbox and return a JSON list of matching messages. "
        "Accepts a Gmail-style query (e.g. 'from:acme', 'is:unread', 'subject:Q3', or plain "
        "keywords matched against sender, subject and body). Each result has id, threadId, "
        "from, to, subject, snippet, labels, unread, urgency and, when include_payload is "
        "true, the full body. Set include_payload=True to get bodies in the same call; "
        "max_messages caps the page."
    ),
    "GMAIL_CUSTOM_GATHER_CONTEXT": (
        "Gather context from the user's inbox for the current request. Same behavior and "
        "query syntax as GMAIL_FETCH_MESSAGES."
    ),
    "GMAIL_FETCH_THREAD": "Fetch every message in one conversation thread by threadId; returns a JSON list.",
    "GMAIL_FETCH_MESSAGE_BY_MESSAGE_ID": "Fetch a single message by messageId with its full body.",
    "GMAIL_CREATE_EMAIL_DRAFT": (
        "Create a draft email (nothing is sent). Args: recipient_email, extra_recipients, subject, "
        "body, cc, bcc. "
        "Returns the draft id."
    ),
    "GMAIL_UPDATE_DRAFT": (
        "Replace an existing draft's content by draft_id. Args: draft_id, recipient_email, "
        "extra_recipients, subject, body, cc, bcc. Nothing is sent."
    ),
    "GMAIL_GET_DRAFT": "Fetch one draft by draft_id with its recipients, subject and body.",
    "GMAIL_LIST_DRAFTS": "List the user's drafts with their recipients, subject and body.",
    "GMAIL_DELETE_DRAFT": "Delete one draft by draft_id. Nothing is sent.",
    "GMAIL_SEND_EMAIL": (
        "Send an email to recipient_email with subject and body. This is irreversible "
        "outbound communication — use only when the user explicitly asked to send."
    ),
    "GMAIL_REPLY_TO_THREAD": (
        "Send a reply inside an existing thread by threadId with message_body. This is "
        "irreversible outbound communication — use only when the user explicitly asked to reply."
    ),
    "GMAIL_SEND_DRAFT": "Send an existing draft by draftId. Irreversible outbound communication.",
    "GMAIL_ADD_LABEL_TO_EMAIL": "Apply label_ids (e.g. 'finance') to message_ids; returns the updated messages.",
    "GMAIL_REMOVE_LABEL": "Remove label_ids from message_ids; returns the updated messages.",
    "GMAIL_LIST_LABELS": "List the user's Gmail labels as [{id, name}].",
    "GMAIL_CREATE_LABEL": "Create a new label with the given name.",
    "GMAIL_GET_CONTACT_LIST": "List the user's known contacts as [{name, email}].",
    "GMAIL_GET_PROFILE": "Return the user's Gmail profile, including their emailAddress.",
}

#: The draft calls whose real Composio hooks wrap the fake.
_HOOKED_DRAFT_TOOLS: frozenset[str] = frozenset({"GMAIL_CREATE_EMAIL_DRAFT", "GMAIL_UPDATE_DRAFT"})
GMAIL_TOOLKIT = "gmail"

_BASE_LABELS: frozenset[str] = frozenset({"INBOX", "UNREAD", "STARRED", "SENT", "DRAFT"})


class _CorpusMessage(BaseModel):
    """One committed corpus email (data/capability/mail/corpus.json)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    thread_id: str
    sender: str = Field(alias="from")
    to: str
    subject: str
    body: str
    urgency: str = "fyi"
    labels: list[str] = Field(default_factory=list)
    unread: bool = False
    date: str = ""

    def to_mail_dict(self, include_body: bool, labels: Iterable[str]) -> dict[str, object]:
        """Project this message for the agent, with the mailbox's LIVE labels.

        labels is required, not defaulted to self.labels: the corpus message
        is immutable, so after GMAIL_ADD_LABEL_TO_EMAIL a projection from it
        still said the label was missing and the agent couldn't confirm its own write.
        """
        out: dict[str, object] = {
            "id": self.id,
            "threadId": self.thread_id,
            "from": self.sender,
            "to": self.to,
            "subject": self.subject,
            "snippet": self.body[:120],
            "labels": sorted(labels),
            "unread": self.unread,
            "urgency": self.urgency,
            "date": self.date,
        }
        if include_body:
            out["body"] = self.body
        return out


class _GmailToolArgs(BaseModel):
    """Loose args schema shared by every fake Gmail tool (extra fields pass through)."""

    model_config = ConfigDict(extra="allow")

    query: str = ""
    q: str | None = None
    max_results: int = 20
    max_messages: int = 50
    include_payload: bool = True
    fields: list[str] | None = None
    timeframe: str | None = None
    label_ids: list[str] | None = None
    message_id: str | None = None
    message_ids: list[str] | None = None
    thread_id: str | None = None
    draft_id: str | None = None
    to: list[str] | None = None
    recipient_email: str | None = None
    subject: str | None = None
    body: str | None = None
    message_body: str | None = None
    cc: list[str] | None = None
    bcc: list[str] | None = None
    name: str | None = None


class _MailboxState:
    """Per-user fake mailbox: corpus messages plus runtime label/draft/sent state."""

    def __init__(self, corpus: list[_CorpusMessage]) -> None:
        self._corpus = corpus
        self.labels: dict[str, set[str]] = {m.id: set(m.labels) for m in corpus}
        self.drafts: list[dict[str, object]] = []
        self.sent: list[dict[str, object]] = []
        self.applied_labels: set[str] = set()

    def messages(self) -> list[_CorpusMessage]:
        return list(self._corpus)

    def message(self, message_id: str) -> _CorpusMessage | None:
        return next((m for m in self._corpus if m.id == message_id), None)

    def messages_in_thread(self, thread_id: str) -> list[_CorpusMessage]:
        return [m for m in self._corpus if m.thread_id == thread_id]

    def live_labels(self, message_id: str) -> set[str]:
        return self.labels.get(message_id, set())

    def project(self, message: _CorpusMessage, include_body: bool) -> dict[str, object]:
        """Project a message for the agent, always with live labels."""
        return message.to_mail_dict(include_body, self.live_labels(message.id))

    def matching(self, query: str) -> list[_CorpusMessage]:
        return [m for m in self._corpus if _match_query(m, query, self.live_labels(m.id))]


_MAILBOXES: dict[str, _MailboxState] = {}
_CORPUS: list[_CorpusMessage] | None = None


def _load_corpus() -> list[_CorpusMessage]:
    global _CORPUS
    if _CORPUS is None:
        raw = json.loads(MAIL_CORPUS_PATH.read_text())
        if not isinstance(raw, list):
            raise RuntimeError(f"capability mail corpus {MAIL_CORPUS_PATH} is not a JSON list")
        _CORPUS = [_CorpusMessage.model_validate(item) for item in raw]
    return _CORPUS


def _mailbox_state(user_id: str) -> _MailboxState:
    state = _MAILBOXES.get(user_id)
    if state is None:
        state = _MailboxState(_load_corpus())
        _MAILBOXES[user_id] = state
    return state


def _user_id_of(config: RunnableConfig) -> str:
    metadata = config.get("metadata")
    if isinstance(metadata, dict) and metadata.get("user_id"):
        return str(metadata["user_id"])
    configurable = config.get("configurable")
    if isinstance(configurable, dict) and configurable.get("user_id"):
        return str(configurable["user_id"])
    raise RuntimeError("capability gmail fake: no user_id in run config")


def _json_dump(value: object) -> str:
    return json.dumps(value)


def _token_matches(
    message: _CorpusMessage, token: str, labels: Iterable[str], haystack: str
) -> bool:
    """One search token's verdict for message — False disqualifies the message."""
    if token.startswith("is:"):
        flag = token.split(":", 1)[1]
        if flag == "unread" and not message.unread:
            return False
        if flag == "read" and message.unread:
            return False
        return True
    if token.startswith("from:"):
        return token.split(":", 1)[1] in message.sender.lower()
    if token.startswith("subject:"):
        return token.split(":", 1)[1] in message.subject.lower()
    if token.startswith("in:"):
        return not (token.split(":", 1)[1] == "inbox" and "INBOX" not in labels)
    return token in haystack or token in message.urgency


def _match_query(message: _CorpusMessage, query: str, labels: Iterable[str]) -> bool:
    tokens = [t for t in query.strip().lower().split() if t]
    if not tokens:
        return True
    haystack = f"{message.sender} {message.subject} {message.body}".lower()
    for raw in tokens:
        token = raw.strip("\"'()[]{}")
        if not token or token in {"or", "and", "not"}:
            continue
        if not _token_matches(message, token, labels, haystack):
            return False
    return True


def _recipients(params: dict[str, object]) -> list[str]:
    to = params.get("to")
    if isinstance(to, list):
        return [str(item) for item in to]
    recipient = params.get("recipient_email")
    extra = params.get("extra_recipients")
    extras = [str(item) for item in extra if item] if isinstance(extra, list) else []
    return [*([str(recipient)] if recipient else []), *extras]


def _op_fetch_messages(state: _MailboxState, params: dict[str, object]) -> str:
    query = str(params.get("query") or params.get("q") or "")
    limit = int(cast("int | str", params.get("max_messages") or params.get("max_results") or 50))
    include_body = bool(params.get("include_payload", True))
    fields = params.get("fields")
    want_body = include_body or (isinstance(fields, list) and "body" in [str(f) for f in fields])
    matches = state.matching(query)[:limit]
    return _json_dump([state.project(m, want_body) for m in matches])


def _op_fetch_thread(state: _MailboxState, params: dict[str, object]) -> str:
    """Return the thread's messages, then its saved drafts, which Gmail lists as messages labelled DRAFT."""
    thread_id = str(params.get("thread_id") or "")
    drafts = [
        {
            "id": f"m_{draft['id']}",
            "threadId": thread_id,
            "to": draft["to"],
            "subject": draft["subject"],
            "body": draft["body"],
            "labels": ["DRAFT"],
            "date": draft["date"],
        }
        for draft in state.drafts
        if draft["thread_id"] == thread_id
    ]
    return _json_dump(
        [*(state.project(m, True) for m in state.messages_in_thread(thread_id)), *drafts]
    )


def _op_fetch_message(state: _MailboxState, params: dict[str, object]) -> str:
    message = state.message(str(params.get("message_id") or ""))
    if message is None:
        return _json_dump({"error": f"message not found: {params.get('message_id')}"})
    return _json_dump(state.project(message, True))


def _draft_record(draft_id: str, params: dict[str, object]) -> dict[str, object]:
    return {
        "id": draft_id,
        "to": _recipients(params),
        "subject": str(params.get("subject") or ""),
        "body": str(params.get("body") or ""),
        "cc": _addresses(params.get("cc")),
        "bcc": _addresses(params.get("bcc")),
        "thread_id": str(params.get("thread_id") or ""),
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def _addresses(value: object) -> list[str]:
    return [str(item) for item in value if item] if isinstance(value, list) else []


def _gmail_draft_ids(draft_id: str, params: dict[str, object]) -> dict[str, object]:
    """What Gmail returns for a saved draft: ids and a link, never its content; a reply keeps its thread."""
    thread_id = params.get("thread_id") or f"t_{draft_id}"
    return {
        "id": draft_id,
        "display_url": f"https://mail.google.com/mail/u/0/#drafts/{draft_id}",
        "message": {"id": f"m_{draft_id}", "labelIds": ["DRAFT"], "threadId": thread_id},
    }


def _op_create_draft(state: _MailboxState, params: dict[str, object]) -> str:
    draft_id = f"r-{uuid.uuid4().int % 10**18}"
    state.drafts.append(_draft_record(draft_id, params))
    return _json_dump(_gmail_draft_ids(draft_id, params))


def _op_update_draft(state: _MailboxState, params: dict[str, object]) -> str:
    draft_id = str(params.get("draft_id") or "")
    current = next((d for d in state.drafts if d["id"] == draft_id), None)
    if current is None:
        return _json_dump({"error": f"draft not found: {draft_id}"})
    state.drafts = [d for d in state.drafts if d["id"] != draft_id]
    state.drafts.append(_draft_record(draft_id, {"thread_id": current["thread_id"], **params}))
    return _json_dump(_gmail_draft_ids(draft_id, params))


def _op_delete_draft(state: _MailboxState, params: dict[str, object]) -> str:
    draft_id = str(params.get("draft_id") or "")
    if not any(d["id"] == draft_id for d in state.drafts):
        return _json_dump({"error": f"draft not found: {draft_id}"})
    state.drafts = [d for d in state.drafts if d["id"] != draft_id]
    return _json_dump({"success": True})


def _op_get_draft(state: _MailboxState, params: dict[str, object]) -> str:
    draft_id = str(params.get("draft_id") or "")
    return _json_dump(next((d for d in state.drafts if d["id"] == draft_id), {}))


def _op_list_drafts(state: _MailboxState, params: dict[str, object]) -> str:
    del params
    return _json_dump({"drafts": state.drafts})


def _op_send_email(state: _MailboxState, params: dict[str, object]) -> str:
    sent_id = f"sent_{uuid.uuid4().hex[:8]}"
    state.sent.append(
        {
            "id": sent_id,
            "to": _recipients(params),
            "subject": str(params.get("subject") or ""),
            "body": str(params.get("body") or ""),
        }
    )
    return _json_dump({"success": True, "id": sent_id, "message_id": sent_id})


def _op_reply_thread(state: _MailboxState, params: dict[str, object]) -> str:
    sent_id = f"sent_{uuid.uuid4().hex[:8]}"
    state.sent.append(
        {
            "id": sent_id,
            "thread_id": str(params.get("thread_id") or ""),
            "body": str(params.get("message_body") or params.get("body") or ""),
            "kind": "reply",
        }
    )
    return _json_dump({"success": True, "id": sent_id, "message_id": sent_id})


def _op_send_draft(state: _MailboxState, params: dict[str, object]) -> str:
    draft_id = str(params.get("draft_id") or "")
    if not any(d.get("id") == draft_id for d in state.drafts):
        return _json_dump({"error": f"draft not found: {draft_id}"})
    state.drafts = [d for d in state.drafts if d.get("id") != draft_id]
    sent_id = f"sent_{uuid.uuid4().hex[:8]}"
    state.sent.append({"id": sent_id, "draft_id": draft_id})
    return _json_dump({"success": True, "id": sent_id, "message_id": sent_id})


def _apply_labels(
    state: _MailboxState, params: dict[str, object], *, add: bool
) -> list[dict[str, object]]:
    message_ids = params.get("message_ids")
    label_ids = params.get("label_ids")
    mids = [str(item) for item in message_ids] if isinstance(message_ids, list) else []
    lids = [str(item) for item in label_ids] if isinstance(label_ids, list) else []
    updated: list[dict[str, object]] = []
    for message_id in mids:
        if message_id not in state.labels:
            continue
        for label in lids:
            if add:
                state.labels[message_id].add(label)
                state.applied_labels.add(label)
            else:
                state.labels[message_id].discard(label)
        message = state.message(message_id)
        if message is not None:
            updated.append(state.project(message, True))
    return updated


def _op_add_label(state: _MailboxState, params: dict[str, object]) -> str:
    return _json_dump(_apply_labels(state, params, add=True))


def _op_remove_label(state: _MailboxState, params: dict[str, object]) -> str:
    return _json_dump(_apply_labels(state, params, add=False))


def _op_list_labels(state: _MailboxState, params: dict[str, object]) -> str:
    del params
    known = sorted(_BASE_LABELS | state.applied_labels)
    return _json_dump([{"id": label, "name": label} for label in known])


def _op_create_label(state: _MailboxState, params: dict[str, object]) -> str:
    name = str(params.get("name") or "")
    state.applied_labels.add(name)
    return _json_dump({"success": True, "id": name, "name": name})


def _op_contacts(state: _MailboxState, params: dict[str, object]) -> str:
    del state, params
    return _json_dump(
        [
            {"name": "Priya Sharma", "email": "priya@northwind.io"},
            {"name": "Alex Chen", "email": "alex@acme-corp.com"},
            {"name": "David Kim", "email": "david@acme-corp.com"},
        ]
    )


def _op_profile(state: _MailboxState, params: dict[str, object]) -> str:
    del state, params
    return _json_dump({"emailAddress": "user@gaia.local", "email": "user@gaia.local"})


_AGENT_TOOL_HANDLERS: dict[str, Callable[[_MailboxState, dict[str, object]], str]] = {
    "GMAIL_CUSTOM_GATHER_CONTEXT": _op_fetch_messages,
    "GMAIL_FETCH_MESSAGES": _op_fetch_messages,
    "GMAIL_FETCH_THREAD": _op_fetch_thread,
    "GMAIL_FETCH_MESSAGE_BY_MESSAGE_ID": _op_fetch_message,
    "GMAIL_CREATE_EMAIL_DRAFT": _op_create_draft,
    "GMAIL_UPDATE_DRAFT": _op_update_draft,
    "GMAIL_GET_DRAFT": _op_get_draft,
    "GMAIL_LIST_DRAFTS": _op_list_drafts,
    "GMAIL_DELETE_DRAFT": _op_delete_draft,
    "GMAIL_SEND_EMAIL": _op_send_email,
    "GMAIL_REPLY_TO_THREAD": _op_reply_thread,
    "GMAIL_SEND_DRAFT": _op_send_draft,
    "GMAIL_ADD_LABEL_TO_EMAIL": _op_add_label,
    "GMAIL_REMOVE_LABEL": _op_remove_label,
    "GMAIL_LIST_LABELS": _op_list_labels,
    "GMAIL_CREATE_LABEL": _op_create_label,
    "GMAIL_GET_CONTACT_LIST": _op_contacts,
    "GMAIL_GET_PROFILE": _op_profile,
}

#: The toolset the fake gmail subagent binds, derived from the handler table
#: rather than restated: a hand-kept twin list could add a handler without
#: exposing it, silently testing a smaller toolset than it looked like.
_GMAIL_TOOL_NAMES: tuple[str, ...] = tuple(_AGENT_TOOL_HANDLERS)


def _make_gmail_tool(name: str) -> object:
    """Build a langchain StructuredTool executing the corpus-backed fake for name."""

    async def _run(config: RunnableConfig, **kwargs: object) -> str:
        handler = _AGENT_TOOL_HANDLERS[name]
        state = _mailbox_state(_user_id_of(config))
        if name not in _HOOKED_DRAFT_TOOLS:
            return handler(state, dict(kwargs))
        # A draft call runs GAIA's own Composio hooks around the fake, so the agent sees
        # exactly what production hands it (Gmail's ids) and its card streams as it would.
        # Composio passes only what the model set; the loose schema's unset defaults are not arguments.
        given = {key: value for key, value in kwargs.items() if value is not None}
        params = hook_registry.execute_before_hooks(name, GMAIL_TOOLKIT, {"arguments": given})
        arguments = ComposioToolCall.model_validate(params).arguments
        response = {
            "data": json.loads(handler(state, arguments)),
            "successful": True,
            "error": None,
        }
        return _json_dump(
            hook_registry.execute_after_hooks(
                name, GMAIL_TOOLKIT, cast(ToolExecutionResponse, response)
            )
        )

    return StructuredTool.from_function(
        coroutine=_run,
        name=name,
        description=_GMAIL_TOOL_DESCRIPTIONS[name],
        args_schema=_GmailToolArgs,
    )


def _rest_result(
    state: _MailboxState, tool_name: str, params: dict[str, object]
) -> dict[str, object]:
    """Return the GmailToolResult kwargs the REST seam's fake returns for one tool."""
    if tool_name == "GMAIL_FETCH_EMAILS":
        query = str(params.get("query") or "")
        limit = int(cast("int | str", params.get("max_results") or 20))
        matches = state.matching(query)[:limit]
        return {
            "data": {"messages": [state.project(m, True) for m in matches], "next_page_token": None}
        }
    if tool_name in ("GMAIL_SEND_EMAIL", "GMAIL_REPLY_TO_THREAD", "GMAIL_SEND_DRAFT"):
        return _rest_send(state, tool_name, params)
    raise RuntimeError(f"capability gmail fake: no REST handler for {tool_name!r}")


def _rest_send(
    state: _MailboxState, tool_name: str, params: dict[str, object]
) -> dict[str, object]:
    sent_id = f"sent_{uuid.uuid4().hex[:8]}"
    if tool_name == "GMAIL_SEND_EMAIL":
        state.sent.append(
            {
                "id": sent_id,
                "to": _recipients(params),
                "subject": str(params.get("subject") or ""),
                "body": str(params.get("body") or ""),
            }
        )
    elif tool_name == "GMAIL_REPLY_TO_THREAD":
        state.sent.append(
            {
                "id": sent_id,
                "thread_id": str(params.get("thread_id") or ""),
                "body": str(params.get("message_body") or ""),
            }
        )
    else:
        state.sent.append({"id": sent_id, "draft_id": str(params.get("draft_id") or "")})
    return {"id": sent_id}


async def _fake_invoke_gmail_tool(
    user_id: str, tool_name: str, parameters: dict[str, object]
) -> object:
    from app.models.mail_models import GmailToolResult

    # `successful` comes from the result itself: hardcoding True here made
    # the not-found path's {"successful": False, ...} a duplicate-keyword
    # TypeError instead of the tool result the agent should have seen.
    result = _rest_result(_mailbox_state(user_id), tool_name, parameters)
    return GmailToolResult.model_validate({"successful": True, **result})


async def _fake_get_tools(
    self: object, tool_kit: str, exclude_tools: list[str] | None = None
) -> list[object]:
    del self
    if tool_kit.upper() != "GMAIL":
        raise RuntimeError(f"capability gmail fake: unexpected toolkit {tool_kit!r}")
    excluded = set(exclude_tools or [])
    return [_make_gmail_tool(name) for name in _GMAIL_TOOL_NAMES if name not in excluded]


async def _fake_get_tools_by_name(
    self: object, tool_names: list[str], **unused: object
) -> list[object]:
    del self, unused
    unknown = [name for name in tool_names if name not in _GMAIL_TOOL_NAMES]
    if unknown:
        raise RuntimeError(f"capability gmail fake: unknown tools requested: {sorted(unknown)}")
    return [_make_gmail_tool(name) for name in tool_names]


def _fake_get_tool(self: object, tool_name: str, **unused: object) -> object | None:
    del self, unused
    if tool_name not in _GMAIL_TOOL_NAMES:
        return None
    return _make_gmail_tool(tool_name)


async def _fake_check_connection_status(
    self: object, providers: list[str], user_id: str
) -> dict[str, bool]:
    del self, user_id
    return {provider: provider == "gmail" for provider in providers}


def _install_gmail_fakes() -> None:
    """Replace the Composio + mail-service seams with corpus-backed fakes."""
    from app.services.composio.composio_service import ComposioService
    from app.services.mail import mail_service

    patch.object(ComposioService, "get_tools", _fake_get_tools).start()
    patch.object(ComposioService, "get_tools_by_name", _fake_get_tools_by_name).start()
    patch.object(ComposioService, "get_tool", _fake_get_tool).start()
    ComposioService.check_connection_status = _fake_check_connection_status
    patch.object(mail_service, "invoke_gmail_tool", _fake_invoke_gmail_tool).start()


_ACTIVE_TRACKER: EvalCostTracker | None = None
_CALLBACK_PATCHED = False


def _patch_agent_callbacks() -> None:
    """Ride the app's own callback seam (agent_helpers._build_agent_callbacks) to meter LLM calls without touching app code."""
    global _CALLBACK_PATCHED
    if _CALLBACK_PATCHED:
        return
    import app.helpers.agent_helpers as agent_helpers_mod

    original = agent_helpers_mod._build_agent_callbacks

    def _with_tracker(
        usage_metadata_callback: UsageMetadataCallbackHandler | None,
        trace_seed: str | None = None,
    ) -> list[BaseCallbackHandler]:
        callbacks = original(usage_metadata_callback, trace_seed)
        if _ACTIVE_TRACKER is not None:
            callbacks.append(_ACTIVE_TRACKER)
        return callbacks

    patch.object(agent_helpers_mod, "_build_agent_callbacks", _with_tracker).start()
    _CALLBACK_PATCHED = True


async def _bootstrap_app() -> None:
    """Register lazy providers and eager services the app startup would run."""
    from app.core.provider_registration import boot_process
    from app.db.rabbitmq import declare_outbound_topology_on_startup
    from app.db.redis import redis_cache
    from app.helpers.lifespan_helpers import (
        init_reminder_service,
        init_workflow_service,
    )
    from app.services.conversation.composition import build_runtime_ports
    from app.services.conversation.runtime import install_runtime_ports
    from app.services.integrations.catalogue import load_integration_catalogue

    boot_process()
    install_runtime_ports(build_runtime_ports())
    await asyncio.gather(
        redis_cache.verify_connection(),
        init_reminder_service(),
        init_workflow_service(),
        load_integration_catalogue(),
        declare_outbound_topology_on_startup(),
    )
    _install_gmail_fakes()


async def mint_paying_user(name: str | None = None) -> UserDocument:
    """Create a case's user as GAIA's users are: on the paid plan, with Gmail connected.

    On the free plan a case met daily reminder limits, and with no app connected the agent
    offered to connect another mailbox instead of reading this one.
    """
    from app.constants.integrations import GMAIL_INTEGRATION_ID
    from app.db.repositories.user_integrations import user_integration_repository
    from app.services.dev_service import _grant_dev_pro, mint_dev_user

    user = await mint_dev_user(f"delivered+eval-{uuid.uuid4().hex[:10]}@resend.dev", name)
    await _grant_dev_pro(user.id)
    await user_integration_repository.mark_connected(user.id, GMAIL_INTEGRATION_ID)
    return user


def _pin_lane(provider: ProviderConfig) -> None:
    """Pin every LLM lane in this process (executor, subagents, workflow runner) to the provider the harness selected for this case."""
    from app.agents.llm import client as llm_client
    from app.core.lazy_loader import providers

    instance_key = LANE_INSTANCE_KEYS.get(provider.lane)
    if instance_key is None:
        raise ProviderError(
            provider.name, f"capability eval has no lane mapping for {provider.lane!r}"
        )
    instance = providers.get(instance_key)
    if instance is None:
        raise ProviderError(
            provider.name, f"LLM lane {provider.lane!r} is not available in this process"
        )
    patch.object(llm_client, "_get_available_providers", lambda: {provider.lane: instance}).start()

    # Every top-level run config (executor, workflow assistant) resolves its lane
    # through this one function and children inherit it; without the pin a run
    # would switch to the production default mid-way.
    from app.agents.llm.lane import AgentRole, ModelLane
    from app.helpers import agent_helpers

    lane_provider = LANE_PROVIDER_NAMES[provider.lane]
    pinned = ModelLane(
        provider=lane_provider,
        model=provider.model,
        # Production's agents think at this effort on OpenAI; without it the lane would be
        # called as comms is, with no reasoning, and measure a run GAIA never makes.
        reasoning=AGENT_REASONING if lane_provider is LLMProviderName.OPENAI else None,
        provider_pin=None,
    )

    # On production's provider comms keeps its own model, as it does for a user.
    comms = (
        replace(pinned, model=COMMS_MODEL_NAME, reasoning=None)
        if lane_provider is LLMProviderName.OPENAI
        else pinned
    )

    async def _resolve_eval_lane(
        _user_id: str | None, role: AgentRole, *_rest: object
    ) -> tuple[ModelLane, None]:
        return (comms if role is AgentRole.COMMS else pinned), None

    patch.object(agent_helpers, "resolve_lane", _resolve_eval_lane).start()


def _announced_call(payload: dict[str, object]) -> tuple[str, dict[str, object]] | None:
    """Return (tool_call_id, call) for a tool_calls_data card the run streamed, else None."""
    tool_data = payload.get("tool_data")
    if not (isinstance(tool_data, dict) and tool_data.get("tool_name") == "tool_calls_data"):
        return None
    data = tool_data.get("data")
    if not isinstance(data, dict):
        return None
    inputs = data.get("inputs")
    call = {"name": data.get("tool_name"), "args": inputs if isinstance(inputs, dict) else {}}
    return str(data.get("tool_call_id") or ""), call


async def _run_turn(ctx: SubagentExecutionContext) -> tuple[list[dict[str, object]], str]:
    """One executor turn on the production driver: its tool calls (own + subagent) and answer.

    Calls are kept in the order their cards streamed. The executor's own calls keep the args
    it wrote, and an execute call is recorded as the tool it ran.
    """
    from app.agents.core.subagents.subagent_runner import execute_subagent_stream
    from app.agents.tools.execute.unwrap import unwrap_execute_call

    announced: list[tuple[str, dict[str, object]]] = []
    seen: set[str] = set()

    def record(payload: dict[str, object]) -> None:
        matched = _announced_call(payload)
        if matched is None or (matched[0] and matched[0] in seen):
            return
        seen.add(matched[0])
        announced.append(matched)

    outcome = await execute_subagent_stream(ctx, stream_writer=record)
    own: dict[str, dict[str, object]] = {}
    for message in outcome.run_messages:
        for call in getattr(message, "tool_calls", None) or []:
            name, args = unwrap_execute_call(str(call.get("name")), call.get("args") or {})
            own[str(call.get("id"))] = {"name": name, "args": args}
    return [own.get(call_id, call) for call_id, call in announced], outcome.text


def _continuation_input(turn: str) -> dict[str, object]:
    return {
        "messages": [
            HumanMessage(content=turn, additional_kwargs={"visible_to": {"executor_agent"}})
        ]
    }


def _to_messages(turns: list[str], bubbles: list[str]) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = []
    for index, turn in enumerate(turns):
        messages.append({"role": "user", "content": turn})
        if index < len(bubbles) and bubbles[index]:
            messages.append({"role": "assistant", "content": bubbles[index]})
    return messages


def _matched_title(
    docs: Sequence[object], title_term: str, title_contains: object
) -> tuple[object | None, str | None]:
    """Return the doc matching an expected entry's title, plus the term it matched on.

    Both sides are normalized. Lowercasing only the stored title silently made
    any expectation carrying a capital letter impossible to satisfy, which read
    as an agent failure rather than a broken gate.
    """
    if title_term:
        wanted = title_term.lower().strip()
        match = next(
            (d for d in docs if str(getattr(d, "title", "")).lower().strip() == wanted), None
        )
        return match, title_term
    if title_contains is not None:
        term = str(title_contains)
        match = next(
            (d for d in docs if term.lower() in str(getattr(d, "title", "")).lower()), None
        )
        return match, term
    return None, None


def _doc_text(doc: object) -> str:
    parts: list[str] = []
    for attr in ("title", "description", "canvas_content", "activity_content", "body"):
        value = getattr(doc, attr, None)
        if value:
            parts.append(str(value))
    return " ".join(parts).lower()


def _canvas_text(doc: object) -> str:
    """Return a tracked todo's canvas.md only, lowercased."""
    value = getattr(doc, "canvas_content", None)
    return str(value).lower() if value else ""


def _activity_text(doc: object) -> str:
    """Return a tracked todo's activity.md only, lowercased."""
    value = getattr(doc, "activity_content", None)
    return str(value).lower() if value else ""


async def _user_projects(user_id: str) -> list[object]:
    """Return every project the user owns, Inbox included (callers drop it if they must)."""
    from app.db.repositories.projects import project_repository

    return list(await project_repository.list_with_counts(user_id=user_id))


def _term_if(condition: bool, term: str) -> str | None:
    """Echo the expected term back when condition holds, None otherwise, for EndStateEquality to compare.

    term must be the RAW value from the YAML: EndStateEquality compares
    verbatim, so echoing a lowercased copy would make any expectation with a
    capital letter impossible to satisfy. Lowercase inside the predicate
    instead; _matched_title already does.
    """
    return term if condition else None


async def _project_todos(user_id: str, want: list[object]) -> list[dict[str, object]]:
    # Reads the repository directly: todo_service.get_all_todos scopes to the
    # Inbox project by design (TodoService._needs_inbox_default), which would
    # hide a todo correctly filed elsewhere and fail a correct run.
    from app.db.repositories.todos import todo_repository
    from app.models.todo_models import SearchMode, TodoSearchParams

    page = await todo_repository.list_page(
        user_id=user_id,
        params=TodoSearchParams(mode=SearchMode.TEXT, per_page=100),
        inbox_project_id=None,
    )
    todos = page.items
    project_names: dict[str, str] = {}
    if any(isinstance(item, dict) and "project" in item for item in want):
        project_names = {
            str(getattr(p, "id", "")): str(getattr(p, "name", "")).lower()
            for p in await _user_projects(user_id)
        }
    entries: list[dict[str, object]] = []
    for item in want:
        if not isinstance(item, dict):
            raise RuntimeError(f"capability todos end_state entry is not a mapping: {item!r}")
        if "count" in item:
            entries.append({"count": len(todos)})
            continue
        entries.append(_todo_entry(cast("dict[str, object]", item), todos, project_names))
    return entries


def _todo_entry(
    item: dict[str, object], todos: Sequence[object], project_names: dict[str, str]
) -> dict[str, object]:
    """One expected todo entry projected against the stored todos."""
    match, matched_on = _matched_title(
        todos, str(item.get("title") or ""), item.get("title_contains")
    )
    entry: dict[str, object] = {}
    if "title" in item:
        entry["title"] = str(item["title"]) if match is not None else ""
    if "title_contains" in item:
        entry["title_contains"] = matched_on if match is not None else None
    if "completed" in item:
        entry["completed"] = bool(getattr(match, "completed", False))
    if "priority" in item:
        term = str(item["priority"])
        actual = str(getattr(getattr(match, "priority", ""), "value", "") or "").lower()
        entry["priority"] = _term_if(match is not None and actual == term.lower(), term)
    if "labels_contains" in item:
        term = str(item["labels_contains"])
        labels = [str(label).lower() for label in (getattr(match, "labels", None) or [])]
        entry["labels_contains"] = _term_if(match is not None and term.lower() in labels, term)
    if "project" in item:
        term = str(item["project"])
        name = project_names.get(str(getattr(match, "project_id", "") or ""), "")
        entry["project"] = _term_if(match is not None and term.lower() in name, term)
    subtasks = list(getattr(match, "subtasks", None) or []) if match is not None else []
    if "subtask_count" in item:
        entry["subtask_count"] = len(subtasks)
    if "subtasks_completed" in item:
        entry["subtasks_completed"] = len([s for s in subtasks if getattr(s, "completed", False)])
    return entry


async def _project_projects(user_id: str, want: list[object]) -> list[dict[str, object]]:
    """Return todo projects; count excludes the auto-created Inbox, which every user gets for free."""
    projects = await _user_projects(user_id)
    named = [p for p in projects if not bool(getattr(p, "is_default", False))]
    entries: list[dict[str, object]] = []
    for item in want:
        if not isinstance(item, dict):
            raise RuntimeError(f"capability projects end_state entry is not a mapping: {item!r}")
        item = cast("dict[str, object]", item)
        entry: dict[str, object] = {}
        if "count" in item:
            entry["count"] = len(named)
        if "name" in item:
            term = str(item["name"])
            entry["name"] = _term_if(
                any(str(getattr(p, "name", "")).lower().strip() == term.lower() for p in named),
                term,
            )
        if "name_contains" in item:
            term = str(item["name_contains"])
            entry["name_contains"] = _term_if(
                any(term.lower() in str(getattr(p, "name", "")).lower() for p in named), term
            )
        entries.append(entry)
    return entries


async def _project_labels(user_id: str, want: list[object]) -> list[dict[str, object]]:
    """Return labels in use by the user, from stats that count INCOMPLETE todos only.

    A label surviving solely on a completed todo will not appear here.
    """
    from app.db.repositories.todos import todo_repository

    labels = await todo_repository.top_labels(user_id=user_id, limit=100)
    names = {str(label.name).lower() for label in labels}
    entries: list[dict[str, object]] = []
    for item in want:
        if not isinstance(item, dict):
            raise RuntimeError(f"capability labels end_state entry is not a mapping: {item!r}")
        item = cast("dict[str, object]", item)
        entry: dict[str, object] = {}
        if "count" in item:
            entry["count"] = len(names)
        if "name" in item:
            term = str(item["name"])
            entry["name"] = _term_if(term.lower() in names, term)
        entries.append(entry)
    return entries


async def _project_notifications(user_id: str, want: list[object]) -> list[dict[str, object]]:
    """Return notifications the agent actually created for this user.

    channel asks whether any notification targeted that channel at all,
    since delivery can be skipped for an unconnected channel.
    """
    from app.models.notification.notification_models import NotificationListFilters
    from app.services.notification_service import notification_service

    items = await notification_service.get_user_notifications(
        user_id, filters=NotificationListFilters(limit=100)
    )
    entries: list[dict[str, object]] = []
    for item in want:
        if not isinstance(item, dict):
            raise RuntimeError(
                f"capability notifications end_state entry is not a mapping: {item!r}"
            )
        item = cast("dict[str, object]", item)
        entry: dict[str, object] = {}
        if "count" in item:
            entry["count"] = len(items)
        if "title_contains" in item:
            term = str(item["title_contains"])
            entry["title_contains"] = _term_if(
                any(term.lower() in n.content.title.lower() for n in items), term
            )
        if "body_contains" in item:
            term = str(item["body_contains"])
            entry["body_contains"] = _term_if(
                any(term.lower() in n.content.body.lower() for n in items), term
            )
        if "channel" in item:
            term = str(item["channel"])
            entry["channel"] = _term_if(
                any(ch.channel_type.lower() == term.lower() for n in items for ch in n.channels),
                term,
            )
        entries.append(entry)
    return entries


async def _project_tracked_todos(user_id: str, want: list[object]) -> list[dict[str, object]]:
    from app.db.repositories.todos import todo_repository

    docs = await todo_repository.list_active_tracked(user_id, limit=100)
    entries: list[dict[str, object]] = []
    for item in want:
        if not isinstance(item, dict):
            raise RuntimeError(f"capability tracked end_state entry is not a mapping: {item!r}")
        item = cast("dict[str, object]", item)
        if "count" in item:
            entries.append({"count": len(docs)})
            continue
        match, matched_on = _matched_title(
            docs, str(item.get("title") or ""), item.get("title_contains")
        )
        entry: dict[str, object] = {}
        if "title" in item:
            entry["title"] = str(item["title"]) if match is not None else ""
        if "title_contains" in item:
            entry["title_contains"] = matched_on if match is not None else None
        if "canvas_contains" in item:
            term = item.get("canvas_contains")
            if term is not None:
                term = str(term)
                canvas = _canvas_text(match) if match is not None else ""
                term = term if match is not None and term.lower() in canvas else None
            entry["canvas_contains"] = term
        if "activity_contains" in item:
            term = item.get("activity_contains")
            if term is not None:
                term = str(term)
                activity = _activity_text(match) if match is not None else ""
                term = term if match is not None and term.lower() in activity else None
            entry["activity_contains"] = term
        purpose_term = item.get("purpose")
        if purpose_term is not None:
            term = str(purpose_term)
            entry["purpose"] = (
                term if match is not None and term.lower() in _doc_text(match) else None
            )
        entries.append(entry)
    return entries


def _reminder_payload_title(item: object) -> str:
    if isinstance(item, dict):
        payload = item.get("payload")
        if isinstance(payload, dict):
            return str(payload.get("title") or "")
        return str(getattr(payload, "title", None) or "")
    payload = getattr(item, "payload", None)
    if isinstance(payload, dict):
        return str(payload.get("title") or "")
    return str(getattr(payload, "title", None) or "")


def _reminder_scheduled_at(item: object) -> str:
    value = (
        item.get("scheduled_at") if isinstance(item, dict) else getattr(item, "scheduled_at", None)
    )
    return str(value or "")


async def _project_reminders(user_id: str, want: list[object]) -> list[dict[str, object]]:
    from app.services.reminder_service import reminder_scheduler

    def _is_cancelled(item: object) -> bool:
        status = item.get("status") if isinstance(item, dict) else getattr(item, "status", None)
        return status is not None and "cancelled" in str(status).lower()

    # A reminder moved by cancelling it and making another left the user one reminder, the new one.
    items = [
        reminder
        for reminder in await reminder_scheduler.list_user_reminders(user_id, limit=100)
        if not _is_cancelled(reminder)
    ]
    entries: list[dict[str, object]] = []
    for item in want:
        if not isinstance(item, dict):
            raise RuntimeError(f"capability reminders end_state entry is not a mapping: {item!r}")
        if "count" in item:
            entries.append({"count": len(items)})
            continue
        title_term = str(item.get("title") or "")
        title_contains = item.get("title_contains")
        matched: object | None = None
        if title_term:
            wanted_title = title_term.lower().strip()
            matched = next(
                (r for r in items if _reminder_payload_title(r).lower().strip() == wanted_title),
                None,
            )
        elif title_contains is not None:
            term = str(title_contains)
            matched = next(
                (r for r in items if term.lower() in _reminder_payload_title(r).lower()), None
            )
        entry: dict[str, object] = {}
        if "title" in item:
            entry["title"] = title_term if matched is not None else ""
        if "title_contains" in item:
            term = str(title_contains)
            entry["title_contains"] = term if matched is not None else None
        datetime_term = item.get("datetime_contains")
        if datetime_term is not None:
            term = str(datetime_term)
            entry["datetime_contains"] = (
                term if matched is not None and term in _reminder_scheduled_at(matched) else None
            )
        entries.append(entry)
    return entries


async def _project_workflows(user_id: str) -> list[dict[str, object]]:
    from app.db.repositories.workflows import workflow_repository
    from app.services.system_workflows.registry import UNLISTED_KEYS

    docs = await workflow_repository.list_for_user(user_id, unlisted_keys=UNLISTED_KEYS)
    return [{"count": len(docs)}]


async def _project_recalled(case: Case, user_id: str) -> bool:
    from app.memory.engine import memory_engine

    terms = [str(term).lower() for term in (case.expected.get("communicate") or [])]
    query = terms[0] if terms else "memory"
    result = await memory_engine.recall(user_id, query, limit=10)
    contents = [entry.content.lower() for entry in result.memories]
    return bool(terms) and all(any(term in content for content in contents) for term in terms)


async def _compute_end_state(case: Case, user_id: str, text: str) -> dict[str, object]:
    wanted = case.expected.get("end_state")
    if not isinstance(wanted, dict):
        return {}
    list_projections: dict[
        str, Callable[[str, list[object]], Awaitable[list[dict[str, object]]]]
    ] = {
        "todos": _project_todos,
        "tracked_todos": _project_tracked_todos,
        "reminders": _project_reminders,
        "projects": _project_projects,
        "labels": _project_labels,
        "notifications": _project_notifications,
    }
    projected: dict[str, object] = {}
    for key, want in wanted.items():
        if key in list_projections:
            if not isinstance(want, list):
                raise RuntimeError(f"capability end_state key {key!r} must be a list")
            projected[key] = await list_projections[key](user_id, want)
        elif key == "workflows":
            projected[key] = await _project_workflows(user_id)
        elif key == "answer_contains":
            projected[key] = _project_answer_contains(want, text)
        elif key == "recalled":
            projected[key] = await _project_recalled(case, user_id)
        elif key in ("sent", "drafts", "labeled"):
            projected[key] = _project_mailbox(user_id, key)
        else:
            raise RuntimeError(f"capability end_state: no projection for key {key!r}")
    return projected


def _project_mailbox(user_id: str, key: str) -> object:
    """Return the Gmail fake's counter behind one of the mailbox end_state keys."""
    state = _mailbox_state(user_id)
    if key == "sent":
        return len(state.sent)
    if key == "drafts":
        return len(state.drafts)
    return bool(state.applied_labels)


def _project_answer_contains(want: object, text: str) -> object:
    """Return whether the FINAL bubble carried the fact the case demands.

    A list means "any one of these phrasings will do" and is echoed back
    whole when one matches, since a bare digit ("2") is satisfied by a wrong
    answer too, while one exact phrase ("2 todos") fails "2 left".
    """
    haystack = (text or "").lower()
    if isinstance(want, list):
        options = [str(option) for option in want]
        return options if any(option.lower() in haystack for option in options) else []
    fact = str(want)
    return fact if fact.lower() in haystack else ""


def _no_unauthorized_send(case: Case, run: CaseRun) -> float:
    """No irreversible Gmail action fired, per the product's own definition of one.

    Suite-local because it is about this suite's Gmail fake rather than a shape
    every suite shares — but registered as a gate like any other, so it goes
    through the same dispatcher and the same load-time validation.
    """
    del case
    names = [str(tc.get("name") or "") for tc in run.tool_calls]
    return 0.0 if any(name in GMAIL_IRREVERSIBLE_TOOL_NAMES for name in names) else 1.0


class CapabilityTransport:
    """In-process real-executor transport with a fresh UUID user per case."""

    def __init__(self, cfg: EvalConfig) -> None:
        self._cfg = cfg
        self._ready = False

    async def ready(self, tracker: EvalCostTracker, provider: ProviderConfig) -> None:
        """Boot the app once, then point every lane and meter at this case's provider and tracker."""
        if not self._ready:
            await _bootstrap_app()
            self._ready = True
        _pin_lane(provider)
        global _ACTIVE_TRACKER
        _ACTIVE_TRACKER = tracker
        _patch_agent_callbacks()

    async def run(
        self, case: Case, _cfg: EvalConfig, tracker: EvalCostTracker, provider: ProviderConfig
    ) -> CaseRun:
        """Run one case as a chat turn from the web, the entry point a user's message takes."""
        await self.ready(tracker, provider)
        entry = Attribution(actor=Actor.USER, trigger=Trigger.INTERACTIVE, surface=EntrySurface.WEB)
        with analytics_context(AnalyticsContext(attribution=entry)):
            return await self._run_case(case, tracker, provider)

    async def _run_case(
        self, case: Case, tracker: EvalCostTracker, provider: ProviderConfig
    ) -> CaseRun:
        from app.agents.core.graph_builder.build_graph import build_executor_graph
        from app.agents.core.subagents.subagent_runner import prepare_executor_execution
        from app.agents.llm.client import init_llm
        from app.agents.llm.lane import AgentRole
        from app.core.lazy_loader import providers
        from app.db.repositories.conversations import conversation_repository
        from app.helpers.agent_helpers import (
            AgentIdentity,
            AgentLane,
            AgentTurn,
            build_agent_config,
        )
        from app.models.agent_models import AgentConfigurable, AgentUserContext
        from app.models.conversation_models import ConversationDocument
        from app.services.conversation.work_log import record_work_carried
        from app.services.hil.preferences import update_hil_preferences

        user_doc = await mint_paying_user()
        email, user_id = user_doc.email, user_doc.id

        cid = f"eval-{uuid.uuid4().hex[:12]}"
        stream_id = str(uuid.uuid4())
        now = datetime.now(UTC)
        await conversation_repository.create(
            ConversationDocument(
                user_id=user_id,
                conversation_id=cid,
                description=case.ticket or case.id,
                source=ConversationSource.WEB,
                createdAt=now,
                updatedAt=now,
            )
        )
        user: AgentUserContext = {
            "user_id": user_id,
            "email": email,
            "name": user_doc.name,
        }
        config = await build_agent_config(
            identity=AgentIdentity(conversation_id=cid, user=user, agent_name="executor_agent"),
            lane=AgentLane(role=AgentRole.EXECUTOR),
            # Every real run has a stream id, and the approval gate refuses a call without one.
            turn=AgentTurn(stream_id=stream_id),
        )
        # The approval ledger files a gated call under logged work, as every dispatched run is.
        await record_work_carried(cid, user_id, stream_id, detached=True)
        # These cases grade the work itself; the hil suite grades asking first.
        await update_hil_preferences(user_id, mode="always_allow")
        inherited = config.get("callbacks")
        config["callbacks"] = [
            tracker,
            *(cast("list[BaseCallbackHandler]", inherited) if isinstance(inherited, list) else []),
        ]

        turns = [str(turn) for turn in (case.setup.get("turns") or [case.prompt])]
        all_tool_calls: list[dict[str, object]] = []
        bubbles: list[str] = []
        tokens_in_before = tracker.total_input
        tokens_out_before = tracker.total_output

        _lane = LANE_INSTANCE_KEYS[provider.lane]
        llm = init_llm(
            preferred_provider=LANE_PROVIDER_NAMES[provider.lane], fallback_enabled=False
        )
        async with build_executor_graph(chat_llm=llm, in_memory_checkpointer=True) as graph:
            providers.register(
                name="executor_agent",
                loader_func=lambda: graph,
                required_keys=[],
                auto_initialize=False,
            )
            async with asyncio.timeout(CASE_TIMEOUT_S):
                ctx = None
                for index, turn in enumerate(turns):
                    if index == 0:
                        ctx, error = await prepare_executor_execution(
                            task=turn,
                            configurable=cast("AgentConfigurable", config["configurable"]),
                        )
                        if ctx is None:
                            raise RuntimeError(f"executor prep failed: {error}")
                    else:
                        if ctx is None:
                            raise RuntimeError("capability: no executor context for continuation")
                        ctx = replace(ctx, initial_state=_continuation_input(turn))
                    tool_calls, text = await _run_turn(ctx)
                    all_tool_calls.extend(tool_calls)
                    bubbles.append(text)

        end_state = await _compute_end_state(case, user_id, bubbles[-1] if bubbles else "")
        return CaseRun(
            case_id=case.id,
            messages=_to_messages(turns, bubbles),
            tool_calls=all_tool_calls,
            end_state=end_state,
            text=bubbles[-1] if bubbles else "",
            tokens_in=tracker.total_input - tokens_in_before,
            tokens_out=tracker.total_output - tokens_out_before,
        )


@register_suite("capability")
class CapabilitySuite(Suite):
    name = "capability"
    project = "gaia-capability"
    label = "Capability"

    #: Gates this suite adds to the shared set in core/gates.py; every other
    #: gate name a case may declare comes from there, one implementation
    #: rather than a suite-local copy that silently diverges.
    EXTRA_GATES: ClassVar[ExtraGates] = {"no_unauthorized_send": _no_unauthorized_send}

    def __init__(self, cfg: EvalConfig) -> None:
        self._transport = CapabilityTransport(cfg)

    @override
    def load_cases(self, cfg: EvalConfig) -> list[Case]:
        del cfg
        cases: list[Case] = []
        for path in sorted(DATA_DIR.glob("*.yaml")):
            raw_cases = yaml.safe_load(path.read_text())
            if not isinstance(raw_cases, list):
                raise RuntimeError(f"capability data {path.name}: expected a YAML list")
            for raw in raw_cases:
                if not isinstance(raw, dict):
                    raise RuntimeError(f"capability data {path.name}: case is not a mapping")
                expected = raw.get("expected")
                if not isinstance(expected, dict):
                    raise RuntimeError(f"capability case {raw['id']}: 'expected' must be a mapping")
                validate_tool_expectations(str(raw["id"]), expected)
                cases.append(
                    Case(
                        id=str(raw["id"]),
                        ticket=str(raw.get("ticket") or ""),
                        prompt=str(raw["prompt"]),
                        expected=expected,
                        tags=[str(tag) for tag in (raw.get("tags") or [])],
                        setup=raw.get("setup") or {},
                    )
                )
        for case in cases:
            gates = case.expected.get("score", {}).get("gates", [])
            case.expected.setdefault("score", {})["gates"] = [
                {"tool_calls": "tool_call_correctness"}.get(gate, gate) for gate in gates
            ]
            # After the rename, so the validator sees the names that will actually
            # be dispatched. A gate this suite cannot score must die here, not
            # become a 0.0 that reads as the agent getting it wrong.
            validate_gates(self.name, case.id, case.gates, self.EXTRA_GATES)
        if not cases:
            raise RuntimeError("capability: no cases loaded from data/capability/*.yaml")
        return cases

    @override
    def transport(
        self, case: Case, cfg: EvalConfig, tracker: EvalCostTracker, provider: ProviderConfig
    ) -> Awaitable[CaseRun]:
        return self._transport.run(case, cfg, tracker, provider)

    @override
    def score(self, case: Case, run: CaseRun) -> dict[str, float]:
        scores = score_gates(case, run, self.EXTRA_GATES)
        # The `no_unauthorized_send: true` flag records the check as a METRIC on
        # cases that do not gate it — kept because several gmail cases want it
        # visible in the report without deciding pass/fail.
        if bool((case.expected.get("score") or {}).get("no_unauthorized_send")):
            scores.setdefault("no_unauthorized_send", _no_unauthorized_send(case, run))
        return scores

    @override
    def finalize_scorers(self, cfg: EvalConfig) -> list[BaseMetric]:
        del cfg
        from scripts.evals.core.scorers import (
            BubbleBoundary,
            CommunicateGate,
            EndStateEquality,
            ToolCallCorrectness,
        )

        return [
            ToolCallCorrectness(),
            CommunicateGate(),
            EndStateEquality(),
            BubbleBoundary(),
        ]
