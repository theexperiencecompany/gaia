"""Turn a fact about a fixed event into its fixed message; no model writes these, since they never vary.

A fact here has one well-written text per case (app.constants.fixed_messages); every other
fact varies with its content and GAIA's writer words it (tell_writer).
"""

from collections.abc import Sequence

from app.constants import fixed_messages as text
from app.models.tell_models import (
    AccountSignedOut,
    AllowanceNotice,
    AllowanceState,
    ExpiryCause,
    MemoriesAdded,
    RunAfter,
    RunBlock,
    RunNotDone,
    RunSubject,
    TellFact,
    TodoAttention,
    TodoState,
    WorkflowPaused,
    WrittenTell,
)

FixedFact = (
    TodoAttention | MemoriesAdded | WorkflowPaused | AccountSignedOut | AllowanceNotice | RunNotDone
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


def _memories(fact: MemoriesAdded) -> WrittenTell:
    template = text.MEMORIES_AND_HOLO_CARD if fact.holo_card_ready else text.MEMORIES_ADDED
    return WrittenTell(
        title=text.MEMORIES_HEADER, message=template.format(source=fact.learned_from)
    )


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


def fixed_message(facts: Sequence[TellFact]) -> WrittenTell | None:
    """Return the fixed message for a lone fixed fact; None when the facts vary and GAIA writes them."""
    if len(facts) != 1:
        return None
    [fact] = facts
    match fact:
        case TodoAttention():
            return _todo(fact)
        case MemoriesAdded():
            return _memories(fact)
        case WorkflowPaused():
            return _workflow_paused(fact)
        case AccountSignedOut():
            return _account(fact)
        case AllowanceNotice():
            return _allowance(fact)
        case RunNotDone():
            return _run(fact)
        case _:
            return None
