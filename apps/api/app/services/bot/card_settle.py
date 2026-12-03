"""A card as it stands after one of its buttons was tapped.

The tapped object loses its buttons (so a redraw cannot offer the spent tap
again), keeps the tapped id under bot_tapped (so a bot whose entry renders as
several cards can tell which one was tapped), and shows the result: the
approval decided, the draft sent. Every other object on the card is untouched,
so its buttons stay live.
"""

from collections.abc import Mapping

from pydantic import JsonValue

from app.schemas.bot_cards import BotCardActionOutcome, BotCardEntry
from app.services.bot.card_action_store import CardActionKind
from app.services.bot.card_buttons import BOT_ACTIONS_KEY, BOT_TAPPED_KEY

#: What a landed tap changes on the object it was tapped on.
_DONE_STATE: Mapping[CardActionKind, Mapping[str, JsonValue]] = {
    CardActionKind.APPROVE: {"status": "approved", "outcome": "approved"},
    CardActionKind.DENY: {"status": "denied", "outcome": "denied"},
    CardActionKind.SEND_EMAIL: {"sent": True},
}


def settle_card(
    card: BotCardEntry,
    action_id: str,
    kind: CardActionKind,
    outcome: BotCardActionOutcome,
    *,
    state_override: Mapping[str, JsonValue] | None = None,
) -> BotCardEntry:
    """Return card with the object holding action_id settled for the tap's outcome."""
    if state_override is not None:
        state = state_override
    elif outcome is BotCardActionOutcome.DONE:
        state = _DONE_STATE[kind]
    else:
        state = {}
    return BotCardEntry(tool_name=card.tool_name, data=_settle(card.data, action_id, state))


def _settle(value: JsonValue, action_id: str, state: Mapping[str, JsonValue]) -> JsonValue:
    if isinstance(value, list):
        return [_settle(item, action_id, state) for item in value]
    if not isinstance(value, dict):
        return value
    actions = value.get(BOT_ACTIONS_KEY)
    if isinstance(actions, dict) and action_id in actions.values():
        settled = {key: item for key, item in value.items() if key != BOT_ACTIONS_KEY}
        return {**settled, **state, BOT_TAPPED_KEY: action_id}
    return {key: _settle(item, action_id, state) for key, item in value.items()}
