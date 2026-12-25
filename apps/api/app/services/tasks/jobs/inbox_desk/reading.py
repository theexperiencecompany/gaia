"""What a morning at the desk is decided on: each account's new mail, counted, judged and read by code."""

import asyncio
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime

from app.config.oauth_config import get_integration_by_id
from app.constants.desk_buckets import DeskBucket
from app.constants.email import SENT_EMAIL_QUERY
from app.constants.integrations import GMAIL_INTEGRATION_ID, IntegrationStatus
from app.constants.task_work import (
    CANVAS_STANDING_RULES_SECTION,
    DESK_COUNTED_MAX,
    DESK_FIRST_WINDOW,
    DESK_MESSAGES_MAX,
    DESK_SUBJECTS_READ,
    INBOX_DESK_ACTION_MAIL_FILTER,
    INBOX_DESK_MAIL_FILTER,
)
from app.constants.tasks import TaskDocumentKind
from app.db.repositories.mail_senders import mail_sender_repository
from app.db.repositories.tasks import task_repository
from app.models.composio_schemas.gmail import GmailMessageView
from app.models.inbox_desk_models import MailSender
from app.models.integration_models import IntegrationAccount
from app.models.task_models import DeskProgress
from app.services.canvas_markdown import section_body
from app.services.composio.custom_tools.gmail_constants import (
    GMAIL_FORMAT_FULL,
    GMAIL_FORMAT_METADATA,
    GMAIL_SENT_LABEL,
)
from app.services.integrations.integration_accounts import get_account_record
from app.services.integrations.user_integrations import get_connected_integration_ids
from app.services.mail.mailbox_reader import find_messages, read_messages
from app.services.mail.own_mail import sent_by_gaia
from app.services.mail.thread_reader import read_whole
from app.services.tasks.jobs.inbox_desk.judging import Judged, judged
from app.services.tasks.jobs.shape import JobRun, Nothing
from app.services.tasks.notes import note_of
from app.services.tasks.same_questions import sort_inbox, threads_answered_together
from shared.py.wide_events import log

NO_ACCOUNT = "No Gmail account is connected"
#: The Gmail tabs worth naming beside a line; mail in Primary needs no name.
_TABS = {"CATEGORY_UPDATES": "Updates", "CATEGORY_FORUMS": "Forums"}
#: From what surely needs the user to what surely does not; None is a message nothing settled.
_STRONGEST = (DeskBucket.REPLY, DeskBucket.ACT, None, DeskBucket.FYI, DeskBucket.JUNK)
_READ_AT_ONCE = 5


@dataclass(frozen=True, slots=True)
class DeskThread:
    """A thread with new mail that nobody follows yet."""

    id: str
    #: Where it is, said only when that tells the user something ("work, Forums").
    where: str
    bucket: DeskBucket | None = None
    #: Everything on it when it was read whole, else only its new messages.
    messages: list[GmailMessageView] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class DeskAccount:
    """One account's morning."""

    id: str
    name: str
    #: What may need the user, read whole.
    threads: list[DeskThread]
    #: What is worth a mention at most.
    fyi: list[DeskThread]
    #: How many messages each address sent, and what the newest were about.
    counts: Counter[str]
    subjects: dict[str, list[str]]


@dataclass(frozen=True, slots=True)
class DeskFacts:
    """Every account's morning, beside what the user said and the desk remembers."""

    accounts: list[DeskAccount]
    #: Accounts that could not be read; their mail is read next time.
    unread: list[str]
    rules: list[str]
    senders: dict[str, MailSender]
    #: The other apps GAIA can change something in.
    apps: list[str]
    progress: DeskProgress


async def gather(wake: JobRun) -> DeskFacts | Nothing:
    """Read every account's mail since it was last read."""
    task, user_id = wake.task, wake.task.user_id
    record = await get_account_record(user_id, GMAIL_INTEGRATION_ID)
    connected = [
        each
        for each in (record.accounts if record else [])
        if each.status is IntegrationStatus.CONNECTED
    ]
    if not connected:
        return Nothing(NO_ACCOUNT)
    progress = await task_repository.desk_progress(task.id)
    await sort_inbox(user_id, now=True)
    followed = {each.external_ref_id for each in await task_repository.followed_threads(user_id)}
    followed |= await threads_answered_together(user_id)
    accounts: list[DeskAccount] = []
    unread: list[str] = []
    for account in connected:
        window = _window(progress, account, wake.now)
        try:
            accounts.append(
                await _read_account(user_id, account, window, followed, is_only=len(connected) == 1)
            )
        except Exception as error:
            # The others still have their morning; with none left, the run fails and is tried again.
            if len(connected) == len(unread) + 1:
                raise
            log.error(
                "inbox_desk.account_unread",
                account_id=account.id,
                error=str(error)[:300],
                error_type=type(error).__name__,
            )
            unread.append(account.display_name)
    apps = await get_connected_integration_ids(user_id) - {GMAIL_INTEGRATION_ID}
    named = (get_integration_by_id(each) for each in sorted(apps))
    canvas = await note_of(task.id, TaskDocumentKind.CANVAS)
    return DeskFacts(
        accounts=accounts,
        unread=unread,
        rules=rules_in(canvas.body if canvas is not None else None),
        senders=await mail_sender_repository.of_user(user_id),
        apps=[each.name for each in named if each is not None],
        progress=progress,
    )


def rules_in(canvas: str | None) -> list[str]:
    """Return the user's Standing rules, one each."""
    body = section_body(canvas, CANVAS_STANDING_RULES_SECTION) or ""
    lines = (line.strip().lstrip("-").strip() for line in body.splitlines())
    return [line for line in lines if line]


def _window(progress: DeskProgress, account: IntegrationAccount, now: datetime) -> str:
    since = progress.processed_at.get(account.id)
    return f"after:{since or int((now - DESK_FIRST_WINDOW).timestamp())}"


async def _read_account(
    user_id: str,
    account: IntegrationAccount,
    window: str,
    followed: set[str | None],
    *,
    is_only: bool,
) -> DeskAccount:
    everything, worth, actions, sent = await asyncio.gather(
        find_messages(user_id, account.id, window, limit=DESK_COUNTED_MAX),
        find_messages(
            user_id, account.id, f"{window} {INBOX_DESK_MAIL_FILTER}", limit=DESK_MESSAGES_MAX
        ),
        find_messages(
            user_id,
            account.id,
            f"{window} {INBOX_DESK_ACTION_MAIL_FILTER}",
            limit=DESK_MESSAGES_MAX,
        ),
        find_messages(user_id, account.id, f"{window} {SENT_EMAIL_QUERY}", limit=DESK_MESSAGES_MAX),
    )
    counted, inbound, own = await asyncio.gather(
        read_messages(user_id, account.id, everything, GMAIL_FORMAT_METADATA),
        read_messages(
            user_id, account.id, list(dict.fromkeys([*worth, *actions])), GMAIL_FORMAT_FULL
        ),
        read_messages(user_id, account.id, sent, GMAIL_FORMAT_METADATA),
    )
    theirs = [each for each in inbound if not sent_by_gaia(each.sender, each.headers)]
    new = [each for each in theirs if each.thread_id not in followed]
    name = "" if is_only else account.display_name
    by_thread = _by_thread(await judged(user_id, account.id, new), name)
    known = {thread.id for thread in by_thread}
    started = dict.fromkeys(
        each.thread_id
        for each in own
        if each.thread_id not in known and each.thread_id not in followed
    )
    may_need_them = [t for t in by_thread if t.bucket not in (DeskBucket.FYI, DeskBucket.JUNK)]
    from_others = [
        each
        for each in counted
        if GMAIL_SENT_LABEL not in each.labels and not sent_by_gaia(each.sender, each.headers)
    ]
    subjects: dict[str, list[str]] = {}
    for each in from_others:
        if len(of_sender := subjects.setdefault(each.from_address, [])) < DESK_SUBJECTS_READ:
            of_sender.append(each.subject)
    return DeskAccount(
        id=account.id,
        name=account.display_name,
        threads=[
            *await _read_whole(user_id, account.id, may_need_them),
            *await _started_by_the_user(user_id, account.id, list(started), name),
        ],
        fyi=[thread for thread in by_thread if thread.bucket is DeskBucket.FYI],
        counts=Counter(each.from_address for each in from_others),
        subjects=subjects,
    )


def _by_thread(messages: Sequence[Judged], account_name: str) -> list[DeskThread]:
    """Put each thread's new messages together; the one that needs the user most decides its bucket."""
    grouped: dict[str, list[Judged]] = {}
    for each in messages:
        grouped.setdefault(each.message.thread_id, []).append(each)
    return [
        DeskThread(
            id=thread_id,
            where=_where(account_name, group[0].message),
            bucket=min((each.bucket for each in group), key=_STRONGEST.index),
            messages=[each.message for each in reversed(group)],
        )
        for thread_id, group in grouped.items()
    ]


def _where(account_name: str, message: GmailMessageView) -> str:
    tabs = [name for label, name in _TABS.items() if label in message.labels]
    return ", ".join(part for part in (account_name, *tabs[:1]) if part)


async def _read_whole(
    user_id: str, account_id: str, threads: Sequence[DeskThread]
) -> list[DeskThread]:
    """Read threads with all their messages; one Gmail no longer has is left out."""
    at_once = asyncio.Semaphore(_READ_AT_ONCE)

    async def _read(thread: DeskThread) -> DeskThread | None:
        async with at_once:
            messages = await read_whole(user_id, thread.id, account_id)
        return replace(thread, messages=messages) if messages else None

    read = await asyncio.gather(*(_read(thread) for thread in threads))
    return [thread for thread in read if thread is not None]


async def _started_by_the_user(
    user_id: str, account_id: str, thread_ids: Sequence[str], account_name: str
) -> list[DeskThread]:
    """Return the threads the user started themselves: any other they wrote in has mail of its own."""
    read = await _read_whole(
        user_id, account_id, [DeskThread(each, account_name) for each in thread_ids]
    )
    return [thread for thread in read if GMAIL_SENT_LABEL in thread.messages[0].labels]
