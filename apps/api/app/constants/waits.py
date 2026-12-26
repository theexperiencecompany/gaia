"""Waits: something GAIA asked the user to do, and who to pick back up once it is done."""

from collections.abc import Mapping
from datetime import timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import Final


class WaitCondition(StrEnum):
    """What the user was asked to do; the subject id names which one."""

    #: subject: the integration id.
    INTEGRATION_CONNECTED = "integration_connected"
    #: subject: the workflow id.
    WORKFLOW_TRIGGER_CONFIGURED = "workflow_trigger_configured"
    #: subject: the conversation the question was asked in; subject_name is the question.
    QUESTION_ANSWERED = "question_answered"


class WaiterKind(StrEnum):
    """What gets picked back up; the waiter id names which one."""

    #: waiter id: the conversation id.
    CHAT = "chat"
    #: waiter id: the tracked todo id.
    TODO = "todo"
    #: waiter id: the workflow id.
    WORKFLOW = "workflow"


class AskAnnouncement(StrEnum):
    """Where a question stands in reaching the user: queued for the next ask batch, or told already."""

    PENDING = "pending"
    #: Taken by an ask batch that has not told the user yet; free again once its lease passes.
    CLAIMED = "claimed"
    SENT = "sent"
    #: Needed no telling: a connection the run waited on while it was already connected.
    SKIPPED = "skipped"


#: How long an ask batch holds the asks it took, before a lost one's asks go to the next batch:
#: longer than the 30-minute job deadline, so a batch still running never has its asks taken.
ASK_CLAIM_LEASE: Final = timedelta(minutes=35)
#: How long an unanswered ask to do something (connect, configure) keeps its waiter.
ASK_TTL: Final = timedelta(days=7)
#: How long an unanswered question holds its owner's schedule before it expires quietly.
QUESTION_TTL: Final = timedelta(days=3)
#: How long an unanswered ask keeps its waiter, by condition, counted from the latest ask.
WAIT_TTL: Final[Mapping[WaitCondition, timedelta]] = MappingProxyType(
    {
        WaitCondition.INTEGRATION_CONNECTED: ASK_TTL,
        WaitCondition.WORKFLOW_TRIGGER_CONFIGURED: ASK_TTL,
        WaitCondition.QUESTION_ANSWERED: QUESTION_TTL,
    }
)
#: The retention horizon: past the longest live ask, the purge deletes the row.
WAIT_TTL_SECONDS: Final = int(max(WAIT_TTL.values()).total_seconds())
#: The worker job that picks one waiter back up.
RESUME_WAITER_TASK: Final = "resume_waiter"
#: Tries before a resume that keeps failing gives up, leaving its wait for the next report.
RESUME_WAITER_MAX_TRIES: Final = 5
#: How long a resume job holds its claimed wait; past it, a job that died mid-resume loses it.
RESUME_WAITER_LEASE: Final = timedelta(hours=1)
#: First retry delay of a failed resume; each later try doubles it.
RESUME_WAITER_RETRY_DELAY: Final = timedelta(seconds=30)
#: The synthetic trigger name a woken tracked todo run sees as its origin.
WAIT_MET_TRIGGER: Final = "gaia_wait_met"
#: The trigger name of the run its question's answer continues, on the thread that asked.
QUESTION_ANSWERED_TRIGGER: Final = "gaia_question_answered"
#: The workflow run context key carrying why the run was started.
WAIT_MET_CONTEXT_KEY: Final = "wait_met"
#: What the user typed to answer a workflow run's question, which may authorize the run it resumes.
#: Only the question's own resume sets it: a run-now's context never carries it in.
ANSWERED_CONTEXT_KEY: Final = "answered_in_their_words"
