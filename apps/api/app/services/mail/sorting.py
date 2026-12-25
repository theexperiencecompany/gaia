"""Putting the user's inbox in groups: what came lately, sorted by a model a page at a time and kept."""

from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from email.utils import parseaddr, parsedate_to_datetime

from app.agents.prompts.inbox_desk_prompts import DESK_REJECTED, DESK_UNREADABLE
from app.agents.prompts.mail_sorting_prompts import MAIL_SORT_PROMPT
from app.constants.integrations import GMAIL_INTEGRATION_ID, IntegrationStatus
from app.constants.mail_groups import (
    SORT_LABEL,
    SORTED_A_CALL,
    SORTED_MAX,
    SORTED_WINDOW,
    MailGroup,
)
from app.db.repositories.sorted_mail import sorted_mail_repository
from app.models.composio_schemas.gmail import GmailMessageView
from app.models.sorted_mail_models import MailPlaces, SortedMailDocument
from app.services.checked_call import CheckedCall, Rejected, checked_structured_call
from app.services.composio.custom_tools.gmail_constants import GMAIL_FORMAT_METADATA
from app.services.hil.utils import untrusted_fence
from app.services.integrations.integration_accounts import get_account_record
from app.services.mail.email_verdict import user_profile
from app.services.mail.mailbox_reader import find_messages, read_messages
from app.services.mail.own_mail import sent_by_gaia
from shared.py.wide_events import log

_ATTEMPTS = 2
_INBOX_SINCE = "in:inbox -in:sent after:{since}"


async def sort_new_mail(user_id: str) -> int:
    """Sort what came to the user's inboxes lately and is not sorted yet; return how many mails that was."""
    record = await get_account_record(user_id, GMAIL_INTEGRATION_ID)
    accounts = [
        each.id
        for each in (record.accounts if record else [])
        if each.status is IntegrationStatus.CONNECTED
    ]
    since = _INBOX_SINCE.format(since=int((datetime.now(UTC) - SORTED_WINDOW).timestamp()))
    new = [
        (account, message)
        for account in accounts
        for message in await _unsorted(user_id, account, since)
    ]
    if not new:
        return 0
    about = await user_profile(user_id)
    for at in range(0, len(new), SORTED_A_CALL):
        # One after another: each is told the questions the last one found, so the same is asked in one way.
        await _sort(user_id, about, new[at : at + SORTED_A_CALL])
    log.set_ns("mail_sorting", mails=len(new))
    return len(new)


async def _unsorted(user_id: str, account_id: str, query: str) -> list[GmailMessageView]:
    found = await find_messages(user_id, account_id, query, limit=SORTED_MAX)
    done = await sorted_mail_repository.sorted_ids(user_id, found)
    read = await read_messages(
        user_id, account_id, [each for each in found if each not in done], GMAIL_FORMAT_METADATA
    )
    return [each for each in read if not sent_by_gaia(each.sender, each.headers)]


async def _sort(user_id: str, about: str, mails: Sequence[tuple[str, GmailMessageView]]) -> None:
    fence = untrusted_fence()
    so_far = await sorted_mail_repository.questions(user_id)
    written = "\n".join(
        f"{n}. {mail.sender} · {mail.subject} · {mail.snippet}"
        for n, (_, mail) in enumerate(mails, start=1)
    )
    parts = [
        f"What GAIA knows of the user:\n{about}" if about else "",
        "QUESTIONS SO FAR\n" + "\n".join(f"- {each}" for each in so_far) if so_far else "",
        f"THE MAILS\n{fence}\n{written}\n{fence}",
    ]

    async def _held(answer: MailPlaces) -> MailPlaces | Rejected[MailPlaces]:
        problems = _problems(answer, len(mails))
        if not problems:
            return answer
        listed = "\n".join(f"- {each}" for each in problems)
        return Rejected(problems, DESK_REJECTED.format(problems=listed))

    answer = await checked_structured_call(
        user_id,
        MAIL_SORT_PROMPT + "\n\n".join(part for part in parts if part),
        CheckedCall[MailPlaces, MailPlaces](
            area="mail_sorting",
            name="sort",
            schema=MailPlaces,
            label=SORT_LABEL,
            attempts=_ATTEMPTS,
            check=_held,
            unreadable=lambda problems, reply: DESK_UNREADABLE.format(
                problems="; ".join(problems), reply=reply
            ),
            salvage=None,
        ),
    )
    await sorted_mail_repository.keep(
        [
            _sorted(user_id, *mails[place.n - 1], place.group, place.question)
            for place in answer.mails
        ]
    )


def _problems(answer: MailPlaces, asked: int) -> list[str]:
    times = Counter(place.n for place in answer.mails)
    return [
        *(f"mail {n} has no answer" for n in range(1, asked + 1) if not times[n]),
        *(f"there is no mail {n}" for n in times if not 1 <= n <= asked),
        *(f"mail {n} is answered more than once" for n, count in times.items() if count > 1),
    ]


def _sorted(
    user_id: str, account_id: str, mail: GmailMessageView, group: MailGroup, question: str
) -> SortedMailDocument:
    asked = question.strip().rstrip("?.")
    return SortedMailDocument(
        user_id=user_id,
        message_id=mail.id,
        thread_id=mail.thread_id,
        account_id=account_id,
        from_name=parseaddr(mail.sender)[0] or mail.from_address,
        from_address=mail.from_address,
        subject=mail.subject,
        snippet=mail.snippet,
        received_at=_received_at(mail),
        mail_group=group,
        question=(asked or None) if group is MailGroup.CUSTOMERS else None,
    )


def _received_at(mail: GmailMessageView) -> datetime:
    try:
        sent = parsedate_to_datetime(mail.time)
    except ValueError:
        return datetime.now(UTC)
    return sent if sent.tzinfo is not None else sent.replace(tzinfo=UTC)
