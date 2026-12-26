"""The answers under a message that asks one thing, as the buttons a chat app shows.

A press does what the same answer does on the phone page (app/services/bot/task_buttons.py). It only
holds for what the message showed: once the draft or the question changed, the button says so.
"""

from datetime import UTC, datetime
from typing import Final

from app.constants.tasks import TaskNeed
from app.models.notice_models import NoticeAnswer
from app.models.task_models import TaskAsk
from app.schemas.tasks import LinkAnswer, LinkAnswerRequest
from app.services.bot.card_action_store import (
    CardActionKind,
    TaskAnswerCardAction,
    mint_card_action,
)
from app.services.hil.fingerprint import canonical_digest
from app.services.tasks.asks import asks_of
from app.utils.message_breaks import split_message_bubbles

#: A row of buttons past this is a list to read, which the page a link opens shows better.
_CHOICES_MAX: Final = 4
_LABELS: Final[dict[TaskNeed, dict[LinkAnswer, str]]] = {
    TaskNeed.DRAFT: {LinkAnswer.YES: "Send", LinkAnswer.LATER: "Tomorrow"},
    TaskNeed.APPROVAL: {LinkAnswer.YES: "Yes", LinkAnswer.NO: "No"},
}


async def answer_buttons(user_id: str, task_id: str, message: str) -> list[NoticeAnswer]:
    """Return the buttons for the one thing a task asks in message; none when it takes words or a look."""
    ask = (await asks_of(user_id, datetime.now(UTC))).get(task_id)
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


def what_is_asked(ask: TaskAsk) -> str:
    """Return a digest of everything an answer agrees to, which changes when any of it does."""
    return canonical_digest(
        {
            "kind": ask.kind.value,
            "id": ask.id,
            "prompt": ask.prompt,
            "choices": ask.choices,
            "actions": [action.model_dump(mode="json") for action in ask.actions],
            "draft": ask.draft.model_dump(mode="json") if ask.draft is not None else None,
        }
    )


def _answers(ask: TaskAsk) -> list[tuple[str, LinkAnswerRequest]]:
    if ask.kind is TaskNeed.QUESTION and len(ask.choices) <= _CHOICES_MAX:
        return [
            (choice, LinkAnswerRequest(answer=LinkAnswer.SAY, words=choice))
            for choice in ask.choices
        ]
    if ask.kind is TaskNeed.APPROVAL and len(ask.actions) > 1:
        # Several calls are gone through one by one, where each can be read.
        return []
    return [
        (label, LinkAnswerRequest(answer=answer))
        for answer, label in _LABELS.get(ask.kind, {}).items()
    ]
