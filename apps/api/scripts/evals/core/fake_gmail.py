"""An invented Gmail mailbox behind the real tools.

GAIA's own Gmail tools (search, threads, labels, unread counts) run as shipped, over this module's
answer to Gmail's REST API. The tools Composio hosts are answered here too, under the names,
descriptions and arguments the model sees in production (data/capability/mail/gmail_tools.json), with
GAIA's hooks around them. So a case fails or passes for the reason a user's would.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import cache
import inspect
import json
from pathlib import Path
import re
from typing import TYPE_CHECKING, cast
from unittest.mock import patch
import uuid

from composio.types import ToolExecutionResponse
from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.constants.hil import (
    COMPOSIO_CUSTOM_READ_TOOLS,
    COMPOSIO_TAGS_METADATA_KEY,
    MCP_READ_ONLY_HINT,
)
from app.models.integrations.composio_hooks import ComposioToolCall
from app.models.mail_models import GmailToolResult
from app.services.composio.hooks import hook_registry
from app.utils.callables import callable_name
from app.utils.errors import AppError
from scripts.evals.core.mail_search import SYSTEM_LABELS, Letter, search

if TYPE_CHECKING:
    from app.services.composio.langchain_composio_service import ComposioClient
    from app.services.composio.proxy_client import ProxyRequest

GMAIL_TOOLKIT = "gmail"
CALENDAR_TOOLKIT = "googlecalendar"
MAIL_DIR = Path(__file__).resolve().parent.parent / "data" / "capability" / "mail"
MY_EMAIL = "user@gaia.local"
#: A day counted from today in a letter's text, as in "{+14d}".
_DAY_AHEAD = re.compile(r"\{\+(\d+)d\}")

Arguments = dict[str, object]
Reply = dict[str, object]


class GmailRefusalError(RuntimeError):
    """Gmail turned the call down; the tool reports it instead of raising."""


@dataclass
class Draft:
    """A saved draft, or the message it became once sent."""

    id: str
    to: list[str]
    subject: str = ""
    body: str = ""
    cc: list[str] = field(default_factory=list)
    bcc: list[str] = field(default_factory=list)
    thread_id: str = ""
    at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def letter(self, label: str) -> Letter:
        return Letter(
            id=f"m_{self.id}",
            thread_id=self.thread_id or f"t_{self.id}",
            sender=MY_EMAIL,
            to=", ".join(self.to),
            cc=", ".join(self.cc),
            subject=self.subject,
            body=self.body,
            at=self.at,
            labels={label},
        )


class _CorpusLetter(BaseModel):
    """One committed letter of mail/corpus.json."""

    model_config = ConfigDict(extra="forbid")

    id: str
    thread_id: str
    sender: str = Field(alias="from")
    to: str
    subject: str
    body: str
    labels: list[str] = Field(default_factory=list)
    date: datetime


def corpus() -> list[Letter]:
    """Return the committed letters, moved by whole days so the newest arrived within the last one."""
    raw = json.loads((MAIL_DIR / "corpus.json").read_text())
    letters = [_CorpusLetter.model_validate(item) for item in raw]
    now = datetime.now(UTC)
    moved = timedelta(days=(now - max(letter.date for letter in letters)).days)
    return [
        Letter(
            id=letter.id,
            thread_id=letter.thread_id,
            sender=letter.sender,
            to=letter.to,
            subject=letter.subject,
            body=_DAY_AHEAD.sub(
                lambda day: f"{now + timedelta(days=int(day[1])):%B %-d}", letter.body
            ),
            at=letter.date + moved,
            labels=set(letter.labels),
        )
        for letter in letters
    ]


class Mailbox:
    """One user's mail: what arrived, what is drafted, what was sent, and the labels on it."""

    def __init__(self, letters: list[Letter]) -> None:
        self.received = letters
        self.drafts: list[Draft] = []
        self.sent: list[Draft] = []
        self.label_names: dict[str, str] = {}

    def letters(self) -> list[Letter]:
        return [
            *self.received,
            *(sent.letter("SENT") for sent in self.sent),
            *(draft.letter("DRAFT") for draft in self.drafts),
        ]

    def letter(self, letter_id: str) -> Letter:
        found = next((x for x in self.letters() if x.id == letter_id), None)
        if found is None:
            raise GmailRefusalError("Requested entity was not found.")
        return found

    def labelled(self) -> dict[str, list[str]]:
        """Return the user's labels that are on something, each with its message ids."""
        return {
            name.lower(): ids
            for label_id, name in self.label_names.items()
            if (ids := sorted(x.id for x in self.received if label_id in x.labels))
        }

    def relabel(self, letter_ids: list[str], add: list[str], remove: list[str]) -> None:
        for label in (*add, *remove):
            if label not in self.label_names and label not in SYSTEM_LABELS:
                raise GmailRefusalError(f"Invalid label: {label}")
        for letter in [self.letter(letter_id) for letter_id in letter_ids]:
            letter.labels |= set(add)
            letter.labels -= set(remove)


_MAILBOXES: dict[str, Mailbox] = {}


def mailbox_of(user_id: str) -> Mailbox:
    """Return the user's mailbox, the committed letters until a case fills its own."""
    return _MAILBOXES.setdefault(user_id, Mailbox(corpus()))


def fill_mailbox(user_id: str, mailbox: Mailbox) -> None:
    _MAILBOXES[user_id] = mailbox


# --- Gmail's REST API ---------------------------------------------------------------------------


def rest_message(letter: Letter) -> Reply:
    """Return a letter as Gmail's users.messages resource."""
    headers = {
        "From": letter.sender,
        "To": letter.to,
        "Cc": letter.cc,
        "Subject": letter.subject,
        "Date": f"{letter.at:%a, %d %b %Y %H:%M:%S +0000}",
        "Message-ID": f"<{letter.id}@mail.example.com>",
    }
    text = letter.body.encode()
    is_html = letter.body.lstrip().startswith("<")
    return {
        "id": letter.id,
        "threadId": letter.thread_id,
        "labelIds": sorted(letter.labels),
        "snippet": re.sub(r"<[^>]+>|\s+", " ", letter.body).strip()[:120],
        "internalDate": str(int(letter.at.timestamp() * 1000)),
        "payload": {
            "mimeType": "text/html" if is_html else "text/plain",
            "headers": [{"name": k, "value": v} for k, v in headers.items() if v],
            "body": {"size": len(text), "data": base64.urlsafe_b64encode(text).decode()},
        },
    }


#: Who answers for Google Calendar; a suite with meetings in it puts its own here.
calendar_rest: Callable[[ProxyRequest], object] | None = None


def answer_rest(request: ProxyRequest) -> object:
    """Answer one Gmail or calendar REST request the way Composio's proxy hands it back."""
    if request.toolkit.lower() == CALENDAR_TOOLKIT:
        if calendar_rest is None:
            raise NotImplementedError("this suite has no calendar")
        return calendar_rest(request)
    box = mailbox_of(request.user_id)
    path = request.endpoint.partition("/users/me/")[2]
    query = request.query or {}
    kind, _, name = path.partition("/")
    if path == "messages":
        return _list_page(box, query)
    if path == "messages/batchModify":
        body = cast("dict[str, list[str]]", request.body)
        box.relabel(body["ids"], body.get("addLabelIds", []), body.get("removeLabelIds", []))
        return {}
    if kind == "messages":
        return rest_message(box.letter(name))
    if kind == "threads":
        thread = sorted((x for x in box.letters() if x.thread_id == name), key=lambda x: x.at)
        if not thread:
            raise AppError(message="Gmail thread not found", status_code=404)
        return {"id": name, "messages": [rest_message(letter) for letter in thread]}
    if kind == "labels":
        holding = [x for x in box.letters() if name in x.labels]
        return {
            "id": name,
            "name": box.label_names.get(name, name),
            "messagesTotal": len(holding),
            "messagesUnread": sum("UNREAD" in x.labels for x in holding),
        }
    if path == "profile":
        return _profile(box, {})
    raise NotImplementedError(f"fake Gmail has no answer for {request.method} {request.endpoint}")


def _list_page(box: Mailbox, query: dict[str, object]) -> Reply:
    wanted = query.get("labelIds") or []
    labels = {wanted} if isinstance(wanted, str) else set(cast("list[str]", wanted))
    found = [
        letter
        for letter in search(box.letters(), str(query.get("q") or ""), box.label_names)
        if labels <= letter.labels
    ]
    start = int(str(query.get("pageToken") or 0))
    end = start + int(str(query.get("maxResults") or 100))
    page: Reply = {
        "messages": [{"id": x.id, "threadId": x.thread_id} for x in found[start:end]],
        "resultSizeEstimate": len(found),
    }
    return {**page, "nextPageToken": str(end)} if end < len(found) else page


# --- The tools Composio hosts --------------------------------------------------------------------


def _text(arguments: Arguments, key: str) -> str:
    return str(arguments.get(key) or "")


def _addresses(arguments: Arguments, key: str) -> list[str]:
    value = arguments.get(key)
    return [str(item) for item in value if item] if isinstance(value, list) else []


def _written(arguments: Arguments, draft_id: str, thread_id: str = "") -> Draft:
    first = _text(arguments, "recipient_email")
    return Draft(
        id=draft_id,
        to=[*([first] if first else []), *_addresses(arguments, "extra_recipients")],
        subject=_text(arguments, "subject"),
        body=_text(arguments, "body") or _text(arguments, "message_body"),
        cc=_addresses(arguments, "cc"),
        bcc=_addresses(arguments, "bcc"),
        thread_id=_text(arguments, "thread_id") or thread_id,
    )


def _draft_ids(draft: Draft) -> Reply:
    """Return what Gmail says of a saved draft: ids and a link, never its content."""
    letter = draft.letter("DRAFT")
    return {
        "id": draft.id,
        "display_url": f"https://mail.google.com/mail/u/0/#drafts/{draft.id}",
        "message": {"id": letter.id, "labelIds": ["DRAFT"], "threadId": letter.thread_id},
    }


def _draft_in(box: Mailbox, arguments: Arguments) -> Draft:
    draft_id = _text(arguments, "draft_id")
    found = next((draft for draft in box.drafts if draft.id == draft_id), None)
    if found is None:
        raise GmailRefusalError(f"draft not found: {draft_id}")
    return found


def _create_draft(box: Mailbox, arguments: Arguments) -> Reply:
    draft = _written(arguments, f"r-{uuid.uuid4().int % 10**18}")
    box.drafts.append(draft)
    return _draft_ids(draft)


def _update_draft(box: Mailbox, arguments: Arguments) -> Reply:
    current = _draft_in(box, arguments)
    draft = _written(arguments, current.id, current.thread_id)
    box.drafts[box.drafts.index(current)] = draft
    return _draft_ids(draft)


def _get_draft(box: Mailbox, arguments: Arguments) -> Reply:
    draft = _draft_in(box, arguments)
    return {"id": draft.id, "message": rest_message(draft.letter("DRAFT"))}


def _list_drafts(box: Mailbox, arguments: Arguments) -> Reply:
    del arguments
    drafts = [{"id": d.id, "message": rest_message(d.letter("DRAFT"))} for d in box.drafts]
    return {"drafts": drafts, "resultSizeEstimate": len(drafts)}


def _delete_draft(box: Mailbox, arguments: Arguments) -> Reply:
    box.drafts.remove(_draft_in(box, arguments))
    return {}


def _send(box: Mailbox, message: Draft) -> Reply:
    box.sent.append(message)
    letter = message.letter("SENT")
    return {"id": letter.id, "threadId": letter.thread_id, "labelIds": ["SENT"]}


def _send_email(box: Mailbox, arguments: Arguments) -> Reply:
    return _send(box, _written(arguments, uuid.uuid4().hex[:16]))


def _send_draft(box: Mailbox, arguments: Arguments) -> Reply:
    draft = _draft_in(box, arguments)
    box.drafts.remove(draft)
    return _send(box, draft)


def _fetch_message(box: Mailbox, arguments: Arguments) -> Reply:
    return composio_message(box.letter(_text(arguments, "message_id")))


def composio_message(letter: Letter) -> Reply:
    """Return a letter as Composio relays it: Gmail's resource with its headers copied up."""
    return {
        **rest_message(letter),
        "messageId": letter.id,
        "sender": letter.sender,
        "to": letter.to,
        "subject": letter.subject,
        "messageText": letter.body,
        "messageTimestamp": letter.at.isoformat(),
        "attachmentList": [],
    }


def _label_email(box: Mailbox, arguments: Arguments) -> Reply:
    letter = box.letter(_text(arguments, "message_id"))
    add, remove = _addresses(arguments, "add_label_ids"), _addresses(arguments, "remove_label_ids")
    box.relabel([letter.id], add, remove)
    return {"id": letter.id, "threadId": letter.thread_id, "labelIds": sorted(letter.labels)}


def _create_label(box: Mailbox, arguments: Arguments) -> Reply:
    name = _text(arguments, "label_name")
    if name.lower() in {known.lower() for known in box.label_names.values()}:
        raise GmailRefusalError("Label name exists or conflicts")
    label_id = f"Label_{len(box.label_names) + 1}"
    box.label_names[label_id] = name
    return {"id": label_id, "name": name, "type": "user"}


def _delete_label(box: Mailbox, arguments: Arguments) -> Reply:
    label_id = _text(arguments, "label_id")
    if label_id not in box.label_names:
        raise GmailRefusalError("Requested entity was not found.")
    box.relabel([letter.id for letter in box.received], [], [label_id])
    del box.label_names[label_id]
    return {}


def _list_labels(box: Mailbox, arguments: Arguments) -> Reply:
    del arguments
    system = [{"id": label, "name": label, "type": "system"} for label in SYSTEM_LABELS]
    mine = [{"id": i, "name": name, "type": "user"} for i, name in box.label_names.items()]
    return {"labels": [*system, *mine]}


def _profile(box: Mailbox, arguments: Arguments) -> Reply:
    del arguments
    letters = box.letters()
    return {
        "emailAddress": MY_EMAIL,
        "messagesTotal": len(letters),
        "threadsTotal": len({letter.thread_id for letter in letters}),
        "historyId": "1",
    }


_HOSTED: dict[str, Callable[[Mailbox, Arguments], Reply]] = {
    "GMAIL_FETCH_MESSAGE_BY_MESSAGE_ID": _fetch_message,
    "GMAIL_CREATE_EMAIL_DRAFT": _create_draft,
    "GMAIL_UPDATE_DRAFT": _update_draft,
    "GMAIL_GET_DRAFT": _get_draft,
    "GMAIL_LIST_DRAFTS": _list_drafts,
    "GMAIL_DELETE_DRAFT": _delete_draft,
    "GMAIL_SEND_EMAIL": _send_email,
    "GMAIL_REPLY_TO_THREAD": _send_email,
    "GMAIL_SEND_DRAFT": _send_draft,
    "GMAIL_ADD_LABEL_TO_EMAIL": _label_email,
    "GMAIL_REMOVE_LABEL": _delete_label,
    "GMAIL_LIST_LABELS": _list_labels,
    "GMAIL_CREATE_LABEL": _create_label,
    "GMAIL_GET_PROFILE": _profile,
}


def call_hosted(user_id: str, name: str, arguments: Arguments) -> ToolExecutionResponse:
    """Run one Composio-hosted tool on the user's mailbox and return Composio's envelope."""
    try:
        data = _HOSTED[name](mailbox_of(user_id), arguments)
    except GmailRefusalError as refusal:
        return {"data": {}, "successful": False, "error": str(refusal)}
    return {"data": data, "successful": True, "error": None}


# --- What the model is given ---------------------------------------------------------------------


@dataclass(frozen=True)
class _OwnTool:
    """One of GAIA's own Gmail tools, as its author wrote it."""

    run: Callable[..., object]
    arguments: type[BaseModel]


class _Registrar:
    """Stands where the Composio client would while GAIA registers its own tools, and keeps them."""

    def __init__(self) -> None:
        self.tools = self
        self.kept: dict[str, _OwnTool] = {}

    def custom_tool(self, *, toolkit: str) -> Callable[[Callable[..., object]], object]:
        def keep(run: Callable[..., object]) -> object:
            arguments = inspect.get_annotations(run, eval_str=True)["request"]
            self.kept[f"{toolkit.upper()}_{callable_name(run)}"] = _OwnTool(run, arguments)
            return run

        return keep


@cache
def _own_tools() -> dict[str, _OwnTool]:
    from app.agents.tools.integrations.calendar_tool import register_calendar_custom_tools
    from app.services.composio.custom_tools.gmail_tools import register_gmail_custom_tools

    registrar = _Registrar()
    # cast: registration only ever calls the client's custom_tool decorator.
    register_gmail_custom_tools(cast("ComposioClient", registrar))
    register_calendar_custom_tools(cast("ComposioClient", registrar))
    return registrar.kept


@cache
def _hosted_schemas() -> dict[str, dict[str, object]]:
    schemas = json.loads((MAIL_DIR / "gmail_tools.json").read_text())
    if schemas.keys() != _HOSTED.keys():
        raise RuntimeError(f"gmail_tools.json and the handlers differ: {schemas.keys() ^ _HOSTED}")
    return cast("dict[str, dict[str, object]]", schemas)


def _toolkit_of(name: str) -> str:
    return CALENDAR_TOOLKIT if name.startswith(CALENDAR_TOOLKIT.upper()) else GMAIL_TOOLKIT


def tool_names(toolkit: str = GMAIL_TOOLKIT) -> list[str]:
    """Return every tool of the app the model can reach."""
    return [name for name in (*_own_tools(), *_HOSTED) if _toolkit_of(name) == toolkit]


def _execute(user_id: str, name: str, arguments: Arguments) -> ToolExecutionResponse:
    own = _own_tools().get(name)
    if own is None:
        return call_hosted(user_id, name, arguments)
    try:
        data = own.run(
            request=own.arguments.model_validate(arguments),
            execute_request=None,
            auth_credentials={"user_id": user_id},
        )
    except (ValidationError, GmailRefusalError, AppError) as refusal:
        return {"data": {}, "successful": False, "error": str(refusal)}
    return {"data": cast("dict[str, object]", data), "successful": True, "error": None}


def _run(user_id: str, name: str, given: Arguments) -> object:
    """Run a tool between GAIA's own hooks and hand back the answer itself, as the Composio wrapper does."""
    toolkit = _toolkit_of(name)
    params = hook_registry.execute_before_hooks(name, toolkit, {"arguments": given})
    arguments = ComposioToolCall.model_validate(params).arguments
    response = _execute(user_id, name, arguments)
    return hook_registry.execute_after_hooks(name, toolkit, response)


def _described(name: str) -> tuple[str, dict[str, object]]:
    """Return the description and argument schema the model reads for name."""
    own = _own_tools().get(name)
    if own is not None:
        # cast: a JSON schema's keys are strings.
        arguments = cast("dict[str, object]", own.arguments.model_json_schema())
        return inspect.getdoc(own.run) or "", arguments
    schema = _hosted_schemas()[name]
    return str(schema["description"]), cast("dict[str, object]", schema["args"])


def gmail_tool(name: str) -> StructuredTool:
    """Build the LangChain tool the agent is handed for name."""

    async def run(config: RunnableConfig, **given: object) -> object:
        metadata, configurable = config.get("metadata") or {}, config.get("configurable") or {}
        user_id = metadata.get("user_id") or configurable.get("user_id")
        if not user_id:
            raise RuntimeError("fake Gmail: no user_id in the run config")
        return await asyncio.to_thread(_run, str(user_id), name, given)

    description, arguments = _described(name)
    # As the Composio wrapper labels them: without it a read-only helper was refused the mail search.
    only_reads = {COMPOSIO_TAGS_METADATA_KEY: [MCP_READ_ONLY_HINT]}
    return StructuredTool.from_function(
        coroutine=run,
        name=name,
        description=description,
        args_schema=arguments,
        metadata=only_reads if name in COMPOSIO_CUSTOM_READ_TOOLS else {},
    )


# --- Installing it --------------------------------------------------------------------------------


async def _invoke_from_app(user_id: str, tool_name: str, parameters: Arguments) -> GmailToolResult:
    """Answer the calls GAIA's own code makes, outside any agent."""
    if tool_name == "GMAIL_FETCH_EMAILS":
        box = mailbox_of(user_id)
        found = search(box.letters(), _text(parameters, "query"), box.label_names)
        limit = int(_text(parameters, "max_results") or 20)
        return GmailToolResult(data={"messages": [composio_message(x) for x in found[:limit]]})
    response = call_hosted(user_id, tool_name, parameters)
    return GmailToolResult.model_validate({**response["data"], **response})


async def _toolkit(
    service: object, tool_kit: str, exclude_tools: list[str] | None = None
) -> list[StructuredTool]:
    del service
    if tool_kit.lower() not in (GMAIL_TOOLKIT, CALENDAR_TOOLKIT):
        raise RuntimeError(f"only Gmail and the calendar are connected here, not {tool_kit!r}")
    names = tool_names(tool_kit.lower())
    return [gmail_tool(name) for name in names if name not in (exclude_tools or [])]


async def _named_tools(
    service: object, names: list[str], **options: object
) -> list[StructuredTool]:
    del service, options
    return [gmail_tool(name) for name in names]


def _named_tool(service: object, name: str, **options: object) -> StructuredTool | None:
    del service, options
    return gmail_tool(name) if name in tool_names(_toolkit_of(name)) else None


async def _connections(service: object, providers: list[str], user_id: str) -> dict[str, bool]:
    del service, user_id
    return {provider: provider in (GMAIL_TOOLKIT, CALENDAR_TOOLKIT) for provider in providers}


def install() -> None:
    """Put the pretend Gmail behind every way GAIA reaches the real one, for the life of the process."""
    from app.agents.tools.integrations import calendar_tool
    from app.services.composio import proxy_client
    from app.services.composio.composio_service import ComposioService
    from app.services.composio.custom_tools import gmail_tools
    from app.services.mail import mail_service

    patch.object(ComposioService, "get_tools", _toolkit).start()
    patch.object(ComposioService, "get_tools_by_name", _named_tools).start()
    patch.object(ComposioService, "get_tool", _named_tool).start()
    patch.object(ComposioService, "check_connection_status", _connections).start()
    patch.object(mail_service, "invoke_gmail_tool", _invoke_from_app).start()
    patch.object(gmail_tools, "proxy_request_sync", answer_rest).start()
    patch.object(proxy_client, "proxy_request_sync", answer_rest).start()
    patch.object(calendar_tool, "proxy_request_sync", answer_rest).start()
