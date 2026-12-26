"""Doing what an answer button under a task's message says."""

from datetime import UTC, datetime

from app.db.repositories.users import user_repository
from app.schemas.bot_cards import BotCardActionOutcome, BotCardActionResult
from app.services.bot.card_action_store import TaskAnswerCardAction, spend_card_action
from app.services.tasks.ask_buttons import what_is_asked
from app.services.tasks.ask_cards import answer_card
from app.services.tasks.asks import asks_of
from app.utils.errors import AppError
from app.utils.timezone import Timezone

_ANSWERED = "You answered: {label}"
_OVER = "This was already answered."
_CHANGED = "This changed since the message. Open it to see how it is now."


async def answer_from_button(action_id: str, action: TaskAnswerCardAction) -> BotCardActionResult:
    """Give the task the button's answer, and return the message without its buttons."""
    ask = (await asks_of(action.user_id, datetime.now(UTC))).get(action.task_id)
    if ask is None:
        return await _settled(action_id, action, BotCardActionOutcome.ALREADY_DONE, _OVER)
    if what_is_asked(ask) != action.seen:
        return await _settled(action_id, action, BotCardActionOutcome.EXPIRED, _CHANGED)
    user = await user_repository.get(action.user_id)
    zone = user.timezone if user is not None and user.timezone else Timezone.utc().value
    try:
        await answer_card(action.user_id, action.task_id, action.request, zone)
    except AppError as refused:
        return BotCardActionResult(outcome=BotCardActionOutcome.FAILED, message=refused.message)
    said = _ANSWERED.format(label=action.label)
    return await _settled(action_id, action, BotCardActionOutcome.DONE, said)


async def _settled(
    action_id: str, action: TaskAnswerCardAction, outcome: BotCardActionOutcome, said: str
) -> BotCardActionResult:
    await spend_card_action(action_id)
    return BotCardActionResult(outcome=outcome, message=said, text=f"{action.shown}\n\n{said}")
