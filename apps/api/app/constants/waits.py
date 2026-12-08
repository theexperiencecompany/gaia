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
    #: subject: the draft id of a workflow not created yet.
    DRAFT_TRIGGER_CONFIGURED = "draft_trigger_configured"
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


#: How long an unanswered ask to do something (connect, configure) keeps its waiter.
ASK_TTL: Final = timedelta(days=7)
#: How long an unanswered question holds its owner's schedule before it expires quietly.
QUESTION_TTL: Final = timedelta(days=3)
#: How long an unanswered ask keeps its waiter, by condition, counted from the latest ask.
WAIT_TTL: Final[Mapping[WaitCondition, timedelta]] = MappingProxyType(
    {
        WaitCondition.INTEGRATION_CONNECTED: ASK_TTL,
        WaitCondition.WORKFLOW_TRIGGER_CONFIGURED: ASK_TTL,
        WaitCondition.DRAFT_TRIGGER_CONFIGURED: ASK_TTL,
        WaitCondition.QUESTION_ANSWERED: QUESTION_TTL,
    }
)
#: The retention horizon: past the longest live ask, the sweep drops the row.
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
#: What a bot reply that answered a question is acknowledged with; the run reports on its own.
QUESTION_ANSWERED_ACK: Final = "Got it, picking that back up."
#: How long a yes to GAIA's question still confirms an irreversible action (a send, a payment, a delete).
IRREVERSIBLE_CONFIRM_WINDOW: Final = timedelta(hours=1)
#: The workflow run context key carrying why the run was started.
WAIT_MET_CONTEXT_KEY: Final = "wait_met"
