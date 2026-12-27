"""Answering what the user asks about a task from what the task already has: at once, or not at all."""

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from app.agents.prompts.task_result_prompts import (
    FROM_WHAT_IT_HAS_NOT_THERE,
    FROM_WHAT_IT_HAS_PROMPT,
    FROM_WHAT_IT_HAS_UNREADABLE,
)
from app.constants.tasks import FROM_WHAT_IT_HAS_LABEL
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.tasks import task_repository
from app.models.task_ask_models import AskStep, StepBy
from app.models.task_models import TaskDocument
from app.services.checked_call import CheckedCall, Rejected, checked_structured_call
from app.services.hil.utils import untrusted_fence
from app.utils.general_utils import clip_text
from app.utils.written_numbers import NUMBER, currency_of, is_same_number, numbers_in

_ATTEMPTS: Final = 2
#: The runs whose words and calls it may answer from, the newest ones.
_RUNS_READ: Final = 4
#: Of what it said, of the notes and of what the calls brought back, each.
_MATERIAL_MAX_CHARS: Final = 12_000
#: A bare count up to this may be the model's own: "all 3 are dearer".
_COUNTED_MAX: Final = 20
#: Who said what, as the model that answers for GAIA reads it.
_SPEAKERS: Final[Mapping[StepBy, str]] = MappingProxyType(
    {StepBy.YOU: "The user", StepBy.GAIA: "You", StepBy.THEM: "They"}
)


class _Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_known: bool = Field(description="False when what GAIA has does not hold the whole answer")
    reply: str = Field(description="The answer; empty when is_known is false")


async def from_what_it_has(
    task: TaskDocument, shown: Mapping[str, str], said: Sequence[AskStep], words: str
) -> str | None:
    """Return the answer when what the task has holds it; None when it does not.

    shown is what the user has in front of them, each part by its name; said is what was said about it so far.
    """
    fence = untrusted_fence()
    notes = "\n\n".join(note.body for note in await task_repository.notes(task.id))
    runs = await task_run_repository.recent_of(task.user_id, [task.id], each=_RUNS_READ)
    told = "\n\n".join(run.summary for run in runs if run.summary)
    calls = "\n".join(
        f"{call.tool_name}: {call.result_digest}"
        for run in runs
        for call in run.trace
        if call.result_digest and not call.failed
    )
    given = {
        "THE TASK": f"{task.title}\n{task.body or ''}",
        **shown,
        "WHAT IT SAID AS IT WORKED, NEWEST FIRST": clip_text(told, _MATERIAL_MAX_CHARS),
        "GAIA'S NOTES": clip_text(notes, _MATERIAL_MAX_CHARS),
        "WHAT ITS CALLS BROUGHT BACK": clip_text(calls, _MATERIAL_MAX_CHARS),
        "WHAT THE USER ASKED YOU HERE SO FAR, AND WHAT YOU SAID": "\n".join(
            f"{_SPEAKERS[step.by]}: {step.text or step.did}" for step in said
        ),
    }
    material = [f"{name}\n{fence}\n{text}\n{fence}" for name, text in given.items() if text.strip()]

    async def _stands_there(answer: _Answer) -> _Answer | Rejected[_Answer]:
        made_up = _made_up_figures(answer.reply, [*given.values(), words])
        if not answer.is_known or not made_up:
            return answer
        named = ", ".join(made_up)
        return Rejected([f"made up: {named}"], FROM_WHAT_IT_HAS_NOT_THERE.format(figures=named))

    answer = await checked_structured_call(
        task.user_id,
        FROM_WHAT_IT_HAS_PROMPT + "\n\n".join([*material, f"WHAT THEY ASK\n{words}"]),
        CheckedCall[_Answer, _Answer](
            area="task_knowing",
            name="answer",
            schema=_Answer,
            label=FROM_WHAT_IT_HAS_LABEL,
            attempts=_ATTEMPTS,
            check=_stands_there,
            unreadable=lambda problems, reply: FROM_WHAT_IT_HAS_UNREADABLE.format(
                problems="; ".join(problems), reply=reply
            ),
            # An answer that still holds a figure from nowhere is no answer: GAIA looks it up.
            salvage=lambda _: _Answer(is_known=False, reply=""),
        ),
    )
    return answer.reply.strip() or None if answer.is_known else None


def _made_up_figures(reply: str, given: Sequence[str]) -> list[str]:
    """Return the figures in reply that stand nowhere in what GAIA has, small counts apart."""
    known = [number for text in given for number in numbers_in(text)]
    made_up = [
        found.group()
        for at, (found, number) in enumerate(
            zip(NUMBER.finditer(reply), numbers_in(reply), strict=True)
        )
        if not any(is_same_number(number, there) for there in known)
        and not _is_count(reply, at, number, reply[found.end() : found.end() + 2])
    ]
    return list(dict.fromkeys(made_up))


def _is_count(reply: str, at: int, number: float, after: str) -> bool:
    """Whether a number only counts a few things: no price, no share, nothing after the point."""
    is_amount = currency_of(reply, at) is not None or after.lstrip().startswith("%")
    return not is_amount and number.is_integer() and number <= _COUNTED_MAX
