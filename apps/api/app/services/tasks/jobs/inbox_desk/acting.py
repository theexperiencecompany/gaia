"""Carrying out a morning at the desk: threads followed first, then all the rest in one transaction."""

from collections import Counter
from datetime import date

from app.agents.prompts.inbox_desk_prompts import (
    DESK_ACCOUNT_UNREAD,
    DESK_ASK_ABOUT_LIST,
    DESK_LEFT_OVER,
    DESK_SENDER_NOTED,
)
from app.constants.briefing import BriefItemSource
from app.constants.error_codes import TASK_RULE_BROKEN
from app.constants.notifications import ProactiveMessageClass
from app.constants.task_work import InboxDeskAsk
from app.constants.tasks import (
    TASK_TITLE_MAX_CHARS,
    TaskAssignee,
    TaskDelivery,
    TaskDocumentKind,
    TaskFlag,
    TaskOrigin,
)
from app.db.repositories.mail_senders import mail_sender_repository
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.inbox_desk_models import MailKind
from app.models.outbox_models import Owed, TaskMessage
from app.models.task_models import DeskProgress, TaskAnswer, TaskDocument, TaskExtras
from app.schemas.tasks import DueInput, TaskCreateRequest
from app.services.briefing.held import HeldSource, brief_carries_today, hold_for_brief
from app.services.canvas_markdown import starting_canvas
from app.services.conversation_service import get_or_create_task_conversation
from app.services.tasks import writing
from app.services.tasks.jobs.inbox_desk.deciding import DeskDecision, Sorted
from app.services.tasks.jobs.inbox_desk.reading import DeskFacts
from app.services.tasks.jobs.shape import JobRun, Writer
from app.services.tasks.notes import add_to_activity
from app.services.tasks.threads import Opening, open_thread
from app.utils.errors import AppError
from app.utils.general_utils import clip_text
from shared.py.wide_events import log

#: Open tasks read to see whether something is on the user's list already.
_LIST_READ = 500
_FLAGS = {
    MailKind.REPLY: TaskFlag.NEEDS_REPLY,
    MailKind.WAITING: TaskFlag.WAITING_FOR_REPLY,
    MailKind.ACT: TaskFlag.ACTION_NEEDED,
}


async def act(wake: JobRun, facts: DeskFacts, decision: DeskDecision, _writer: Writer) -> str:
    """Follow what needs the user, then keep, report and count the morning all together.

    A thread already followed is left alone, so a morning that broke off is safe to do again.
    """
    today = wake.now.astimezone(wake.zone).date()
    followed = 0
    for each in decision.threads:
        if each.said.kind.is_followed:
            followed += await _follow(wake, each, today)
    lines = report_lines(facts, decision)
    asks_about_list = should_ask_about_list(facts, decision, lines)
    if asks_about_list:
        lines.append(DESK_ASK_ABOUT_LIST)
    read = sum(sum(account.counts.values()) for account in facts.accounts)
    summary = (
        f"Read {read} new emails in {len(facts.accounts)} inboxes, followed {followed} threads"
    )
    await _settle(wake, facts, decision, lines, asked_on=today if asks_about_list else None)
    log.set_ns("inbox_desk", mails=read, followed=followed, lines=len(lines))
    return summary


def report_lines(facts: DeskFacts, decision: DeskDecision) -> list[str]:
    """Write the morning's findings, a line each: what is on their calendar, what is worth a mention, what GAIA learned."""
    report = decision.report
    return [
        *(DESK_ACCOUNT_UNREAD.format(account=name) for name in facts.unread),
        *(_placed(each) for each in decision.threads if each.said.finding.strip()),
        *(line.strip() for line in report.fyi if line.strip()),
        *(DESK_SENDER_NOTED.format(line=note.line.strip()) for note in report.senders),
        *([report.suggestion.strip()] if report.suggestion.strip() else []),
    ]


def _placed(each: Sorted) -> str:
    finding = each.said.finding.strip()
    return f"{finding} · {each.thread.where}" if each.thread.where else finding


def should_ask_about_list(facts: DeskFacts, decision: DeskDecision, lines: list[str]) -> bool:
    """Whether to ask, once ever, if the user wants what mail asks of them on their own list."""
    if not lines or InboxDeskAsk.TODOS in facts.progress.asked or decision.suggested is not None:
        return False
    return any(each.said.kind is MailKind.ACT for each in decision.threads)


async def _follow(wake: JobRun, each: Sorted, today: date) -> bool:
    """Open a thread's task, which reads it whole and drafts; False when it cannot be followed."""
    said, desk = each.said, wake.task
    title = clip_text(said.title.strip(), TASK_TITLE_MAX_CHARS)
    is_ahead = said.act_by is not None and said.act_by >= today
    try:
        opened = await open_thread(
            desk.user_id,
            ExternalRef(
                source=ExternalRefSource.GMAIL_THREAD, id=each.thread.id, account=each.account.id
            ),
            TaskCreateRequest(
                title=title,
                assignee=TaskAssignee.GAIA,
                parent_id=desk.id,
                due=DueInput(on=said.act_by) if is_ahead else None,
                delivery=TaskDelivery.NOW,
            ),
            wake.zone_name,
            Opening(
                TaskExtras(
                    origin=TaskOrigin.SYSTEM,
                    flags=[_FLAGS[said.kind]],
                    notes={TaskDocumentKind.CANVAS: starting_canvas(title)},
                ),
                is_read=False,
            ),
        )
    except AppError as refused:
        if refused.code != TASK_RULE_BROKEN:
            raise
        # Gone from Gmail since it was read, or GAIA's own: there is nothing to follow.
        log.warning("inbox_desk.thread_not_followed", why=refused.message)
        return False
    return not opened.was_open


@unit_of_work
async def _settle(
    wake: JobRun,
    facts: DeskFacts,
    decision: DeskDecision,
    lines: list[str],
    *,
    asked_on: date | None,
) -> None:
    """Report, remember and move on together, so no mail is reported twice or passed over."""
    desk = await task_repository.lock(wake.task.id, user_id=wake.task.user_id)
    if desk is None or desk.completed_at is not None:
        return
    today, report = wake.now.astimezone(wake.zone).date(), decision.report
    await _tell(desk, wake, lines)
    await task_repository.note_desk_progress(
        desk.id,
        DeskProgress(
            processed_at={each.id: int(each.read_at.timestamp()) for each in facts.accounts},
            asked={InboxDeskAsk.TODOS: asked_on} if asked_on is not None else {},
        ),
    )
    counts: Counter[str] = Counter()
    for account in facts.accounts:
        counts += account.counts
    await mail_sender_repository.count_day(desk.user_id, counts, facts.senders, today)
    await mail_sender_repository.conclude(desk.user_id, report.senders)
    if decision.suggested is not None:
        await mail_sender_repository.note_suggested(desk.user_id, decision.suggested, today)
    await _put_on_their_list(desk, wake, decision)
    await _leave_to_agent(desk, wake, decision)
    said = "; ".join(lines) or "nothing to report"
    await add_to_activity(
        desk.user_id, desk.id, f"- {wake.now.isoformat(timespec='seconds')} {said}"
    )


@unit_of_work
async def _tell(desk: TaskDocument, wake: JobRun, lines: list[str]) -> None:
    """Put the findings in this morning's brief, or send them when none comes today."""
    if not lines or desk.delivery is TaskDelivery.SILENT:
        return
    if desk.delivery is TaskDelivery.BRIEF and await brief_carries_today(desk.user_id):
        chat_id = await get_or_create_task_conversation(desk.user_id, desk.id, desk.title)
        await hold_for_brief(
            desk.user_id, HeldSource(BriefItemSource.TASK, desk.id, desk.title, chat_id), lines
        )
        return
    await outbox_repository.add(
        [
            Owed(
                payload=TaskMessage(
                    user_id=desk.user_id,
                    task_id=desk.id,
                    about=wake.occasion,
                    message="\n".join(lines),
                    message_class=ProactiveMessageClass.ROUTINE,
                    trigger_type=wake.trigger_type,
                ),
                key=f"{desk.id}:{wake.occasion}",
            )
        ],
        user_id=desk.user_id,
    )


async def _put_on_their_list(desk: TaskDocument, wake: JobRun, decision: DeskDecision) -> None:
    """Add what a rule of theirs wants on the user's own list, leaving out what is there."""
    items = decision.report.list_items
    if not items:
        return
    there = {
        task.title.casefold()
        for task in await task_repository.list_open(desk.user_id, limit=_LIST_READ)
        if task.assignee is TaskAssignee.USER
    }
    for item in items:
        title = clip_text(item.title.strip(), TASK_TITLE_MAX_CHARS)
        if not title or title.casefold() in there:
            continue
        there.add(title.casefold())
        due = DueInput(on=item.due) if item.due is not None else None
        await writing.create_task(
            desk.user_id,
            TaskCreateRequest(title=title, assignee=TaskAssignee.USER, due=due),
            wake.zone_name,
            extras=TaskExtras(origin=TaskOrigin.CHAT),
        )


async def _leave_to_agent(desk: TaskDocument, wake: JobRun, decision: DeskDecision) -> None:
    """Start a run of GAIA's agent on what other apps need, and on the rules code does not carry out."""
    work = [
        f"- {each.said.work.strip()} (from {each.said.title.strip() or each.thread.id})"
        for each in decision.threads
        if each.said.work.strip()
    ]
    work += [f"- The user's rule for every morning: {rule}" for rule in decision.report.rules_left]
    if work:
        await task_event_repository.answer(
            desk.user_id,
            desk.id,
            f"left_over:{wake.occasion}",
            TaskAnswer(note=DESK_LEFT_OVER.format(work="\n".join(work)), is_left_over=True),
            wake.now,
        )
