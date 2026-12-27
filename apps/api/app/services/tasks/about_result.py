"""What the user asks about a result GAIA left them: answered at once from what the task has, else by going on with the task."""

from collections.abc import Sequence
from datetime import UTC, datetime
import re
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from app.agents.prompts.task_result_prompts import (
    ABOUT_RESULT_NOT_THERE,
    ABOUT_RESULT_PROMPT,
    ABOUT_RESULT_UNREADABLE,
    FIND_OUT_BRIEF,
)
from app.constants.tasks import ABOUT_RESULT_LABEL
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_ask_models import AskStep, KeptAsk, KeptAskUpdate, StepBy
from app.models.task_models import TaskAnswer, TaskDocument
from app.models.typed_answer import TypedAnswer
from app.schemas.tasks import TaskUpdateRequest
from app.services.checked_call import CheckedCall, Rejected, checked_structured_call
from app.services.hil.utils import untrusted_fence
from app.services.tasks import writing
from app.services.tasks.errors import nothing_asked
from app.services.tasks.keeping_up import count, state_changed
from app.services.tasks.reading import require_task
from app.utils.general_utils import clip_text
from shared.py.analytics.catalog.tasks import TaskResultAskedAbout

_ATTEMPTS: Final = 2
#: The runs whose words and calls it may answer from, the newest ones.
_RUNS_READ: Final = 4
#: A question's own line in the story, which opens to all of it.
_LINE_MAX_CHARS: Final = 110
#: Of what it said, of the notes and of what the calls brought back, each.
_MATERIAL_MAX_CHARS: Final = 12_000
#: A figure with the sign that makes it an amount or a share, when it has one.
_FIGURE: Final = re.compile(r"([$€£¥₹]?)\s?(\d+(?:[.,]\d+)*)\s?(%?)")
#: A bare count up to this may be the model's own: "all 3 are dearer".
_COUNTED_MAX: Final = 20


class _AboutResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_known: bool = Field(description="False when what GAIA has does not hold the whole answer")
    reply: str = Field(description="The answer; empty when is_known is false")


async def ask_about(user_id: str, task_id: str, words: str, timezone: str) -> bool:
    """Answer what the user asks about a task's result; True when the answer stands under it now.

    False when what the task has does not hold it: then the task goes on to find out, and what it
    leaves takes the result's place. Raises when there is no result to ask about.
    """
    task = await require_task(user_id, task_id)
    kept = await task_ask_repository.get(task_id, user_id=user_id)
    if kept is None or kept.result is None:
        raise nothing_asked()
    reply = await _from_what_it_has(task, kept, kept.result, words)
    if reply is None:
        await _find_out(task, kept, kept.result, words, timezone)
        return False
    await _keep_said(kept, words, reply)
    return True


async def _from_what_it_has(
    task: TaskDocument, kept: KeptAsk, result: str, words: str
) -> str | None:
    """Return the answer when the task's own material holds it; None when it does not."""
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
    said = "\n".join(f"{step.by.value}: {step.text or step.did}" for step in kept.answered)
    given = {
        "THE TASK": f"{task.title}\n{task.body or ''}",
        "THE RESULT": result,
        "WHAT IT SAID AS IT WORKED, NEWEST FIRST": clip_text(told, _MATERIAL_MAX_CHARS),
        "GAIA'S NOTES": clip_text(notes, _MATERIAL_MAX_CHARS),
        "WHAT ITS CALLS BROUGHT BACK": clip_text(calls, _MATERIAL_MAX_CHARS),
        "WHAT WAS SAID ABOUT IT SO FAR": said,
    }
    material = [f"{name}\n{fence}\n{text}\n{fence}" for name, text in given.items() if text.strip()]

    async def _stands_there(answer: _AboutResult) -> _AboutResult | Rejected[_AboutResult]:
        made_up = _made_up_figures(answer.reply, [*given.values(), words])
        if not answer.is_known or not made_up:
            return answer
        named = ", ".join(made_up)
        return Rejected([f"made up: {named}"], ABOUT_RESULT_NOT_THERE.format(figures=named))

    answer = await checked_structured_call(
        task.user_id,
        ABOUT_RESULT_PROMPT + "\n\n".join([*material, f"WHAT THEY ASK\n{words}"]),
        CheckedCall[_AboutResult, _AboutResult](
            area="task_result",
            name="ask_about",
            schema=_AboutResult,
            label=ABOUT_RESULT_LABEL,
            attempts=_ATTEMPTS,
            check=_stands_there,
            unreadable=lambda problems, reply: ABOUT_RESULT_UNREADABLE.format(
                problems="; ".join(problems), reply=reply
            ),
            # An answer that still holds a figure from nowhere is no answer: GAIA looks it up.
            salvage=lambda _: _AboutResult(is_known=False, reply=""),
        ),
    )
    return answer.reply.strip() or None if answer.is_known else None


def _made_up_figures(reply: str, given: Sequence[str]) -> list[str]:
    """Return the figures in reply that stand nowhere in what GAIA has, small counts apart."""
    known = {_plain(figure) for text in given for _, figure, _ in _FIGURE.findall(text)}
    made_up = [
        f"{currency}{figure}{share}"
        for currency, figure, share in _FIGURE.findall(reply)
        if _plain(figure) not in known
        and (currency or share or not figure.isdigit() or int(figure) > _COUNTED_MAX)
    ]
    return list(dict.fromkeys(made_up))


def _plain(figure: str) -> str:
    """Return a figure without what only sets its digits apart: "1,200.00" is "1200"."""
    whole = figure.replace(",", "")
    return whole.rstrip("0").rstrip(".") if "." in whole else whole


@unit_of_work
async def _keep_said(kept: KeptAsk, words: str, reply: str) -> None:
    """Keep the question and its answer under the result, for whoever opens it next."""
    now = datetime.now(UTC)
    said = [
        AskStep(by=StepBy.YOU, did=words, text=words, at=now, is_talk=True),
        AskStep(
            by=StepBy.GAIA,
            did=clip_text(reply.split("\n", 1)[0], _LINE_MAX_CHARS),
            text=reply,
            at=now,
            is_talk=True,
        ),
    ]
    await _add_steps(kept, said, is_known=True)


@unit_of_work
async def _find_out(
    task: TaskDocument, kept: KeptAsk, result: str, words: str, timezone: str
) -> None:
    """Open the task again and hand it what they ask."""
    now = datetime.now(UTC)
    asked = AskStep(
        by=StepBy.YOU, did=f"asked “{clip_text(words, _LINE_MAX_CHARS)}”", text=words, at=now
    )
    await _add_steps(kept, [asked], is_known=False)
    await writing.update_task(task.user_id, task.id, TaskUpdateRequest(is_done=False), timezone)
    await task_event_repository.answer(
        task.user_id,
        task.id,
        f"about_result:{now.isoformat()}",
        TaskAnswer(
            note=FIND_OUT_BRIEF.format(words=words, result=result),
            answered=TypedAnswer(question=kept.question, words=words),
        ),
        now,
    )


async def _add_steps(kept: KeptAsk, steps: Sequence[AskStep], *, is_known: bool) -> None:
    """Keep what was said about a result with it, and show and count that it was."""
    await task_ask_repository.update(
        kept.task_id,
        user_id=kept.user_id,
        update=KeptAskUpdate(answered=[*kept.answered, *steps]),
    )
    count(kept.user_id, TaskResultAskedAbout(is_known=is_known))
    state_changed(kept.user_id)
