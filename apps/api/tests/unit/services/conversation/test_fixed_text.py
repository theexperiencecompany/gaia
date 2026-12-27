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
    RunNotDone,
    TasksSetUp,
    TasksTidied,
    TellFact,
    WatchFired,
    WrittenTell,
)
from app.services.conversation.fixed_text import fixed_message

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("fact", "title", "message"),
    [
        (BriefFailed(), "Your brief", "Something went wrong with today's brief."),
        (
            WatchFired(task="Chase Acme"),
            "Chase Acme",
            "Something “Chase Acme” is watching for just happened.",
        ),
        (
            TasksSetUp(integration="Gmail", tasks=("Inbox digest",)),
            "New tasks",
            "After you connected Gmail, I set up “Inbox digest” for you.",
        ),
        (
            TasksSetUp(integration="Gmail", tasks=("Inbox digest", "Reply drafts")),
            "New tasks",
            "After you connected Gmail, I set up “Inbox digest” and “Reply drafts” for you.",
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
            AccountSignedOut(integration="Gmail", cause=ExpiryCause.EXPIRED),
            "Reconnect Gmail",
            "Your Gmail sign-in expired, so I can't use it until you reconnect.",
        ),
        (
            AccountSignedOut(
                integration="Gmail",
                account="work",
                cause=ExpiryCause.REVOKED,
                paused_tasks=("Inbox desk", "Weekly invoices"),
            ),
            "Reconnect Gmail",
            "Access to your Gmail (work) account was removed, so I can't use it until you "
            "reconnect. “Inbox desk” and “Weekly invoices” are paused until then.",
        ),
        (
            AccountSignedOut(integration="Slack", paused_tasks=("Standup",)),
            "Reconnect Slack",
            "I've lost access to your Slack account until you reconnect. “Standup” is paused "
            "until then.",
        ),
        (
            AllowanceNotice(state=AllowanceState.NEARLY_USED, resets_on="January 15"),
            "Your allowance",
            "You've used most of this month's allowance. If it runs out, chat and tasks "
            "pause until January 15.",
        ),
        (
            AllowanceNotice(state=AllowanceState.TASKS_PAUSED, resets_on="January 15"),
            "Your allowance",
            "Your tasks are paused until January 15, when your allowance resets.",
        ),
        (
            TasksTidied(asked=("Renew passport",), asked_count=1),
            "Tidying your tasks",
            "“Renew passport” has sat untouched for two weeks. Still want it? If not, I'll close it "
            "next Sunday.",
        ),
        (
            TasksTidied(
                asked=("Garden", "Taxes", "Call Tom"),
                asked_count=7,
                closed=("Renew passport",),
                closed_count=1,
            ),
            "Tidying your tasks",
            "I closed “Renew passport”, since nobody touched it. You can reopen it any time.\n\n"
            "7 tasks have sat untouched for two weeks: “Garden”, “Taxes”, “Call Tom” and 4 more. "
            "Keep what you still want. I'll close the rest next Sunday.",
        ),
        (
            RunNotDone(title="Suggest a podcast", attempts=3, after=RunAfter.NEXT_OCCURRENCE),
            "Suggest a podcast didn't go through",
            "“Suggest a podcast” didn't go through after 3 tries. I'll try again at its next "
            "scheduled time.",
        ),
        (
            RunNotDone(title="Backup", attempts=2, after=RunAfter.STOPPED),
            "Backup didn't go through",
            "“Backup” didn't go through after 2 tries. It's stopped until you take a look.",
        ),
        (
            RunNotDone(
                title="Numbers",
                attempts=3,
                after=RunAfter.STOPPED,
                why="Google Sheets didn't answer.",
            ),
            "Numbers didn't go through",
            "“Numbers” didn't go through after 3 tries. Google Sheets didn't answer. It's stopped "
            "until you take a look.",
        ),
        (
            RunNotDone(title="Invoices", attempts=1, after=RunAfter.STOPPED),
            "Invoices didn't go through",
            "“Invoices” didn't go through. It's stopped until you take a look.",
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
