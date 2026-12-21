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
    BriefFailed,
    BrowserAsk,
    ExpiryCause,
    MemoriesAdded,
    MemorySource,
    QuestionAsk,
    RunAfter,
    RunBlock,
    RunNotDone,
    RunSubject,
    TellFact,
    TodoAttention,
    TodoState,
    WatchFired,
    WorkflowPaused,
    WorkflowsSetUp,
    WrittenTell,
)


def _days(days: int | None) -> str:
    return "a day" if days in (None, 1) else f"{days} days"


def _joined(names: Sequence[str]) -> str:
    """Say names the way people list them: "Gmail", "Gmail and Slack", "Gmail, Slack and Notion"."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _is_are(names: Sequence[str]) -> str:
    return "is" if len(names) == 1 else "are"


def _todo(fact: TodoAttention) -> WrittenTell:
    template = {
        TodoState.OVERDUE: text.TODO_OVERDUE,
        TodoState.EXPIRED: text.TODO_EXPIRED,
        TodoState.DORMANT: text.TODO_DORMANT,
    }[fact.state]
    message = template.format(todo=fact.todo, days=_days(fact.days))
    if fact.finding:
        message = f"{message} {fact.finding}"
    return WrittenTell(title=text.TODO_HEADER, message=message)


def _watch_fired(fact: WatchFired) -> WrittenTell:
    return WrittenTell(
        title=text.WATCH_FIRED_HEADER, message=text.WATCH_FIRED.format(todo=fact.todo)
    )


def _workflows_set_up(fact: WorkflowsSetUp) -> WrittenTell:
    (only, *rest) = fact.workflows
    message = (
        text.WORKFLOWS_SET_UP_MANY.format(
            integration=fact.integration,
            workflows=_joined([f"“{title}”" for title in fact.workflows]),
        )
        if rest
        else text.WORKFLOWS_SET_UP_ONE.format(integration=fact.integration, workflow=only)
    )
    return WrittenTell(title=text.WORKFLOWS_SET_UP_HEADER, message=message)


_MEMORY_SOURCES = {
    MemorySource.INBOX: text.MEMORIES_FROM_INBOX,
    MemorySource.PAST_CONVERSATIONS: text.MEMORIES_FROM_PAST_CHATS,
}


def _memories(fact: MemoriesAdded) -> WrittenTell:
    template = text.MEMORIES_AND_HOLO_CARD if fact.holo_card_ready else text.MEMORIES_ADDED
    source = _MEMORY_SOURCES[fact.learned_from]
    return WrittenTell(title=text.MEMORIES_HEADER, message=template.format(source=source))


def _workflow_paused(fact: WorkflowPaused) -> WrittenTell:
    apps = fact.missing_apps
    message = text.WORKFLOW_PAUSED_FOR_APPS.format(
        workflow=fact.workflow, apps=_joined(apps), is_are=_is_are(apps)
    )
    return WrittenTell(title=text.WORKFLOW_PAUSED_HEADER, message=message)


def _account(fact: AccountSignedOut) -> WrittenTell:
    name = f"{fact.integration} ({fact.account})" if fact.account else fact.integration
    template = {
        ExpiryCause.EXPIRED: text.ACCOUNT_EXPIRED,
        ExpiryCause.REVOKED: text.ACCOUNT_REVOKED,
        None: text.ACCOUNT_LOST,
    }[fact.cause]
    message = template.format(integration=name)
    if fact.paused_workflows:
        workflows = [f"“{title}”" for title in fact.paused_workflows]
        message += text.ACCOUNT_PAUSED_WORKFLOWS.format(
            workflows=_joined(workflows), is_are=_is_are(workflows)
        )
    return WrittenTell(
        title=text.ACCOUNT_HEADER.format(integration=fact.integration), message=message
    )


def _allowance(fact: AllowanceNotice) -> WrittenTell:
    template = {
        AllowanceState.NEARLY_USED: text.ALLOWANCE_NEARLY_USED,
        AllowanceState.TODOS_PAUSED: text.TODOS_PAUSED,
    }[fact.state]
    return WrittenTell(title=text.ALLOWANCE_HEADER, message=template.format(resets=fact.resets_on))


def _run(fact: RunNotDone) -> WrittenTell:
    noun = "workflow" if fact.subject is RunSubject.WORKFLOW else "todo"
    subject = f"Your “{fact.title}” {noun}"
    if fact.block is RunBlock.FAILED:
        message = (
            text.RUN_FAILED.format(subject=subject, attempts=fact.attempts)
            if fact.attempts and fact.attempts > 1
            else text.RUN_FAILED_ONCE.format(subject=subject)
        )
    else:
        message = {
            RunBlock.OUT_OF_DAILY_USAGE: text.RUN_OUT_OF_DAILY_USAGE,
            RunBlock.OUT_OF_MONTHLY_ALLOWANCE: text.RUN_OUT_OF_MONTHLY_ALLOWANCE,
            RunBlock.OUT_OF_RUNS_TODAY: text.RUN_OUT_OF_RUNS_TODAY,
            RunBlock.NOT_ON_PLAN: text.RUN_NOT_ON_PLAN,
        }[fact.block].format(subject=subject)
    if fact.after is RunAfter.NEXT_OCCURRENCE:
        message += text.RUN_NEXT_OCCURRENCE
    elif fact.after is RunAfter.AFTER_RESET:
        message += text.RUN_AFTER_RESET.format(on=f" on {fact.resets}" if fact.resets else "")
    elif fact.after is RunAfter.STOPPED:
        message += text.RUN_STOPPED
    if fact.pro_lifts_it:
        message += text.PRO_LIFTS_IT
    return WrittenTell(title=text.RUN_HEADER.format(title=fact.title), message=message)


def _brief_failed(fact: BriefFailed) -> WrittenTell:
    del fact
    return WrittenTell(title=text.BRIEF_FAILED_HEADER, message=text.BRIEF_FAILED)


def _dormant_list(todos: Sequence[TodoAttention]) -> WrittenTell:
    """Several todos gone quiet, as one list rather than one nudge each."""
    items = [text.TODOS_DORMANT_ITEM.format(todo=t.todo, days=_days(t.days)) for t in todos]
    message = "\n".join([text.TODOS_DORMANT_INTRO, *items, text.TODOS_DORMANT_OUTRO])
    return WrittenTell(title=text.TODO_HEADER, message=message)


@singledispatch
def _fixed(fact: object) -> WrittenTell | None:
    """Return None for a fact whose content varies: it has no fixed message, GAIA's writer words it."""
    del fact
    return None


for _render in (
    _todo,
    _watch_fired,
    _memories,
    _workflows_set_up,
    _workflow_paused,
    _account,
    _allowance,
    _brief_failed,
    _run,
):
    _fixed.register(_render)


def fixed_message(facts: Sequence[TellFact]) -> WrittenTell | None:
    """Return the fixed message for a fixed event's facts; None when they vary and GAIA writes them."""
    dormant = [f for f in facts if isinstance(f, TodoAttention) and f.state is TodoState.DORMANT]
    if len(facts) > 1 and len(dormant) == len(facts):
        return _dormant_list(dormant)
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
