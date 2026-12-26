"""What each bot card button does, stored under the opaque id the button carries.

Only the operations' shapes and their storage live here, with no service
imports: minting happens on card preparation, which the services a tap runs
(HIL, mail) themselves depend on. Performing a tap is card_actions.
"""

from enum import StrEnum
import secrets
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.constants.cache import BOT_CARD_ACTION_PREFIX, BOT_CARD_ACTION_TTL, BOT_CARD_PREFIX
from app.constants.log_tags import LogTag
from app.db.redis import redis_cache
from app.schemas.bot_cards import BotCardEntry
from app.schemas.tasks import LinkAnswerRequest
from shared.py.wide_events import log

#: 12 random bytes -> a 16-char URL-safe id: unguessable, and far inside
#: Telegram's 64-byte callback_data with its prefix.
_ACTION_ID_BYTES = 12


class CardActionKind(StrEnum):
    """What a bot card button does."""

    APPROVE = "approve"
    DENY = "deny"
    SEND_EMAIL = "send_email"
    ANSWER_TASK = "answer_task"


class _CardActionBase(BaseModel):
    user_id: str
    #: The conversation the card was shown in; recorded in telemetry.
    conversation_id: str | None
    #: The stored card the button sits on, settled after the tap (see store_card).
    card_id: str
    #: Human-readable target label, e.g. 'the approval "Send the deck to Vee"'.
    subject: str


class ApprovalCardAction(_CardActionBase):
    kind: Literal[CardActionKind.APPROVE, CardActionKind.DENY]
    approval_id: str


class SendEmailCardAction(_CardActionBase):
    kind: Literal[CardActionKind.SEND_EMAIL]
    to: list[str] = Field(min_length=1)
    subject_line: str
    body: str
    cc: list[str] | None = None
    bcc: list[str] | None = None
    thread_id: str | None = None
    #: Set only on a draft that must be sent as stored (one with attachments).
    draft_id: str | None = None


class TaskAnswerCardAction(BaseModel):
    """An answer to what a task asked in a message, which is a card only for its buttons."""

    kind: Literal[CardActionKind.ANSWER_TASK]
    user_id: str
    task_id: str
    label: str
    request: LinkAnswerRequest
    #: A digest of what the message asked: the answer holds for nothing else.
    seen: str
    #: The text the buttons sit under, sent again without them once it is answered.
    shown: str


CardAction = Annotated[
    ApprovalCardAction | SendEmailCardAction | TaskAnswerCardAction,
    Field(discriminator="kind"),
]


class _StoredCardAction(BaseModel):
    action: CardAction


def _key(action_id: str) -> str:
    return f"{BOT_CARD_ACTION_PREFIX}{action_id}"


async def mint_card_action(action: CardAction) -> str | None:
    """Store what a button does and return its id; None (no button) when Redis is down."""
    action_id = secrets.token_urlsafe(_ACTION_ID_BYTES)
    stored = await redis_cache.set(
        _key(action_id),
        _StoredCardAction(action=action),
        ttl=BOT_CARD_ACTION_TTL,
        model=_StoredCardAction,
    )
    if not stored:
        log.warning(f"{LogTag.API} Bot card action not stored; card sent without the button")
        return None
    return action_id


async def load_card_action(action_id: str) -> CardAction | None:
    """Return the stored operation for a button, or None when unknown, expired or unreadable."""
    stored = await redis_cache.get(_key(action_id), _StoredCardAction)
    return stored.action if stored is not None else None


async def spend_card_action(action_id: str) -> None:
    """Retire a button whose operation landed, so a second tap cannot repeat it."""
    await redis_cache.delete(_key(action_id))


async def claim_card_action(action_id: str) -> tuple[CardAction | None, int]:
    """Claim a single-use action atomically before running a non-idempotent send.

    Returns the action and its remaining TTL when this caller won, or
    (None, 0) if the action expired or another tap claimed it first.
    """
    key = _key(action_id)
    remaining = await redis_cache.ttl_seconds(key)
    stored = await redis_cache.get_and_delete(key, _StoredCardAction)
    if stored is None:
        return None, 0
    ttl = remaining if remaining is not None and remaining > 0 else BOT_CARD_ACTION_TTL
    return stored.action, ttl


async def restore_card_action(action_id: str, action: CardAction, ttl: int) -> bool:
    """Put a claimed action back after a failed send so the user can retry it."""
    restored = await redis_cache.set(
        _key(action_id),
        _StoredCardAction(action=action),
        ttl=ttl if ttl > 0 else BOT_CARD_ACTION_TTL,
        model=_StoredCardAction,
    )
    if not restored:
        log.warning(f"{LogTag.API} Could not restore failed bot card action; retry unavailable")
    return restored


class _StoredCard(BaseModel):
    entry: BotCardEntry


def new_card_id() -> str:
    """Return a fresh id for a card whose buttons are about to be minted."""
    return secrets.token_urlsafe(_ACTION_ID_BYTES)


def _card_key(card_id: str) -> str:
    return f"{BOT_CARD_PREFIX}{card_id}"


async def store_card(card_id: str, entry: BotCardEntry) -> None:
    """Keep the card as sent, so a tap can return it settled for the bot to redraw."""
    stored = await redis_cache.set(
        _card_key(card_id),
        _StoredCard(entry=entry),
        ttl=BOT_CARD_ACTION_TTL,
        model=_StoredCard,
    )
    if not stored:
        log.warning(f"{LogTag.API} Bot card not stored; a tap will not redraw it")


async def load_card(card_id: str) -> BotCardEntry | None:
    """Return the card's current state, or None when it expired or was never stored."""
    stored = await redis_cache.get(_card_key(card_id), _StoredCard)
    return stored.entry if stored is not None else None
