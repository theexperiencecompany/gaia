"""The answers under a message that asks one thing, as the buttons a chat app shows.

A press does what the same answer does on the phone page (app/services/bot/task_buttons.py). It only
holds for what the message showed: once the draft or the question changed, the button says so.
"""

from typing import Final

from app.constants.tasks import TaskNeed
from app.db.repositories.tasks import task_repository
from app.models.notice_models import NoticeAnswer
from app.models.task_ask_models import AskButton, ButtonNeeds, LinkAnswer
from app.schemas.tasks import LinkAnswerRequest, TaskAskResponse
from app.services.bot.card_action_store import (
    CardActionKind,
    TaskAnswerCardAction,
    mint_card_action,
)
from app.services.hil.fingerprint import canonical_digest
from app.services.tasks.reading import rows_of
from app.utils.message_breaks import split_message_bubbles

#: A row of buttons past this is a list to read, which the page a link opens shows better.
_CHOICES_MAX: Final = 4
_TOMORROW: Final = "Tomorrow"


async def answer_buttons(user_id: str, task_id: str, message: str) -> list[NoticeAnswer]:
    """Return the buttons for the one thing a task asks in message; none when it takes words or a look."""
    ask = await what_waits(user_id, task_id)
    if ask is None:
        return []
    shown, seen = split_message_bubbles(message)[-1], what_is_asked(ask)
    buttons: list[NoticeAnswer] = []
    for label, request in _answers(ask):
        action_id = await mint_card_action(
            TaskAnswerCardAction(
                kind=CardActionKind.ANSWER_TASK,
                user_id=user_id,
                task_id=task_id,
                label=label,
                request=request,
                seen=seen,
                shown=shown,
            )
        )
        if action_id is not None:
            buttons.append(NoticeAnswer(label=label, action_id=action_id))
    return buttons


async def what_waits(user_id: str, task_id: str) -> TaskAskResponse | None:
    """Return what a task asks now, as its page shows it; None when it asks nothing or is gone."""
    task = await task_repository.get(task_id, user_id=user_id)
    if task is None:
        return None
    [row] = await rows_of(user_id, [task])
    return row.ask


def what_is_asked(ask: TaskAskResponse) -> str:
    """Return a digest of everything an answer agrees to, which changes when any of it does."""
    return canonical_digest(
        {
            "kind": ask.kind.value,
            "id": ask.id,
            "prompt": ask.prompt,
            "choices": ask.choices,
            "actions": [action.model_dump(mode="json") for action in ask.actions],
            "draft": ask.draft.model_dump(mode="json") if ask.draft is not None else None,
            "mails": [mail.id for mail in ask.mails],
        }
    )


def _answers(ask: TaskAskResponse) -> list[tuple[str, LinkAnswerRequest]]:
    """Return what a press can say; nothing where the page a link opens shows it better."""
    if ask.kind is TaskNeed.READ:
        return []
    picks = any(button.needs is ButtonNeeds.PICK for button in ask.ways.buttons)
    ticks = any(button.needs is ButtonNeeds.TICKS for button in ask.ways.buttons)
    if ticks or (picks and len(ask.choices) > _CHOICES_MAX):
        return []
    said = [each for button in ask.ways.buttons for each in _presses(button, ask.choices)]
    if said and ask.ways.can_wait:
        said.append((_TOMORROW, LinkAnswerRequest(answer=LinkAnswer.LATER)))
    return said


def _presses(button: AskButton, choices: list[str]) -> list[tuple[str, LinkAnswerRequest]]:
    if button.answer is None:
        return []
    if button.needs is ButtonNeeds.PICK:
        return [
            (choice, LinkAnswerRequest(answer=button.answer, words=choice)) for choice in choices
        ]
    return [
        (button.short or button.label, LinkAnswerRequest(answer=button.answer, words=button.words))
    ]
