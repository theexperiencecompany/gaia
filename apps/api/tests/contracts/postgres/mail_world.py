"""A pretend Gmail and a scripted model for followed mail threads; everything between them is real."""

from __future__ import annotations

import base64
from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import count
from unittest.mock import patch

from app.agents.tools.execute.dispatch import ToolExecutionResult
from app.constants.desk_buckets import DeskBucket
from app.constants.hil import GMAIL_SEND_DRAFT_TOOL
from app.constants.mail_groups import ReplyKind
from app.constants.mail_threads import (
    GMAIL_CREATE_DRAFT_TOOL,
    GMAIL_DELETE_DRAFT_TOOL,
    GMAIL_UPDATE_DRAFT_TOOL,
)
from app.models.execute_models import DispatchError, DispatchErrorKind
from app.models.inbox_desk_models import DeskReport, SortedMail
from app.models.mail_thread_models import DraftChange, MailDecision, ReplyNeeds, ThreadState
from app.services import checked_call
from app.services.composio.account_scope import current_selection
from app.services.composio.custom_tools.gmail_constants import GMAIL_TOOLKIT
from app.services.composio.proxy_client import ProxyRequest
from app.services.mail import mailbox_reader, thread_reader
from app.services.mail.email_verdict import EmailVerdict
from app.services.tasks.jobs import shape
from app.services.tasks.jobs.inbox_desk import judging
from app.services.tasks.jobs.mail_thread import sending
from app.utils.errors import create_error

OWNER = "me@acme.dev"
PRIYA = "Priya <priya@lakeside.in>"

_NOTHING_MORE = MailDecision(
    state=ThreadState.NEEDS_REPLY,
    act_by=None,
    known="",
    reply_needs=ReplyNeeds.NOTHING,
    times_offered=[],
    draft=DraftChange.KEEP,
    write_to="",
    draft_text="",
    commits=False,
    reply_kind=ReplyKind.OTHER,
    announced_but_missing="",
    question="",
    happened="Priya wants the floor plan.",
    send_question="Send it to her?",
    choices=[],
    because="",
    their_words="",
    facts=[],
    tell_now=False,
    message="",
    waiting_for="your answer to Priya",
    now_true="Priya asked for the floor plan; you owe her an answer.",
    log="Read Priya's mail",
    work="",
)


def decision(**said: object) -> MailDecision:
    """Return what the model says of a thread, changed as given; one that owes a reply gets a draft or a question."""
    owes_a_draft = said.keys().isdisjoint({"state", "draft", "question"})
    drafted = {"draft": DraftChange.WRITE, "draft_text": "Here it is."} if owes_a_draft else {}
    asks = {"reply_needs": ReplyNeeds.THEIR_ANSWER} if "question" in said else {}
    return MailDecision.model_validate({**_NOTHING_MORE.model_dump(), **drafted, **asks, **said})


@dataclass
class Mailbox:
    """One user's Gmail as the mail code sees it, and every write made to it."""

    threads: dict[str, list[dict[str, object]]] = field(default_factory=dict)
    writes: list[tuple[str, dict[str, object]]] = field(default_factory=list)
    #: What the model answers next; the last one stands.
    says: list[MailDecision | Exception] = field(default_factory=list)
    #: What it answers about a morning's mail: each account's threads, then the report.
    sorts: list[SortedMail] = field(default_factory=list)
    reports: list[DeskReport] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)
    #: The tools the user wants to be asked before.
    asks_before: set[str] = field(default_factory=set)
    #: Called while the model thinks, and after a write lands before the job hears of it.
    while_it_thinks: Callable[[], Awaitable[None]] | None = None
    after_write: Callable[[], None] | None = None
    #: How Gmail refuses every write, when it does.
    fails_with: DispatchErrorKind | None = None
    searches: list[str] = field(default_factory=list)
    #: Whose Gmail was asked for, and as which connected account.
    asked_as: set[tuple[str, str | None]] = field(default_factory=set)
    #: The connected account a thread is in, when the user has several; and those that fail.
    account_of: dict[str, str] = field(default_factory=dict)
    broken: set[str] = field(default_factory=set)
    judged_for: set[tuple[str, str | None]] = field(default_factory=set)
    #: Which of Gmail's formats each message was read in.
    read_as: dict[str, set[str]] = field(default_factory=dict)
    #: Gmail answers nothing.
    unreadable: bool = False
    #: What the email verdict says of a message; "reply" unless said here.
    buckets: dict[str, DeskBucket | None] = field(default_factory=dict)
    _ids: count[int] = field(default_factory=lambda: count(1))

    def receive(
        self,
        thread: str,
        at: datetime,
        *,
        sender: str = PRIYA,
        labels: tuple[str, ...] = ("INBOX",),
        body: str = "Can you send the floor plan?",
        headers: dict[str, str] | None = None,
    ) -> str:
        """Put a message on a thread and return its id."""
        id_ = f"m{next(self._ids)}"
        to = OWNER if "SENT" not in labels else PRIYA
        named = {"From": sender, "To": to, "Subject": "Floor plan", **(headers or {})}
        self.threads.setdefault(thread, []).append(
            {
                "id": id_,
                "threadId": thread,
                "labelIds": list(labels),
                "internalDate": str(int(at.astimezone(UTC).timestamp() * 1000)),
                "snippet": body,
                "payload": {
                    "mimeType": "text/plain",
                    "headers": [{"name": name, "value": value} for name, value in named.items()],
                    "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()},
                },
            }
        )
        return id_

    def send(self, thread: str, at: datetime, body: str = "Here it is.") -> str:
        """Have the user send a message themselves."""
        return self.receive(thread, at, sender=OWNER, labels=("SENT",), body=body)

    def drafts(self, thread: str) -> list[dict[str, object]]:
        return [m for m in self.threads.get(thread, []) if "DRAFT" in _labels(m)]

    def edit_draft(self, thread: str) -> None:
        """Change the draft as a person would: Gmail gives its message a new id."""
        (draft,) = self.drafts(thread)
        draft["id"] = f"m{next(self._ids)}"

    def send_draft(self, thread: str, at: datetime) -> str:
        """Have the user send the draft on a thread as it is."""
        (draft,) = self.drafts(thread)
        self.discard_draft(thread)
        return self.send(thread, at, body=str(draft["snippet"]))

    def discard_draft(self, thread: str) -> None:
        self.threads[thread] = [m for m in self.threads[thread] if "DRAFT" not in _labels(m)]

    async def _read(self, request: ProxyRequest) -> dict[str, object]:
        selection = current_selection(GMAIL_TOOLKIT)
        account = selection.connected_account_id if selection is not None else None
        self.asked_as.add((request.user_id, account))
        if self.unreadable or account in self.broken:
            raise create_error("Gmail is down", status_code=502)
        *_, kind, thread = request.endpoint.split("/")
        everything = [
            each
            for id_, messages in self.threads.items()
            if self.account_of.get(id_, account) == account
            for each in messages
        ]
        if thread == "messages":
            query = str((request.query or {})["q"])
            self.searches.append(query)
            found = [each["id"] for each in reversed(everything) if _matches(each, query)]
            return {"messages": [{"id": id_} for id_ in found]}
        if kind == "messages":
            self.read_as.setdefault(thread, set()).add(str((request.query or {})["format"]))
            return next(each for each in everything if each["id"] == thread)
        if thread not in self.threads or self.account_of.get(thread, account) != account:
            raise create_error("Not found", status_code=404)
        return {"id": thread, "messages": self.threads[thread]}

    async def _write(
        self, *, tool_name: str, data: dict[str, object], **_: object
    ) -> ToolExecutionResult:
        self.writes.append((tool_name, data))
        if self.fails_with is not None:
            error = DispatchError(kind=self.fails_with, detail="No", hint="Stop")
            return ToolExecutionResult(ok=False, resolved_name=tool_name, error=error)
        output: dict[str, object] = {}
        if tool_name == GMAIL_DELETE_DRAFT_TOOL:
            for messages in self.threads.values():
                messages[:] = [m for m in messages if m.get("draftId") != data["draft_id"]]
        elif tool_name == GMAIL_SEND_DRAFT_TOOL:
            (thread,) = [
                id_
                for id_, messages in self.threads.items()
                if any(m.get("draftId") == data["draft_id"] for m in messages)
            ]
            output = {"id": self.send_draft(thread, datetime.now(UTC)), "threadId": thread}
        else:
            # A draft on no thread opens one of its own, as Gmail does.
            thread = str(data.get("thread_id") or f"t{next(self._ids)}")
            draft_id = str(data.get("draft_id") or f"r{next(self._ids)}")
            if tool_name == GMAIL_UPDATE_DRAFT_TOOL:
                self.discard_draft(thread)
            id_ = self.receive(
                thread, datetime.now(UTC), sender=OWNER, labels=("DRAFT",), body=str(data["body"])
            )
            self.threads[thread][-1]["draftId"] = draft_id
            output = {"id": draft_id, "message": {"id": id_, "threadId": thread}}
        if self.after_write is not None:
            self.after_write()
        return ToolExecutionResult(ok=True, resolved_name=tool_name, output=output)

    async def _thread_facts(self, user_id: str, account_id: str | None, *_: object) -> None:
        self.judged_for.add((user_id, account_id))

    async def _verdict(
        self, _user_id: str, message_id: str, *_: object, **__: object
    ) -> EmailVerdict:
        return EmailVerdict(answers={}, bucket=self.buckets.get(message_id, DeskBucket.REPLY))

    async def _policy(self, _user_id: str, tool: str, *_: object) -> str:
        return "ask" if tool in self.asks_before else "allow"

    async def _answer(
        self, schema: type, prompt: str, **_: object
    ) -> MailDecision | SortedMail | DeskReport:
        self.prompts.append(prompt)
        if schema is SortedMail:
            return self.sorts.pop(0)
        if schema is DeskReport:
            return self.reports.pop(0)
        if self.while_it_thinks is not None:
            await self.while_it_thinks()
        said = self.says.pop(0) if len(self.says) > 1 else self.says[0]
        if isinstance(said, Exception):
            raise said
        return said

    @contextmanager
    def open(self) -> Generator[None]:
        """Answer the mail code from here: its reads, its writes and its one question to the model."""
        with (
            patch.object(thread_reader, "proxy_request", self._read),
            patch.object(mailbox_reader, "proxy_request", self._read),
            patch.object(judging, "email_verdict", self._verdict),
            patch.object(judging, "_thread_facts", self._thread_facts),
            patch.object(shape, "dispatch_tool", self._write),
            patch.object(sending, "dispatch_tool", self._write),
            patch.object(shape, "call_policy", self._policy),
            patch.object(checked_call, "ainvoke_structured", self._answer),
        ):
            yield

    @property
    def tools_used(self) -> list[str]:
        return [tool for tool, _ in self.writes]


def _matches(message: dict[str, object], query: str) -> bool:
    """Tell what Gmail's search would: sent mail, the inbox, or everything since the time asked."""
    labels = _labels(message)
    if "in:sent" in query:
        return "SENT" in labels
    if "subject:" in query:
        return False
    return "INBOX" in labels if "in:inbox" in query else "DRAFT" not in labels


def _labels(message: dict[str, object]) -> list[str]:
    labels = message["labelIds"]
    assert isinstance(labels, list)
    return [str(label) for label in labels]


CREATE, UPDATE, DELETE = GMAIL_CREATE_DRAFT_TOOL, GMAIL_UPDATE_DRAFT_TOOL, GMAIL_DELETE_DRAFT_TOOL
SEND = GMAIL_SEND_DRAFT_TOOL
