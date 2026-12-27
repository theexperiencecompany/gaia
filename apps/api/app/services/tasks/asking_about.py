"""What the user asks about what a task put in front of them: answered under it at once when the task has the answer.

Without it a result is looked into by going on with the task, and an ask waits with GAIA saying that it does not know.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Final

from app.agents.prompts.task_result_prompts import FIND_OUT_BRIEF
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_events import task_event_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_ask_models import AskStep, KeptAsk, KeptAskUpdate, LinkAnswer, StepBy
from app.models.task_models import TaskAnswer, TaskAsk, TaskDocument
from app.models.typed_answer import TypedAnswer
from app.schemas.tasks import TaskUpdateRequest
from app.services.tasks import writing
from app.services.tasks.answered import keep_last_answer
from app.services.tasks.ask_files import shown_made
from app.services.tasks.errors import nothing_asked
from app.services.tasks.keeping_up import count, state_changed
from app.services.tasks.knowing import from_what_it_has
from app.services.tasks.opening_files import files_on, words_of
from app.services.tasks.reading import require_task
from app.utils.general_utils import clip_text
from shared.py.analytics.catalog.tasks import TaskAskedAbout

#: A question's own line in the story, which opens to all of it.
_LINE_MAX_CHARS: Final = 110
_IN_THE_FILES: Final = "WHAT IS IN THE FILES WITH IT"
_NOT_KNOWN: Final = (
    "I don't have that here. Tell me to look it up and I'll check first, then ask you again."
)


async def ask_about_result(user_id: str, task_id: str, words: str, timezone: str) -> bool:
    """Answer what the user asks about a task's result; True when the answer stands under it now.

    False when what the task has does not hold it: then the task goes on to find out, and what it
    leaves takes the result's place. Raises when there is no result to ask about.
    """
    task = await require_task(user_id, task_id)
    kept = await task_ask_repository.get(task_id, user_id=user_id)
    if kept is None or kept.result is None:
        raise nothing_asked()
    shown = {
        "THE RESULT": kept.result,
        _IN_THE_FILES: await words_of(user_id, task_id, shown_made(kept.files)),
    }
    reply = await from_what_it_has(task, shown, kept.answered, words)
    if reply is None:
        await _find_out(task, kept, kept.result, words, timezone)
        return False
    await _keep_said(kept, words, reply, is_known=True)
    return True


async def answer_about(user_id: str, ask: TaskAsk, words: str) -> None:
    """Answer what the user asks about what GAIA has ready, which still waits for their yes.

    Also when it does not know: looking it up first drops what is ready, so that is theirs to say.
    """
    task = await require_task(user_id, ask.task_id)
    kept = await task_ask_repository.get(ask.task_id, user_id=user_id) or KeptAsk(
        user_id=user_id, task_id=ask.task_id, question=ask.prompt
    )
    in_files = await words_of(user_id, ask.task_id, files_on(ask))
    shown = {**_shown(ask), _IN_THE_FILES: in_files}
    reply = await from_what_it_has(task, shown, kept.answered, words)
    await _keep_said(kept, words, reply or _NOT_KNOWN, is_known=reply is not None)


def _shown(ask: TaskAsk) -> dict[str, str]:
    """Return what the user has in front of them, each part by what it is."""
    wants = [
        "\n".join(
            [
                action.headline,
                *(f"{each.label}: {each.written or each.value}" for each in action.details),
                *(f"File with it: {file.name}" for file in action.files),
            ]
        )
        for action in ask.actions
    ]
    if ask.draft is not None:
        to, copies = ", ".join(ask.draft.to), ", ".join(ask.draft.cc)
        wants.append(
            f"A mail to {ask.draft.to_name} ({to})"
            + (f", copy to {copies}" if copies else "")
            + f"\nSubject: {ask.draft.subject}\n{ask.draft.body}"
        )
    return {
        "WHAT GAIA ASKS": " ".join(
            part for part in (ask.happened, ask.because, ask.prompt) if part is not None
        ),
        "WHAT IT DOES ON A YES, NOT DONE YET": "\n\n".join(wants),
        "THE MESSAGE IT IS ABOUT": f"{ask.mail.from_name}\n{ask.mail.body}" if ask.mail else "",
        "WHAT GAIA FOUND": ask.found or "",
    }


@unit_of_work
async def _keep_said(kept: KeptAsk, words: str, reply: str, *, is_known: bool) -> None:
    """Keep the question and its answer under what they are about, for whoever opens it next."""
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
    await _add_steps(kept, said, is_known=is_known)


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
    await keep_last_answer(task.user_id, task.id, LinkAnswer.SAY, [task.id], words)


@unit_of_work
async def _add_steps(kept: KeptAsk, steps: Sequence[AskStep], *, is_known: bool) -> None:
    """Keep what was said, and show and count that it was."""
    answered = [*kept.answered, *steps]
    is_there = await task_ask_repository.update(
        kept.task_id, user_id=kept.user_id, update=KeptAskUpdate(answered=answered)
    )
    if is_there is None:
        await task_ask_repository.keep(kept.model_copy(update={"answered": answered}))
    count(kept.user_id, TaskAskedAbout(is_known=is_known))
    state_changed(kept.user_id)
