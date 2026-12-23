"""The desk's two questions: what each new thread is, then the rest of the morning's findings."""

import asyncio
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import TypeVar

from pydantic import BaseModel

from app.agents.prompts.inbox_desk_prompts import (
    DESK_REJECTED,
    DESK_REPORT_PROMPT,
    DESK_SORT_PROMPT,
    DESK_UNREADABLE,
)
from app.constants.desk_buckets import DeskBucket
from app.constants.task_work import (
    DESK_CONCLUDE_AFTER_DAYS,
    DESK_FYI_MAX_LINES,
    DESK_LINE_MAX_WORDS,
    DESK_MESSAGE_MAX_CHARS,
    DESK_SUGGEST_AFTER_DAYS,
    DESK_THREAD_MESSAGES,
    DESK_THREADS_A_CALL,
)
from app.models.composio_schemas.gmail import GmailMessageView
from app.models.inbox_desk_models import DeskReport, MailKind, MailSender, SortedMail, SortedThread
from app.services.checked_call import CheckedCall, Rejected, checked_structured_call
from app.services.composio.custom_tools.gmail_constants import GMAIL_SENT_LABEL
from app.services.hil.utils import untrusted_fence
from app.services.mail.email_verdict import user_profile
from app.services.tasks.jobs.inbox_desk.reading import DeskAccount, DeskFacts, DeskThread
from app.services.tasks.jobs.shape import JobRun
from app.utils.general_utils import clip_text

A = TypeVar("A", bound=BaseModel)

DESK_SORT_LABEL = "inbox_desk_sort"
DESK_REPORT_LABEL = "inbox_desk_report"
_AREA = "inbox_desk"
_ATTEMPTS = 3
_NOTHING_MORE = DeskReport(fyi=[], senders=[], suggestion="", list_items=[], rules_left=[])


@dataclass(frozen=True, slots=True)
class Sorted:
    """A thread and what the model made of it."""

    account: DeskAccount
    thread: DeskThread
    said: SortedThread


@dataclass(frozen=True, slots=True)
class DeskDecision:
    """Everything the morning's mail came to."""

    threads: list[Sorted]
    report: DeskReport
    #: The sender a suggestion is about, when one was made.
    suggested: str | None


async def decide(wake: JobRun, facts: DeskFacts) -> DeskDecision:
    """Sort each account's threads, then have the rest of the findings written once."""
    about = await user_profile(wake.task.user_id)
    calls = [
        _sort(wake, facts, about, account, account.threads[at : at + DESK_THREADS_A_CALL])
        for account in facts.accounts
        for at in range(0, len(account.threads), DESK_THREADS_A_CALL)
    ]
    threads = [followable(each) for answers in await asyncio.gather(*calls) for each in answers]
    may_suggest = sender_to_suggest(facts.senders, wake.now.astimezone(wake.zone).date())
    report = await _report(wake, facts, threads, may_suggest)
    return DeskDecision(threads, report, may_suggest if report.suggestion.strip() else None)


def followable(each: Sorted) -> Sorted:
    """Return a thread as the desk treats it: something to do with no day to do it by is a mention, never a task.

    Mail the verdict already found to press on the user stands without a day.
    """
    said = each.said
    if said.kind is not MailKind.ACT or said.act_by or each.thread.bucket is DeskBucket.ACT:
        return each
    return replace(each, said=said.model_copy(update={"kind": MailKind.FYI}))


def sender_to_suggest(senders: dict[str, MailSender], today: date) -> str | None:
    """Return the busiest sender the desk is sure of and never offered to sort in Gmail."""
    sure = [
        sender
        for sender in senders.values()
        if sender.treatment is not None
        and sender.suggested_on is None
        and sender.days >= DESK_SUGGEST_AFTER_DAYS
        and sender.last_seen >= today - timedelta(days=1)
    ]
    return max(sure, key=lambda sender: sender.mails).address if sure else None


def senders_to_conclude(facts: DeskFacts) -> list[str]:
    """Return who wrote today, on enough days before it, and has no conclusion yet."""
    wrote = {address for account in facts.accounts for address in account.counts}
    return sorted(
        address
        for address in wrote & facts.senders.keys()
        if facts.senders[address].treatment is None
        and facts.senders[address].days >= DESK_CONCLUDE_AFTER_DAYS
    )


async def _sort(
    wake: JobRun, facts: DeskFacts, about: str, account: DeskAccount, threads: Sequence[DeskThread]
) -> list[Sorted]:
    fence = untrusted_fence()
    known = {each.from_address for thread in threads for each in thread.messages}
    treated = [
        f"- {address}: {facts.senders[address].treatment}"
        for address in sorted(known & facts.senders.keys())
        if facts.senders[address].treatment
    ]
    written = "\n\n".join(_written(n, thread) for n, thread in enumerate(threads, start=1))
    prompt = DESK_SORT_PROMPT + _facts(
        _today(wake),
        f"What GAIA knows of the user:\n{about}" if about else "",
        _rules(facts),
        "WHAT GAIA CONCLUDED ABOUT SENDERS\n" + "\n".join(treated) if treated else "",
        f"CONNECTED APPS GAIA CAN CHANGE\n{', '.join(facts.apps) or 'none, so work stays empty'}",
        f"THE THREADS in {account.name}\n{fence}\n{written}\n{fence}",
    )

    async def _held(answer: SortedMail) -> SortedMail | Rejected[SortedMail]:
        return _checked(answer, sorting_problems(answer, len(threads), has_apps=bool(facts.apps)))

    answer = await checked_structured_call(
        wake.task.user_id,
        prompt,
        CheckedCall[SortedMail, SortedMail](
            area=_AREA,
            name="sort",
            schema=SortedMail,
            label=DESK_SORT_LABEL,
            attempts=_ATTEMPTS,
            check=_held,
            unreadable=_unreadable,
            salvage=None,
        ),
    )
    return [Sorted(account, threads[said.n - 1], said) for said in answer.threads]


def sorting_problems(answer: SortedMail, asked: int, *, has_apps: bool) -> list[str]:
    """List what in a sorting does not hold."""
    times = Counter(said.n for said in answer.threads)
    problems = [f"thread {n} has no answer" for n in range(1, asked + 1) if not times[n]]
    problems += [f"there is no thread {n}" for n in times if not 1 <= n <= asked]
    problems += [
        f"thread {n} is answered more than once" for n, count in times.items() if count > 1
    ]
    for said in answer.threads:
        if said.kind.is_followed and not said.title.strip():
            problems.append(f"thread {said.n} has no title")
        if _is_long(said.finding):
            problems.append(f"thread {said.n}: finding is over {DESK_LINE_MAX_WORDS} words")
        if said.work.strip() and not has_apps:
            problems.append(f"thread {said.n}: no app is connected, so work is empty")
    return problems


async def _report(
    wake: JobRun, facts: DeskFacts, threads: Sequence[Sorted], may_suggest: str | None
) -> DeskReport:
    """Ask for what is left to say; nothing is asked on a morning with nothing in it."""
    fyi = [thread for account in facts.accounts for thread in account.fyi]
    # One with a finding has its line already.
    fyi += [
        each.thread
        for each in threads
        if each.said.kind is MailKind.FYI and not each.said.finding.strip()
    ]
    to_conclude = senders_to_conclude(facts)
    if not (fyi or facts.rules or may_suggest or to_conclude):
        return _NOTHING_MORE
    fence = untrusted_fence()
    mentions = "\n".join(
        f"- {thread.messages[-1].sender} · {thread.messages[-1].subject} · {thread.messages[-1].snippet}"
        for thread in fyi
    )
    subjects = {
        address: subject
        for account in facts.accounts
        for address, subject in account.subjects.items()
    }
    writers = "\n".join(f"- {each}: {'; '.join(subjects[each])}" for each in to_conclude)
    prompt = DESK_REPORT_PROMPT + _facts(
        _today(wake),
        _rules(facts),
        f"YOU MAY SUGGEST a change for {may_suggest}: {facts.senders[may_suggest].treatment}"
        if may_suggest
        else "Suggest nothing today.",
        f"SENDERS TO CONCLUDE ABOUT, and what they wrote about today\n{fence}\n{writers}\n{fence}"
        if to_conclude
        else "",
        f"MAIL WORTH A MENTION AT MOST\n{fence}\n{mentions}\n{fence}" if fyi else "",
    )

    async def _held(answer: DeskReport) -> DeskReport | Rejected[DeskReport]:
        return _checked(answer, report_problems(answer, to_conclude, facts.rules))

    return await checked_structured_call(
        wake.task.user_id,
        prompt,
        CheckedCall(
            area=_AREA,
            name="report",
            schema=DeskReport,
            label=DESK_REPORT_LABEL,
            attempts=_ATTEMPTS,
            check=_held,
            unreadable=_unreadable,
            salvage=None,
        ),
    )


def report_problems(
    answer: DeskReport, addresses: Sequence[str], rules: Sequence[str]
) -> list[str]:
    """List what in the report does not hold."""
    problems = [
        f'the fyi line "{line}" is over {DESK_LINE_MAX_WORDS} words'
        for line in answer.fyi
        if _is_long(line)
    ]
    if len(answer.fyi) > DESK_FYI_MAX_LINES:
        problems.append(f"fyi has more than {DESK_FYI_MAX_LINES} lines")
    problems += [
        f"{note.address} is not one of the senders"
        for note in answer.senders
        if note.address not in addresses
    ]
    problems += [
        f'"{rule}" is not one of the rules, word for word'
        for rule in answer.rules_left
        if rule not in rules
    ]
    if answer.list_items and not rules:
        problems.append("no rule asks for list_items")
    return problems


def _checked(answer: A, problems: list[str]) -> A | Rejected[A]:
    if not problems:
        return answer
    listed = "\n".join(f"- {problem}" for problem in problems)
    return Rejected(problems, DESK_REJECTED.format(problems=listed))


def _unreadable(problems: list[str], reply: str) -> str:
    return DESK_UNREADABLE.format(problems="; ".join(problems), reply=reply)


def _is_long(line: str) -> bool:
    return len(line.split()) > DESK_LINE_MAX_WORDS


def _facts(*parts: str) -> str:
    return "\n\n".join(part for part in parts if part)


def _today(wake: JobRun) -> str:
    here = wake.now.astimezone(wake.zone)
    return f"It is {here:%A %d %B %Y, %H:%M} for the user, {wake.user.name or wake.user.email}."


def _rules(facts: DeskFacts) -> str:
    return (
        "THE USER'S RULES\n" + "\n".join(f"- {rule}" for rule in facts.rules) if facts.rules else ""
    )


def _written(n: int, thread: DeskThread) -> str:
    guess = thread.bucket.value if thread.bucket is not None else "unsure"
    subject = thread.messages[-1].subject
    lines = [_message(each) for each in thread.messages[-DESK_THREAD_MESSAGES:]]
    return "\n".join([f"THREAD {n} · quick_sort: {guess}", f"Subject: {subject}", *lines])


def _message(message: GmailMessageView) -> str:
    whose = " (the user)" if GMAIL_SENT_LABEL in message.labels else ""
    words = clip_text(message.body or message.snippet, DESK_MESSAGE_MAX_CHARS)
    return f"[{message.time}] {message.sender}{whose} to {message.to}:\n{words}"
