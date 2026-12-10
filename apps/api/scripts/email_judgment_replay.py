#!/usr/bin/env python3
"""Replay one user's last two weeks of mail through today's email filter and a candidate AI judge.

Read-only: it lists and reads Gmail through GAIA's own Composio access (GET only), reads the
kept email verdicts and the todos the mail produced, asks JEV the exact question the live
filter asks (nothing is kept), and asks the candidate judge once per email. It never sends,
labels, archives or writes anything. One JSON document is printed after the REPLAY_JSON
marker; scripts.email_judgment_report renders it.

Run inside the API container (apps/api):

    python -m scripts.email_judgment_replay --email someone@example.com --days 14
"""

import argparse
import asyncio
from collections import Counter
from collections.abc import Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import getaddresses, parseaddr
import json
from typing import Literal

import httpx
from langchain_core.messages import AIMessage
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.agents.llm.client import one_shot_route, resolve_model
from app.config.settings import settings
from app.constants.desk_buckets import EMAIL_VERDICT_PROFILE_MAX_CHARS
from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.constants.llm import ModelUse
from app.constants.todos import INBOX_DESK_ACTION_MAIL_FILTER, INBOX_DESK_MAIL_FILTER
from app.core.lazy_loader import providers
from app.core.provider_registration import boot_process
from app.db.mongodb.collections import get_async_collection
from app.db.postgresql import _adapt_url_for_asyncpg
from app.db.repositories.email_verdicts import email_verdict_repository
from app.memory.context import about_the_user
from app.memory.engine import memory_engine
from app.models.agent_config import ComposioAccountSelection
from app.models.integration_models import IntegrationAccount
from app.models.integrations.gmail_messages import GmailApiMessage
from app.services.composio.account_scope import account_scope
from app.services.composio.custom_tools.gmail_constants import (
    GMAIL_API_BASE,
    GMAIL_SENT_LABEL,
    GMAIL_TOOLKIT,
)
from app.services.composio.proxy_client import ProxyRequest, proxy_request
from app.services.hil.jev_client import jev_failure, post_decisions
from app.services.integrations.integration_accounts import get_account_record
from app.services.llm_metering import (
    extract_message_cost,
    extract_message_model,
    extract_message_usage,
)
from app.services.mail.email_verdict import ThreadFacts, read_verdict, verdict_request
from app.services.triggers.gmail_signals import gmail_gate_view
from app.utils.email_body_normalizer import html_to_text
from app.utils.general_utils import clip_text, decode_message_body

MARKER = "REPLAY_JSON "
_CONCURRENCY = 8
# The live gate gives JEV 3 s; a replay measures the answer, not the latency.
_JEV_REPLAY_TIMEOUT_SECONDS = 60.0
_SENT_LOOKBACK_DAYS = 90
_TOP_CORRESPONDENTS = 200
_JUDGE_BODY_MAX_CHARS = 4000
# Lessons read the mail from the window's start back to this many days before its end.
_LESSON_LOOKBACK_DAYS = 60
_MAX_LESSONS = 15
_LESSON_ENGAGED_MAX = 300
_LESSON_IGNORED_SENDERS = 80
_LESSON_SNIPPET_MAX_CHARS = 160
# Every email is judged by each: the default one-shot model, and the HIL judge's judgment model.
_JUDGE_USES = (ModelUse.HELPER, ModelUse.JUDGE)
_GAIA_MAIL_REASON = "GAIA's own mail: junk by code rule, the judge is not asked."
_EXCLUDED = "-in:sent -in:chats -in:drafts -in:spam"

CANDIDATE_SYSTEM = """You decide, for one email, whether {name} would want to spend time on it.

You know {name} from their memory profile, from who they actually write to, from the thread the
email is in, and from lessons drawn from what they did with earlier mail. Judge as a sharp
personal assistant who knows them would: their time is the scarce thing, and every email you
mark needs_you interrupts them.

The lessons outrank every default below. A kind of sender or offer the lessons say {name}
engages with is never a cold pitch: judge it by what it asks of them. A kind the lessons say
{name} ignores is never needs_you unless this email shows something new is at stake.

A reply in a conversation {name} is part of (they wrote earlier in the thread, and this is
someone else answering) is needs_you, unless it plainly closes the loop: a thank-you, a
confirmation that asks nothing more, a goodbye.

Otherwise, needs_you means {name} must personally act or decide, and soon: a person or an
account they depend on is waiting on them, or something breaks, costs money or locks them out
unless they step in. Informing is not enough. These are fyi: sign-in and verification codes,
monitor alerts, notices that a third-party app was connected or asked for permissions, routine
sign-in notices, usage and quota notices, terms and policy updates, newsletters, receipts and
statements. A recurring automated notice the lessons say {name} ignores is fyi. Such a notice is
needs_you only when it shows an unexpected security change (a new device, or an app granted full
access, that {name} may not have done) or a payment that failed.

Marketing and newsletters nobody needs to read are junk. Outreach from someone {name} has no
relationship with, of a kind the lessons do not say they engage with, is a cold pitch.

Answer with one verdict:
- needs_you: {name} must act or decide, soon.
- fyi: worth knowing, nothing to do.
- junk: not worth their attention at all.
- cold_pitch: unsolicited outreach {name} would not engage with.
and one plain sentence saying why, naming the concrete fact that decided it."""

CANDIDATE_USER = """# {name}'s memory profile
{profile}

# What {name} did with similar mail before
{lessons}

# People {name} has written to in the last {sent_days} days (address: emails sent)
{correspondents}

# Thread
{thread}

# The email
{email}"""

LESSONS_SYSTEM = """You study how {name} handled their email, to teach an assistant what they engage with.

You get the emails {name} replied to or starred, and a tally of the senders whose mail they got
and never answered. Write at most {max_lessons} short lessons in plain words, each one sentence
about a kind of sender or offer, not a single email: which kinds {name} engages with (and how),
and which kinds they ignore. Name the kind concretely ("vendors offering paid placement in
{name}'s comparison articles", "SaaS billing notices"). Never quote an email or name a private
person."""

LESSONS_USER = """# Emails {name} replied to or starred
{engaged}

# Senders {name} got mail from and never answered (sender: emails; one example subject)
{ignored}"""


class Lessons(BaseModel):
    """Plain lessons about what kinds of mail the user engages with and ignores."""

    lessons: list[str]


class CandidateVerdict(BaseModel):
    """The candidate judge's answer for one email."""

    verdict: Literal["needs_you", "fyi", "junk", "cold_pitch"]
    reason: str = Field(description="One plain sentence naming the fact that decided it.")


async def _gmail_get(user_id: str, path: str, query: Mapping[str, object]) -> dict[str, object]:
    data = await proxy_request(
        ProxyRequest(
            user_id=user_id,
            toolkit=GMAIL_TOOLKIT,
            endpoint=f"{GMAIL_API_BASE}/users/me/{path}",
            method="GET",
            query=dict(query),
        )
    )
    if not isinstance(data, dict):
        raise TypeError(f"Gmail GET {path} returned {type(data).__name__}")
    return data


class _MessageRef(BaseModel):
    id: str
    thread_id: str = Field(alias="threadId")


class _MessagePage(BaseModel):
    messages: list[_MessageRef] = Field(default_factory=list)
    next_page_token: str | None = Field(default=None, alias="nextPageToken")


async def _list_messages(user_id: str, q: str) -> list[_MessageRef]:
    """Return every message a Gmail search matches, newest first."""
    refs: list[_MessageRef] = []
    page: str | None = None
    while True:
        query: dict[str, object] = {"q": q, "maxResults": 500}
        if page:
            query["pageToken"] = page
        listed = _MessagePage.model_validate(await _gmail_get(user_id, "messages", query))
        refs.extend(listed.messages)
        if not listed.next_page_token:
            return refs
        page = listed.next_page_token


async def _list_ids(user_id: str, q: str) -> list[str]:
    return [ref.id for ref in await _list_messages(user_id, q)]


def _header(message: GmailApiMessage, name: str) -> str:
    headers = message.payload.headers if message.payload else []
    return next((h.value or "" for h in reversed(headers) if h.name.lower() == name), "")


def _plain_text(message: GmailApiMessage) -> str:
    body = decode_message_body(message)
    return " ".join(html_to_text(body).split()) if body else (message.snippet or "")


def _gate_payload(message: GmailApiMessage, text: str) -> dict[str, object]:
    """Shape a Gmail API message as the new-message payload the live gate view reads."""
    parts = (message.payload.parts if message.payload else None) or []
    headers = message.payload.headers if message.payload else []
    return {
        "thread_id": message.thread_id,
        "message_id": message.id,
        "label_ids": message.label_ids or [],
        "sender": _header(message, "from"),
        "to": _header(message, "to"),
        "subject": _header(message, "subject"),
        "message_text": text,
        "attachment_list": [p.filename for p in parts if p.filename],
        "payload": {"headers": [h.model_dump() for h in headers]},
    }


async def _correspondents(user_id: str, since_days: int) -> Counter[str]:
    counts: Counter[str] = Counter()
    ids = await _list_ids(user_id, f"in:sent newer_than:{since_days}d")
    sem = asyncio.Semaphore(_CONCURRENCY)

    async def one(message_id: str) -> None:
        async with sem:
            data = await _gmail_get(
                user_id,
                f"messages/{message_id}",
                # All headers: a metadataHeaders list does not survive the proxy, which then returns none.
                {"format": "metadata"},
            )
        message = GmailApiMessage.model_validate(data)
        for _, address in getaddresses([_header(message, "to"), _header(message, "cc")]):
            if address:
                counts[address.lower()] += 1

    await asyncio.gather(*(one(i) for i in ids))
    return counts


class _ThreadLabels(BaseModel):
    messages: list[GmailApiMessage] = Field(default_factory=list)


async def _sent_times(user_id: str, thread_id: str, message_id: str) -> list[int]:
    """Return when the user sent each other message in the thread, Gmail epoch milliseconds."""
    data = await _gmail_get(
        user_id,
        f"threads/{thread_id}",
        {"format": "minimal", "fields": "messages(id,labelIds,internalDate)"},
    )
    return [
        int(m.internal_date or 0)
        for m in _ThreadLabels.model_validate(data).messages
        if GMAIL_SENT_LABEL in (m.label_ids or []) and m.id != message_id
    ]


def _founder_action(
    labels: list[str], *, replied: bool, todo: Mapping[str, object] | None
) -> dict[str, object]:
    return {
        "replied": replied,
        "trashed": "TRASH" in labels,
        "in_inbox": "INBOX" in labels,
        "unread": "UNREAD" in labels,
        "starred": "STARRED" in labels,
        "todo": todo,
    }


async def _current_verdict(
    email: Mapping[str, object], thread: ThreadFacts, profile: str
) -> dict[str, object]:
    """Ask JEV exactly what the live filter asks, by day, without keeping the answer."""
    if thread.conversation:
        return {"bucket": "reply", "answers": {}, "source": "conversation (JEV not asked)"}
    state, questions = verdict_request(email, thread=thread, quiet=False, profile=profile)
    async with asyncio.timeout(_JEV_REPLAY_TIMEOUT_SECONDS):
        body = await post_decisions(state, questions)
    verdict = read_verdict(body, quiet=False, conversation=False)
    return {
        "bucket": verdict.bucket.value if verdict.bucket else None,
        "answers": {k.value: round(v, 3) for k, v in verdict.answers.items()},
        "source": "replayed",
    }


async def _todos_by_thread(user_id: str, since: datetime) -> dict[str, dict[str, object]]:
    todos = get_async_collection("todos")
    cursor = todos.find(
        {
            "user_id": user_id,
            "external_ref.source": "gmail_thread",
            "$or": [{"created_at": {"$gte": since}}, {"completed": False}],
        }
    )
    found: dict[str, dict[str, object]] = {}
    async for doc in cursor:
        found[doc["external_ref"]["id"]] = {
            "title": doc.get("title"),
            "labels": doc.get("labels") or [],
            "completed": bool(doc.get("completed")),
            "completed_by": doc.get("completed_by"),
            "created_at": doc["created_at"].isoformat() if doc.get("created_at") else None,
        }
    return found


def _model_name(use: ModelUse) -> str:
    """Return the model id a one-shot use runs on; raise when nothing configured serves it."""
    route = one_shot_route(use)
    if route is None:
        raise SystemExit(f"no configured provider serves {use.value} calls")
    return route[1]


async def _judge(
    replay: "_Replay", use: ModelUse, email_text: str, thread_text: str
) -> dict[str, object]:
    """Ask one model for its verdict; return it with the call's real token usage and cost."""
    llm = resolve_model(use).with_structured_output(CandidateVerdict, include_raw=True)
    top = replay.counts.most_common(_TOP_CORRESPONDENTS)
    result = await llm.ainvoke(
        [
            ("system", CANDIDATE_SYSTEM.format(name=replay.name)),
            (
                "user",
                CANDIDATE_USER.format(
                    name=replay.name,
                    profile=replay.core or "(none)",
                    lessons="\n".join(f"- {lesson}" for lesson in replay.lessons) or "(none)",
                    sent_days=_SENT_LOOKBACK_DAYS,
                    correspondents="\n".join(f"{a}: {n}" for a, n in top) or "(none)",
                    thread=thread_text,
                    email=email_text,
                ),
            ),
        ]
    )
    parsed, raw = result["parsed"], result["raw"]
    if not isinstance(parsed, CandidateVerdict) or not isinstance(raw, AIMessage):
        raise TypeError(f"{use.value} judge gave no verdict: {result.get('parsing_error')!r}")
    usage = extract_message_usage(raw)
    return {
        **parsed.model_dump(),
        "served_by": extract_message_model(raw),
        "input_tokens": usage["input_tokens"],
        "output_tokens": usage["output_tokens"],
        "cached_tokens": usage["cached_tokens"],
        "cost_usd": extract_message_cost(raw),
    }


async def _history(user_id: str, window: str) -> tuple[list[str], Counter[str], dict[str, str]]:
    """Return the mail the user replied to or starred in window, and a tally of what they never answered."""
    replied_threads = {ref.thread_id for ref in await _list_messages(user_id, f"in:sent {window}")}
    starred = set(await _list_ids(user_id, f"is:starred {window}"))
    incoming = await _list_messages(user_id, f"{window} {_EXCLUDED}")
    sem = asyncio.Semaphore(_CONCURRENCY)

    async def metadata(ref: _MessageRef) -> GmailApiMessage:
        async with sem:
            data = await _gmail_get(user_id, f"messages/{ref.id}", {"format": "metadata"})
        return GmailApiMessage.model_validate(data)

    messages = await asyncio.gather(*(metadata(ref) for ref in incoming))
    engaged: list[str] = []
    ignored: Counter[str] = Counter()
    examples: dict[str, str] = {}
    for ref, message in zip(incoming, messages, strict=True):
        sender = _header(message, "from")
        subject = _header(message, "subject")
        if ref.thread_id in replied_threads or ref.id in starred:
            how = "replied" if ref.thread_id in replied_threads else "starred"
            snippet = clip_text(message.snippet or "", _LESSON_SNIPPET_MAX_CHARS)
            engaged.append(f"[{how}] {sender} | {subject} | {snippet}")
        else:
            address = parseaddr(sender)[1].lower() or sender
            ignored[address] += 1
            examples.setdefault(address, subject)
    return engaged, ignored, examples


async def _write_lessons(
    name: str, engaged: list[str], ignored: Counter[str], examples: Mapping[str, str]
) -> list[str]:
    """Ask the model for plain lessons about the kinds of mail the user engages with and ignores."""
    tally = "\n".join(
        f"{address}: {n}; {examples[address]}"
        for address, n in ignored.most_common(_LESSON_IGNORED_SENDERS)
    )
    llm = resolve_model(ModelUse.HELPER).with_structured_output(Lessons)
    result = await llm.ainvoke(
        [
            ("system", LESSONS_SYSTEM.format(name=name, max_lessons=_MAX_LESSONS)),
            (
                "user",
                LESSONS_USER.format(
                    name=name,
                    engaged="\n".join(engaged[:_LESSON_ENGAGED_MAX]) or "(none)",
                    ignored=tally or "(none)",
                ),
            ),
        ]
    )
    if not isinstance(result, Lessons):
        raise TypeError(f"lesson writer returned {type(result).__name__}")
    return result.lessons


def _scoped(connected_id: str) -> AbstractContextManager[None]:
    return account_scope(
        ComposioAccountSelection(toolkit=GMAIL_TOOLKIT, connected_account_id=connected_id)
    )


@dataclass(frozen=True)
class _Replay:
    """What every account's replay shares: the user, the window, and what is known about them."""

    user_id: str
    name: str
    window: str
    since: datetime
    core: str
    todos: dict[str, dict[str, object]]
    counts: Counter[str]
    lessons: list[str]
    models: dict[ModelUse, str]


async def _replay_account(replay: _Replay, account: IntegrationAccount) -> dict[str, object]:
    user_id, name, window, core = replay.user_id, replay.name, replay.window, replay.core
    todos, counts, account_id = replay.todos, replay.counts, account.id
    with _scoped(account.connected_account_id):
        ids = await _list_ids(user_id, f"{window} {_EXCLUDED}")
        anywhere = "in:anywhere"
        desk_scope = set(
            await _list_ids(
                user_id, f"{window} {INBOX_DESK_MAIL_FILTER.replace('in:inbox', anywhere)}"
            )
        )
        desk_scope |= set(
            await _list_ids(
                user_id, f"{window} {INBOX_DESK_ACTION_MAIL_FILTER.replace('in:inbox', anywhere)}"
            )
        )
        kept = {
            v.message_id: v
            for v in await email_verdict_repository.list_since(user_id, since=replay.since)
        }
        profile_clipped = clip_text(about_the_user(core), EMAIL_VERDICT_PROFILE_MAX_CHARS)
        sem = asyncio.Semaphore(_CONCURRENCY)

        async def one(message_id: str) -> dict[str, object]:
            async with sem:
                raw = await _gmail_get(user_id, f"messages/{message_id}", {"format": "full"})
                message = GmailApiMessage.model_validate(raw)
                text = _plain_text(message)
                arrived = int(message.internal_date or 0)
                sent = await _sent_times(user_id, message.thread_id or message_id, message_id)
                wrote_before = any(t < arrived for t in sent)
                replied = any(t > arrived for t in sent)
                facts = ThreadFacts(user_wrote_in_thread=wrote_before, latest_from_other=True)
                view = gmail_gate_view(_gate_payload(message, text))
                row: dict[str, object] = {
                    "account": account_id,
                    "message_id": message_id,
                    "thread_id": message.thread_id,
                    "date": datetime.fromtimestamp(arrived / 1000, UTC).isoformat(),
                    "from": _header(message, "from"),
                    "subject": _header(message, "subject"),
                    "snippet": message.snippet or "",
                    "labels": message.label_ids or [],
                    "in_desk_scope": message_id in desk_scope,
                    "wrote_in_thread_before": wrote_before,
                }
                sender = parseaddr(str(row["from"]))[1].lower()
                row["sender_written_to"] = counts.get(sender, 0)
                todo = todos.get(message.thread_id or "")
                row["founder"] = _founder_action(
                    message.label_ids or [], replied=replied, todo=todo
                )
                kept_verdict = kept.get(message_id)
                if view is None:
                    row["current"] = {"bucket": None, "answers": {}, "source": "unreadable payload"}
                elif view.from_gaia:
                    row["current"] = {"bucket": "junk", "answers": {}, "source": "GAIA's own mail"}
                else:
                    try:
                        row["current"] = await _current_verdict(
                            view.as_email(), facts, profile_clipped
                        )
                    except (TimeoutError, httpx.HTTPError, ValueError) as e:
                        # The live desk reads a failed JEV call as no bucket too; the row says why.
                        row["current"] = {
                            "bucket": None,
                            "answers": {},
                            "source": f"JEV failed: {jev_failure(e).value}",
                        }
                if kept_verdict is not None:
                    row["kept"] = {
                        "bucket": kept_verdict.bucket.value if kept_verdict.bucket else None,
                        "answers": {k.value: round(v, 3) for k, v in kept_verdict.answers.items()},
                    }
                email_text = "\n".join(
                    (
                        f"From: {row['from']}",
                        f"To: {_header(message, 'to')}",
                        f"Cc: {_header(message, 'cc')}",
                        f"Date: {row['date']}",
                        f"Subject: {row['subject']}",
                        f"Gmail labels: {', '.join(message.label_ids or [])}",
                        f"List-Unsubscribe header: {'yes' if _header(message, 'list-unsubscribe') else 'no'}",
                        f"Times {name} has emailed this sender: {row['sender_written_to']}",
                        "",
                        clip_text(text, _JUDGE_BODY_MAX_CHARS),
                    )
                )
                # The facts the live filter reads; at arrival the email is always the latest message.
                thread_text = (
                    f"{name} wrote earlier in this thread, and this email is someone else's "
                    "reply in that conversation."
                    if facts.conversation
                    else f"{name} has not written in this thread."
                )
                # GAIA's own mail stays a code rule, as in the live filter; no judge is asked.
                gaia_mail = view is not None and view.from_gaia
                row["judges"] = {
                    replay.models[use]: (
                        {"verdict": "junk", "reason": _GAIA_MAIL_REASON, "cost_usd": 0.0}
                        if gaia_mail
                        else await _judge(replay, use, email_text, thread_text)
                    )
                    for use in _JUDGE_USES
                }
                return row

        rows = await asyncio.gather(*(one(i) for i in ids))
        return {"account": account_id, "rows": list(rows)}


async def _read_only_engine() -> AsyncEngine:
    """Return a Postgres engine whose every transaction is read-only, with no schema bootstrap."""
    url, connect_args = _adapt_url_for_asyncpg(settings.POSTGRES_URL)
    connect_args["server_settings"] = {"default_transaction_read_only": "on"}
    return create_async_engine(url=url, connect_args=connect_args, hide_parameters=True)


async def main(email: str, days: int, end: datetime) -> None:
    boot_process()
    # After the boot's own registration, so the replay never runs the schema bootstrap.
    providers.register("postgresql_engine", _read_only_engine)
    users = get_async_collection("users")
    user = await users.find_one({"email": email}, {"_id": 1, "name": 1})
    if user is None:
        raise SystemExit(f"no user {email}")
    user_id = str(user["_id"])
    name = str(user.get("name") or "the user").split()[0]
    record = await get_account_record(user_id, GMAIL_INTEGRATION_ID)
    if record is None or not record.accounts:
        raise SystemExit("no Gmail account connected")
    core = await memory_engine.get_core_context(user_id)
    since = end - timedelta(days=days)
    todos = await _todos_by_thread(user_id, since)
    counts: Counter[str] = Counter()
    engaged: list[str] = []
    ignored: Counter[str] = Counter()
    examples: dict[str, str] = {}
    # Lessons come only from before the replayed window, so the judge never sees its own answers.
    history = f"after:{int((end - timedelta(days=_LESSON_LOOKBACK_DAYS)).timestamp())} before:{int(since.timestamp())}"
    for account in record.accounts:
        with _scoped(account.connected_account_id):
            counts += await _correspondents(user_id, _SENT_LOOKBACK_DAYS)
            account_engaged, account_ignored, account_examples = await _history(user_id, history)
        engaged += account_engaged
        ignored += account_ignored
        examples |= account_examples
    lessons = await _write_lessons(name, engaged, ignored, examples)
    window = f"after:{int(since.timestamp())} before:{int(end.timestamp())}"
    models = {use: _model_name(use) for use in _JUDGE_USES}
    replay = _Replay(user_id, name, window, since, core, todos, counts, lessons, models)
    accounts = [
        {"label": a.display_name, **await _replay_account(replay, a)} for a in record.accounts
    ]
    out = {
        "generated_at": datetime.now(UTC).isoformat(),
        "days": days,
        "window_end": end.isoformat(),
        "lessons": lessons,
        "lesson_sources": {"engaged": len(engaged), "ignored_senders": len(ignored)},
        "name": name,
        "judge_models": {use.value: model for use, model in models.items()},
        "profile_chars": len(core),
        "profile_clipped_chars": EMAIL_VERDICT_PROFILE_MAX_CHARS,
        "sent_correspondents": len(counts),
        "accounts": accounts,
        "todos": todos,
    }
    print(MARKER + json.dumps(out, default=str))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--email", required=True)
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument(
        "--end", type=datetime.fromisoformat, default=None, help="window end, ISO (default now)"
    )
    args = parser.parse_args()
    asyncio.run(main(args.email, args.days, args.end or datetime.now(UTC)))
