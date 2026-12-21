"""Fixed events read like a text from a person: one fixed message each, never a model call."""

import pytest

from app.models.tell_models import (
    AccountSignedOut,
    AllowanceNotice,
    AllowanceState,
    ApprovalAsk,
    AskedWhere,
    BriefFailed,
    ExpiryCause,
    HeldResults,
    MemoriesAdded,
    MemorySource,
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
from app.services.conversation.fixed_text import fixed_message

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("fact", "title", "message"),
    [
        (
            TodoAttention(todo="Suggest a podcast", state=TodoState.OVERDUE, days=3),
            "A todo needs a look",
            "Your “Suggest a podcast” todo is 3 days overdue and has nothing scheduled.",
        ),
        (
            TodoAttention(todo="Suggest a podcast", state=TodoState.OVERDUE, days=1),
            "A todo needs a look",
            "Your “Suggest a podcast” todo is a day overdue and has nothing scheduled.",
        ),
        (
            TodoAttention(
                todo="Renew passport",
                state=TodoState.EXPIRED,
                finding="The appointment page now asks for a new form.",
            ),
            "A todo needs a look",
            "Your “Renew passport” todo has passed its end date and has nothing left "
            "scheduled. The appointment page now asks for a new form.",
        ),
        (
            TodoAttention(todo="Learn Spanish", state=TodoState.DORMANT, days=40),
            "A todo needs a look",
            "Your “Learn Spanish” todo hasn't moved in 40 days. Still want it?",
        ),
        (BriefFailed(), "Your brief", "Something went wrong with today's brief."),
        (
            WatchFired(todo="Chase Acme"),
            "Update on a todo",
            "Something your “Chase Acme” todo is watching for just happened.",
        ),
        (
            WorkflowsSetUp(integration="Gmail", workflows=("Inbox digest",)),
            "New workflows",
            "After you connected Gmail, I set up the “Inbox digest” workflow for you.",
        ),
        (
            WorkflowsSetUp(integration="Gmail", workflows=("Inbox digest", "Reply drafts")),
            "New workflows",
            "After you connected Gmail, I set up these workflows for you: “Inbox digest” and "
            "“Reply drafts”.",
        ),
        (
            MemoriesAdded(learned_from=MemorySource.INBOX),
            "New memories",
            "I picked up a few new things about you from your inbox.",
        ),
        (
            MemoriesAdded(learned_from=MemorySource.INBOX, holo_card_ready=True),
            "New memories",
            "I picked up a few new things about you from your inbox, and your holo card is ready.",
        ),
        (
            MemoriesAdded(learned_from=MemorySource.PAST_CONVERSATIONS),
            "New memories",
            "I picked up a few new things about you from our past chats.",
        ),
        (
            WorkflowPaused(workflow="Morning digest", missing_apps=("Gmail",)),
            "A workflow is paused",
            "Your “Morning digest” workflow is paused because Gmail is not connected. "
            "Reconnect and it picks up again on its own.",
        ),
        (
            WorkflowPaused(workflow="Morning digest", missing_apps=("Gmail", "Slack", "Notion")),
            "A workflow is paused",
            "Your “Morning digest” workflow is paused because Gmail, Slack and Notion are not "
            "connected. Reconnect and it picks up again on its own.",
        ),
        (
            AccountSignedOut(integration="Gmail", cause=ExpiryCause.EXPIRED),
            "Reconnect Gmail",
            "Your Gmail sign-in expired, so I can't use it until you reconnect.",
        ),
        (
            AccountSignedOut(
                integration="Gmail",
                account="work",
                cause=ExpiryCause.REVOKED,
                paused_workflows=("Inbox desk", "Weekly invoices"),
            ),
            "Reconnect Gmail",
            "Access to your Gmail (work) account was removed, so I can't use it until you "
            "reconnect. “Inbox desk” and “Weekly invoices” are paused until then.",
        ),
        (
            AccountSignedOut(integration="Slack", paused_workflows=("Standup",)),
            "Reconnect Slack",
            "I've lost access to your Slack account until you reconnect. “Standup” is paused "
            "until then.",
        ),
        (
            AllowanceNotice(state=AllowanceState.NEARLY_USED, resets_on="January 15"),
            "Your allowance",
            "You've used most of this month's allowance. If it runs out, chat, workflows and "
            "tracked todos pause until January 15.",
        ),
        (
            AllowanceNotice(state=AllowanceState.TODOS_PAUSED, resets_on="January 15"),
            "Your allowance",
            "Your tracked todos are paused until January 15, when your allowance resets.",
        ),
        (
            RunNotDone(
                subject=RunSubject.TRACKED_TODO,
                title="Suggest a podcast",
                block=RunBlock.FAILED,
                attempts=3,
                after=RunAfter.NEXT_OCCURRENCE,
            ),
            "Suggest a podcast didn't run",
            "Your “Suggest a podcast” todo didn't go through after 3 tries. I'll try again at "
            "its next scheduled time.",
        ),
        (
            RunNotDone(
                subject=RunSubject.TRACKED_TODO,
                title="Suggest a podcast",
                block=RunBlock.FAILED,
                attempts=2,
            ),
            "Suggest a podcast didn't run",
            "Your “Suggest a podcast” todo didn't go through after 2 tries.",
        ),
        (
            RunNotDone(subject=RunSubject.WORKFLOW, title="Invoices", block=RunBlock.FAILED),
            "Invoices didn't run",
            "Your “Invoices” workflow didn't go through.",
        ),
        (
            RunNotDone(
                subject=RunSubject.WORKFLOW,
                title="Invoices",
                block=RunBlock.FAILED,
                attempts=1,
                after=RunAfter.STOPPED,
            ),
            "Invoices didn't run",
            "Your “Invoices” workflow didn't go through. It's stopped until you take a look.",
        ),
        (
            RunNotDone(
                subject=RunSubject.WORKFLOW,
                title="Inbox digest",
                block=RunBlock.OUT_OF_DAILY_USAGE,
                after=RunAfter.AFTER_RESET,
                pro_lifts_it=True,
            ),
            "Inbox digest didn't run",
            "Your “Inbox digest” workflow couldn't run because you've used today's allowance. "
            "It runs again after the reset. Pro gives you a lot more room.",
        ),
        (
            RunNotDone(
                subject=RunSubject.WORKFLOW,
                title="Inbox digest",
                block=RunBlock.OUT_OF_MONTHLY_ALLOWANCE,
                after=RunAfter.AFTER_RESET,
                resets="January 15",
            ),
            "Inbox digest didn't run",
            "Your “Inbox digest” workflow couldn't run because you've used this month's "
            "allowance. It runs again after the reset on January 15.",
        ),
        (
            RunNotDone(
                subject=RunSubject.WORKFLOW, title="Inbox digest", block=RunBlock.OUT_OF_RUNS_TODAY
            ),
            "Inbox digest didn't run",
            "Your “Inbox digest” workflow couldn't run because you've used today's workflow runs.",
        ),
        (
            RunNotDone(
                subject=RunSubject.WORKFLOW,
                title="Inbox digest",
                block=RunBlock.NOT_ON_PLAN,
                pro_lifts_it=True,
            ),
            "Inbox digest didn't run",
            "Your “Inbox digest” workflow couldn't run because automated runs aren't on your "
            "plan. Pro gives you a lot more room.",
        ),
    ],
)
def test_a_fixed_event_reads_like_a_text(fact: TellFact, title: str, message: str) -> None:
    assert fixed_message((fact,)) == WrittenTell(title=title, message=message)


@pytest.mark.parametrize(
    "facts",
    [
        (HeldResults(results=("Acme: a new lead",)),),
        (ApprovalAsk(action="Send the invoice", answered=AskedWhere.REPLY_HERE),),
        (
            MemoriesAdded(learned_from=MemorySource.INBOX),
            MemoriesAdded(learned_from=MemorySource.PAST_CONVERSATIONS),
        ),
    ],
    ids=["varies", "an-ask", "several-facts"],
)
def test_content_that_varies_is_left_to_gaias_writer(facts: tuple[TellFact, ...]) -> None:
    assert fixed_message(facts) is None


def test_several_quiet_todos_read_as_one_list() -> None:
    assert fixed_message(
        (
            TodoAttention(todo="Learn Spanish", state=TodoState.DORMANT, days=40),
            TodoAttention(todo="Fix the bike", state=TodoState.DORMANT, days=1),
        )
    ) == WrittenTell(
        title="A todo needs a look",
        message="A few of your todos haven't moved in a while:\n"
        "- “Learn Spanish”, untouched for 40 days\n"
        "- “Fix the bike”, untouched for a day\n"
        "Still want them?",
    )
