"""Making the calls the user said yes to, before GAIA's agent goes on with what is left.

A yes is an order, so code carries it out: left to the model, eight approved emails went one by one
over five minutes, and once not at all because it remembered sending the like of them before.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from app.agents.tools.execute.dispatch import dispatch_config_for
from app.constants.general import EXECUTOR_THREAD_PREFIX
from app.constants.tasks import NO_SUCH_ADDRESS, MailTrouble
from app.models.task_models import TaskAnswer, TaskRunDocument
from app.services.hil.ledger_decide import RedeemResult, redeem_approved
from app.services.hil.prompts import (
    MAIL_UNDELIVERED_NOTE,
    TASK_APPROVED_DONE_NOTE,
    TASK_APPROVED_MANY_DONE_NOTE,
    TASK_APPROVED_NOT_DONE_NOTE,
)
from app.utils.general_utils import clip_text
from shared.py.approvals import ActionResult

#: What a call sent back is for telling how it went, never for reading whole.
_RESULT_MAX_CHARS: Final = 1000
#: More than this many calls that worked are told in one sentence.
_TOLD_ONE_BY_ONE: Final = 10
#: How many of many are named.
_NAMED: Final = 3


@dataclass(frozen=True, slots=True)
class _Outcome:
    """What came of a call, as the run is told it; two that ended the same way are equal."""

    template: str
    detail: str

    def told_of(self, *actions: str) -> str:
        # Each mail with a wrong address is looked into by itself; of the rest a few names will do.
        is_each_needed = self.template is MAIL_UNDELIVERED_NOTE or len(actions) <= _TOLD_ONE_BY_ONE
        said = "; ".join(actions) if is_each_needed else in_short(actions)
        return self.template.format(action=said, detail=self.detail, why=NO_SUCH_ADDRESS)


class StoppedMidwayError(Exception):
    """The user stopped the work while the calls they had allowed were being made."""

    def __init__(self, done: int, of: int) -> None:
        super().__init__(f"{done} of {of} were done before you stopped it.")


async def notes_of(run: TaskRunDocument, answers: Sequence[TaskAnswer]) -> list[str]:
    """Return what the run is told of each answer, once the calls among them have been made in order.

    A run that starts over after a crash is told of the calls it made: each is made once. Past a
    handful, those that worked are told as one and those that failed over the same as one.
    Raises StoppedMidwayError once the user stops them: none of the rest is made.
    """
    calls: list[tuple[str, RedeemResult | None]] = []
    for answer in answers:
        made = await _made(run, answer)
        if made is not None and made.is_stopped:
            allowed = sum(each.approval_id is not None for each in answers)
            raise StoppedMidwayError(sum(_is_done(each) for _, each in calls), allowed)
        calls.append((answer.note, made))
    done = [note for note, made in calls if _is_done(made)]
    if len(done) <= _TOLD_ONE_BY_ONE:
        return [note if made is None else _outcome_of(made).told_of(note) for note, made in calls]
    failed: dict[_Outcome, list[str]] = {}
    for note, made in calls:
        if made is not None and not _is_done(made):
            failed.setdefault(_outcome_of(made), []).append(note)
    return [
        _in_all(done),
        *(note for note, made in calls if made is None),
        *(outcome.told_of(*same) for outcome, same in failed.items()),
    ]


def in_short(said: Sequence[str]) -> str:
    """Name a few of many things and count the rest: "Email Ana; Email Ben; Email Cy and 237 more"."""
    rest = len(said) - _NAMED
    return "; ".join(said) if rest <= 0 else f"{'; '.join(said[:_NAMED])} and {rest} more"


def _in_all(done: Sequence[str]) -> str:
    return TASK_APPROVED_MANY_DONE_NOTE.format(
        count=len(done), some="; ".join(done[:_NAMED]), others=len(done) - _NAMED
    )


def _is_done(made: RedeemResult | None) -> bool:
    return made is not None and made.action is ActionResult.EXECUTED


async def make_calls(run: TaskRunDocument, answers: Sequence[TaskAnswer]) -> bool:
    """Make the calls the user said yes to and nothing else; whether there were any and each got done."""
    made = [each for answer in answers if (each := await _made(run, answer)) is not None]
    return bool(made) and all(each.action is ActionResult.EXECUTED for each in made)


def _outcome_of(made: RedeemResult) -> _Outcome:
    detail = clip_text(made.detail, _RESULT_MAX_CHARS)
    if made.mail is not None and made.mail.why is MailTrouble.NO_SUCH_ADDRESS:
        # Each server words it its own way, and none says more than that.
        return _Outcome(MAIL_UNDELIVERED_NOTE, NO_SUCH_ADDRESS)
    template = TASK_APPROVED_DONE_NOTE if _is_done(made) else TASK_APPROVED_NOT_DONE_NOTE
    return _Outcome(template, detail)


async def _made(run: TaskRunDocument, answer: TaskAnswer) -> RedeemResult | None:
    """Make the call an answer allows, once however often it is asked for; None when it allows none."""
    if answer.approval_id is None or answer.conversation_id is None:
        return None
    chat_id = answer.conversation_id
    return await redeem_approved(
        answer.approval_id,
        user_id=run.user_id,
        conversation_id=chat_id,
        caller=f"{EXECUTOR_THREAD_PREFIX}{chat_id}",
        run_config=await dispatch_config_for(
            run.user_id,
            {"configurable": {"conversation_id": chat_id}},
            stream_id=run.id,
            task_run_id=run.id,
        ),
    )
