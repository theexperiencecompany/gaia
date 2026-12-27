"""Turn a fact about a fixed event into its fixed message; no model writes these, since they never vary.

A fact here has one well-written text per case (app.constants.fixed_messages); every other
fact varies with its content and GAIA's writer words it (tell_writer).
"""

from collections.abc import Sequence
from functools import singledispatch

from app.constants import fixed_messages as text
from app.models.tell_models import (
    AccountSignedOut,
    AllowanceNotice,
    AllowanceState,
    ApprovalAsk,
    AskedAgain,
    BriefFailed,
    BrowserAsk,
    ExpiryCause,
    MemoriesAdded,
    MemorySource,
    QuestionAsk,
    RunAfter,
    RunNotDone,
    TasksSetUp,
    TasksTidied,
    TellFact,
    WatchFired,
    WrittenTell,
)


def _joined(names: Sequence[str]) -> str:
    """Say names the way people list them: "Gmail", "Gmail and Slack", "Gmail, Slack and Notion"."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _is_are(names: Sequence[str]) -> str:
    return "is" if len(names) == 1 else "are"


def _watch_fired(fact: WatchFired) -> WrittenTell:
    return WrittenTell(
        title=text.WATCH_FIRED_HEADER.format(task=fact.task),
        message=text.WATCH_FIRED.format(task=fact.task),
    )


def _tasks_set_up(fact: TasksSetUp) -> WrittenTell:
    names = _joined([f"“{title}”" for title in fact.tasks])
    return WrittenTell(
        title=text.TASKS_SET_UP_HEADER,
        message=text.TASKS_SET_UP.format(integration=fact.integration, tasks=names),
    )


_MEMORY_SOURCES = {
    MemorySource.INBOX: text.MEMORIES_FROM_INBOX,
    MemorySource.PAST_CONVERSATIONS: text.MEMORIES_FROM_PAST_CHATS,
}


def _memories(fact: MemoriesAdded) -> WrittenTell:
    template = text.MEMORIES_AND_HOLO_CARD if fact.holo_card_ready else text.MEMORIES_ADDED
    source = _MEMORY_SOURCES[fact.learned_from]
    return WrittenTell(title=text.MEMORIES_HEADER, message=template.format(source=source))


def _account(fact: AccountSignedOut) -> WrittenTell:
    name = f"{fact.integration} ({fact.account})" if fact.account else fact.integration
    template = {
        ExpiryCause.EXPIRED: text.ACCOUNT_EXPIRED,
        ExpiryCause.REVOKED: text.ACCOUNT_REVOKED,
        None: text.ACCOUNT_LOST,
    }[fact.cause]
    message = template.format(integration=name)
    if fact.paused_tasks:
        tasks = [f"“{title}”" for title in fact.paused_tasks]
        message += text.ACCOUNT_PAUSED_TASKS.format(tasks=_joined(tasks), is_are=_is_are(tasks))
    return WrittenTell(
        title=text.ACCOUNT_HEADER.format(integration=fact.integration), message=message
    )


def _allowance(fact: AllowanceNotice) -> WrittenTell:
    template = {
        AllowanceState.NEARLY_USED: text.ALLOWANCE_NEARLY_USED,
        AllowanceState.TASKS_PAUSED: text.TASKS_PAUSED,
    }[fact.state]
    return WrittenTell(title=text.ALLOWANCE_HEADER, message=template.format(resets=fact.resets_on))


def _named(titles: Sequence[str], count: int) -> str:
    """Name a few tasks and count the rest: "“Renew passport”, “Call Tom” and 4 more"."""
    names = [f"“{title}”" for title in titles]
    if count == len(names):
        return _joined(names)
    return text.TIDY_AND_MORE.format(named=", ".join(names), count=count - len(names))


def _tidied(fact: TasksTidied) -> WrittenTell:
    said: list[str] = []
    for titles, count, one, many in (
        (fact.closed, fact.closed_count, text.TIDY_CLOSED_ONE, text.TIDY_CLOSED),
        (fact.asked, fact.asked_count, text.TIDY_ASKED_ONE, text.TIDY_ASKED),
    ):
        if count:
            template = one if count == 1 else many
            said.append(template.format(tasks=_named(titles, count), count=count))
    return WrittenTell(title=text.TIDY_HEADER, message="\n\n".join(said))


_RUN_AFTER = {
    RunAfter.NEXT_OCCURRENCE: text.RUN_NEXT_OCCURRENCE,
    RunAfter.STOPPED: text.RUN_STOPPED,
}


def _run(fact: RunNotDone) -> WrittenTell:
    template = text.RUN_FAILED if fact.attempts > 1 else text.RUN_FAILED_ONCE
    why = f" {fact.why}" if fact.why is not None else ""
    return WrittenTell(
        title=text.RUN_HEADER.format(title=fact.title),
        message=template.format(title=fact.title, attempts=fact.attempts)
        + why
        + _RUN_AFTER[fact.after],
    )


def _asked_again(fact: AskedAgain) -> WrittenTell:
    return WrittenTell(
        title=text.ASKED_AGAIN_HEADER.format(task=fact.task),
        message=text.ASKED_AGAIN.format(asks=fact.asks),
    )


def _brief_failed(fact: BriefFailed) -> WrittenTell:
    del fact
    return WrittenTell(title=text.BRIEF_FAILED_HEADER, message=text.BRIEF_FAILED)


@singledispatch
def _fixed(fact: object) -> WrittenTell | None:
    """Return None for a fact whose content varies: it has no fixed message, GAIA's writer words it."""
    del fact
    return None


for _render in (
    _watch_fired,
    _memories,
    _tasks_set_up,
    _account,
    _allowance,
    _tidied,
    _brief_failed,
    _run,
    _asked_again,
):
    _fixed.register(_render)


def fixed_message(facts: Sequence[TellFact]) -> WrittenTell | None:
    """Return the fixed message for a fixed event's facts; None when they vary and GAIA writes them."""
    return _fixed(facts[0]) if len(facts) == 1 else None


def fallback_message(facts: Sequence[TellFact]) -> WrittenTell | None:
    """Return the message that carries the asks' own words when GAIA's writer cannot; None when a fact is no ask."""
    lines: list[str] = []
    for fact in facts:
        match fact:
            case QuestionAsk(question=question):
                lines.append(text.ASK_FALLBACK_QUESTION.format(question=question))
            case ApprovalAsk(action=action):
                lines.append(text.ASK_FALLBACK_APPROVAL.format(action=action))
            case BrowserAsk(step=step):
                lines.append(text.ASK_FALLBACK_BROWSER.format(step=step))
            case _:
                return None
    return WrittenTell(title=text.ASK_FALLBACK_HEADER, message="\n".join(lines)) if lines else None
