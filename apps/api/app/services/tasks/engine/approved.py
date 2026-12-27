"""Making the calls the user said yes to, before GAIA's agent goes on with what is left.

A yes is an order, so code carries it out: left to the model, eight approved emails went one by one
over five minutes, and once not at all because it remembered sending the like of them before.
"""

from collections.abc import Sequence
from typing import Final

from app.agents.tools.execute.dispatch import dispatch_config_for
from app.constants.general import EXECUTOR_THREAD_PREFIX
from app.constants.tasks import NO_SUCH_ADDRESS, MailTrouble
from app.models.task_models import TaskAnswer, TaskRunDocument
from app.services.hil.ledger_decide import RedeemResult, redeem_approved
from app.services.hil.prompts import (
    MAIL_UNDELIVERED_NOTE,
    TASK_APPROVED_DONE_NOTE,
    TASK_APPROVED_NOT_DONE_NOTE,
)
from app.utils.general_utils import clip_text
from shared.py.approvals import ActionResult

#: What a call sent back is for telling how it went, never for reading whole.
_RESULT_MAX_CHARS: Final = 1000


async def notes_of(run: TaskRunDocument, answers: Sequence[TaskAnswer]) -> list[str]:
    """Return what the run is told of each answer, once the calls among them have been made in order.

    A run that starts over after a crash is told of the calls it made: each is made once.
    """
    return [await _note_of(run, answer) for answer in answers]


async def make_calls(run: TaskRunDocument, answers: Sequence[TaskAnswer]) -> bool:
    """Make the calls the user said yes to and nothing else; whether there were any and each got done."""
    made = [each for answer in answers if (each := await _made(run, answer)) is not None]
    return bool(made) and all(each.action is ActionResult.EXECUTED for each in made)


async def _note_of(run: TaskRunDocument, answer: TaskAnswer) -> str:
    made = await _made(run, answer)
    if made is None:
        return answer.note
    if made.mail is not None and made.mail.why is MailTrouble.NO_SUCH_ADDRESS:
        return MAIL_UNDELIVERED_NOTE.format(action=answer.note, why=NO_SUCH_ADDRESS)
    is_done = made.action is ActionResult.EXECUTED
    template = TASK_APPROVED_DONE_NOTE if is_done else TASK_APPROVED_NOT_DONE_NOTE
    return template.format(action=answer.note, detail=clip_text(made.detail, _RESULT_MAX_CHARS))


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
