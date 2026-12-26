"""What Mailroom can do with a broadcast: write it, test it, start it, hold it, stop it."""

from collections.abc import Sequence
import re

from app.config.settings import settings
from app.constants.broadcasts import (
    PEOPLE_DRIFT,
    PEOPLE_DRIFT_FLOOR,
    BroadcastStatus,
)
from app.db.repositories.audiences import audience_repository
from app.db.repositories.broadcasts import broadcast_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.broadcast_models import (
    BroadcastCreate,
    BroadcastDetail,
    BroadcastDocument,
    BroadcastSend,
    BroadcastUpdate,
)
from app.services.broadcasts.sending import send_broadcast
from app.utils.errors import AppError
from shared.py.ids import new_object_id

_KEY_WORD = re.compile(r"[a-z0-9]+")


def _refuse(message: str) -> AppError:
    return AppError(message=message, status_code=409)


def _not_there() -> AppError:
    return AppError(message="No such broadcast.", status_code=404)


async def _get(broadcast_id: str) -> BroadcastDocument:
    broadcast = await broadcast_repository.get(broadcast_id)
    if broadcast is None:
        raise _not_there()
    return broadcast


async def _refuse_missing_audience(audience_id: str | None) -> None:
    if audience_id is not None and await audience_repository.get(audience_id) is None:
        raise _refuse("That audience is gone. Choose another.")


async def get_broadcast(broadcast_id: str) -> BroadcastDetail:
    """Return one broadcast with what it says."""
    detail = await broadcast_repository.detail(broadcast_id)
    if detail is None:
        raise _not_there()
    return detail


async def create_broadcast(draft: BroadcastCreate) -> BroadcastDetail:
    """Save a new draft under a key that names it in links and analytics."""
    await _refuse_missing_audience(draft.audience_id)
    broadcast_id = new_object_id()
    key = "_".join([*_KEY_WORD.findall(draft.name.lower()), broadcast_id[-6:]])
    await broadcast_repository.create(
        BroadcastDocument(id=broadcast_id, key=key, **draft.model_dump(exclude_none=True))
    )
    return await get_broadcast(broadcast_id)


async def change_broadcast(broadcast_id: str, update: BroadcastUpdate) -> BroadcastDetail:
    """Change a draft; anything already sending stays as its readers got it."""
    await _refuse_missing_audience(update.audience_id)
    if await broadcast_repository.change_draft(broadcast_id, update) is None:
        await _get(broadcast_id)
        raise _refuse("Only a draft can change.")
    return await get_broadcast(broadcast_id)


async def delete_broadcast(broadcast_id: str) -> None:
    """Delete a draft; a broadcast people got stays on record."""
    if not await broadcast_repository.delete_draft(broadcast_id):
        await _get(broadcast_id)
        raise _refuse("Only a draft can be deleted.")


async def test_broadcast(broadcast_id: str) -> list[str]:
    """Send the broadcast to the test accounts as they would get it; return who it went to."""
    broadcast = _ready(await _get(broadcast_id))
    sent = []
    for address in sorted(settings.BROADCAST_TEST_RECIPIENTS):
        user = await user_repository.get_by_email(address)
        if user is not None and await send_broadcast(broadcast, user, test=True):
            sent.append(address)
    if not sent:
        raise _refuse(
            "No test account can get it: set BROADCAST_TEST_RECIPIENTS to accounts with news on."
        )
    return sent


@unit_of_work
async def start_broadcast(broadcast_id: str, approved: BroadcastSend) -> BroadcastDetail:
    """Start sending the draft that was approved, to about as many people as were shown."""
    broadcast = await broadcast_repository.lock(broadcast_id)
    if broadcast is None:
        raise _not_there()
    _ready(broadcast)
    if broadcast.audience_id is None:
        raise _refuse("Choose who gets it first.")
    if broadcast.updated_at != approved.updated_at:
        raise _refuse("It changed after you approved it. Read it again first.")
    audience = await audience_repository.get(broadcast.audience_id)
    if audience is None:
        raise _refuse("Choose who gets it first.")
    people = await broadcast_repository.start(broadcast_id, audience.rule)
    # Raising undoes the start and everyone it wrote down.
    if abs(people - approved.people) > max(PEOPLE_DRIFT_FLOOR, approved.people * PEOPLE_DRIFT):
        raise _refuse(f"It would go to {people} people now, not {approved.people}.")
    return await get_broadcast(broadcast_id)


def _ready(broadcast: BroadcastDocument) -> BroadcastDocument:
    """Return a draft that says something; refuse one that is unwritten or already on its way."""
    if broadcast.status is not BroadcastStatus.DRAFT:
        raise _refuse("It was already sent.")
    if not broadcast.subject or not broadcast.html:
        raise _refuse("Write a subject and the email first.")
    return broadcast


_MOVES: dict[BroadcastStatus, Sequence[BroadcastStatus]] = {
    BroadcastStatus.PAUSED: [BroadcastStatus.SENDING],
    BroadcastStatus.SENDING: [BroadcastStatus.PAUSED],
    BroadcastStatus.CANCELLED: [BroadcastStatus.SENDING, BroadcastStatus.PAUSED],
}


@unit_of_work
async def move_broadcast(broadcast_id: str, to: BroadcastStatus) -> BroadcastDetail:
    """Hold, resume or stop a broadcast; email already owed still goes out."""
    if not await broadcast_repository.move(broadcast_id, to, from_=_MOVES[to]):
        broadcast = await _get(broadcast_id)
        raise _refuse(f"It is {broadcast.status.value}.")
    return await get_broadcast(broadcast_id)
