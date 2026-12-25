"""The rest of the user's mail in groups, and which replies they let GAIA send by itself."""

from datetime import UTC, datetime

from app.constants.mail_groups import (
    MAY_GO_BY_ITSELF,
    SORTED_WINDOW,
    TRUSTED_AFTER,
    MailGroup,
    ReplyKind,
)
from app.db.repositories.reply_habits import reply_habit_repository
from app.db.repositories.sorted_mail import sorted_mail_repository
from app.db.repositories.tasks import task_repository
from app.models.sorted_mail_models import ReplyHabit, ReplyHabitUpdate, SortedMailDocument
from app.schemas.inbox import InboxGroup, InboxMail, ReplyHabitResponse

_GMAIL_URL = "https://mail.google.com/mail/u/0/#all/{thread_id}"


async def mail_in_groups(user_id: str) -> list[InboxGroup]:
    """Return the recent mail no task follows, a mail a thread, under what it is."""
    mails = await sorted_mail_repository.since(user_id, datetime.now(UTC) - SORTED_WINDOW)
    followed = {each.external_ref_id for each in await task_repository.followed_threads(user_id)}
    newest: dict[str, SortedMailDocument] = {}
    for mail in mails:
        if mail.thread_id not in followed:
            newest.setdefault(mail.thread_id, mail)
    grouped: dict[MailGroup, list[InboxMail]] = {}
    for mail in newest.values():
        grouped.setdefault(mail.mail_group, []).append(
            InboxMail(
                id=mail.message_id,
                from_name=mail.from_name,
                subject=mail.subject,
                snippet=mail.snippet,
                received_at=mail.received_at,
                url=_GMAIL_URL.format(thread_id=mail.thread_id),
            )
        )
    return [
        InboxGroup(group=group, mails=grouped[group]) for group in MailGroup if group in grouped
    ]


async def reply_habits(user_id: str) -> list[ReplyHabitResponse]:
    """Return each kind of reply that may go by itself, as the user has taken it so far."""
    kept = {habit.kind: habit for habit in await reply_habit_repository.of_user(user_id)}
    return [
        _shown(kept.get(kind) or ReplyHabit(user_id=user_id, kind=kind))
        for kind in ReplyKind
        if kind in MAY_GO_BY_ITSELF
    ]


def _shown(habit: ReplyHabit) -> ReplyHabitResponse:
    is_offered = habit.streak >= TRUSTED_AFTER and not habit.is_auto and habit.declined_at is None
    return ReplyHabitResponse(
        kind=habit.kind,
        streak=habit.streak,
        is_auto=habit.is_auto,
        auto_sent=habit.auto_sent,
        is_offered=is_offered,
    )


async def decide_habit(user_id: str, kind: ReplyKind, *, is_auto: bool) -> None:
    """Let GAIA send a kind of reply by itself, or have it ask again and not offer it any more."""
    declined_at = None if is_auto else datetime.now(UTC)
    await reply_habit_repository.decide(
        user_id, kind, ReplyHabitUpdate(is_auto=is_auto, declined_at=declined_at)
    )
