"""Audiences and broadcasts, for Mailroom only: no user session reaches these."""

from fastapi import APIRouter, Depends

from app.api.v1.dependencies.mailroom import require_mailroom
from app.constants.auth import AUDIT_ACTOR_MAILROOM
from app.constants.broadcasts import BroadcastStatus
from app.db.repositories.audiences import audience_repository
from app.db.repositories.broadcasts import broadcast_repository
from app.db.repositories.errors import AlreadyExistsError
from app.models.broadcast_models import (
    AudienceCount,
    AudienceDocument,
    AudienceRequest,
    AudienceRule,
    AudienceUpdate,
    BroadcastCreate,
    BroadcastDetail,
    BroadcastSend,
    BroadcastSummary,
    BroadcastUpdate,
)
from app.services.broadcasts import drafts
from app.utils.errors import AppError
from shared.py.wide_events import log

router = APIRouter(
    tags=["Broadcasts"], dependencies=[Depends(require_mailroom)], include_in_schema=False
)


def _name_taken(name: str) -> AppError:
    return AppError(
        message=f"Another audience is already called {name}.",
        status_code=409,
        code="audience_name_taken",
    )


def _no_audience() -> AppError:
    return AppError(message="No such audience.", status_code=404, code="audience_not_found")


@router.get("/audiences")
async def list_audiences() -> list[AudienceDocument]:
    """List the saved audiences by name."""
    log.set(operation="list_audiences")
    return await audience_repository.list_by_name()


@router.post("/audiences", status_code=201)
async def create_audience(body: AudienceRequest) -> AudienceDocument:
    """Save a rule under a name."""
    log.set(operation="create_audience")
    try:
        saved = await audience_repository.create(AudienceDocument(name=body.name, rule=body.rule))
    except AlreadyExistsError as taken:
        raise _name_taken(body.name) from taken
    log.set(audience={"id": saved.id})
    return saved


@router.post("/audiences/count")
async def count_audience(rule: AudienceRule) -> AudienceCount:
    """Count who a rule reaches now."""
    log.set(operation="count_audience")
    return await audience_repository.count_people(rule)


@router.put("/audiences/{audience_id}")
async def change_audience(audience_id: str, body: AudienceRequest) -> AudienceDocument:
    """Change an audience; a broadcast already started keeps the rule it started with."""
    log.set(operation="change_audience", audience={"id": audience_id})
    try:
        changed = await audience_repository.update(
            audience_id, AudienceUpdate(name=body.name, rule=body.rule)
        )
    except AlreadyExistsError as taken:
        raise _name_taken(body.name) from taken
    if changed is None:
        raise _no_audience()
    return changed


@router.delete("/audiences/{audience_id}", status_code=204)
async def delete_audience(audience_id: str) -> None:
    """Delete an audience; a draft that used it has to choose again."""
    log.set(operation="delete_audience", audience={"id": audience_id})
    if not await audience_repository.delete(audience_id):
        raise _no_audience()


@router.get("/broadcasts")
async def list_broadcasts() -> list[BroadcastSummary]:
    """List every broadcast, newest first."""
    log.set(operation="list_broadcasts")
    return await broadcast_repository.list_newest()


@router.post("/broadcasts", status_code=201)
async def create_broadcast(body: BroadcastCreate) -> BroadcastDetail:
    """Save a new draft."""
    log.set(operation="create_broadcast")
    draft = await drafts.create_broadcast(body)
    log.set(broadcast={"id": draft.id})
    return draft


@router.get("/broadcasts/{broadcast_id}")
async def get_broadcast(broadcast_id: str) -> BroadcastDetail:
    """Return one broadcast with what it says."""
    log.set(operation="get_broadcast", broadcast={"id": broadcast_id})
    return await drafts.get_broadcast(broadcast_id)


@router.put("/broadcasts/{broadcast_id}")
async def change_broadcast(broadcast_id: str, body: BroadcastUpdate) -> BroadcastDetail:
    """Change the parts of a draft that are named."""
    log.set(operation="change_broadcast", broadcast={"id": broadcast_id})
    return await drafts.change_broadcast(broadcast_id, body)


@router.delete("/broadcasts/{broadcast_id}", status_code=204)
async def delete_broadcast(broadcast_id: str) -> None:
    """Delete a draft."""
    log.set(operation="delete_broadcast", broadcast={"id": broadcast_id})
    await drafts.delete_broadcast(broadcast_id)


@router.post("/broadcasts/{broadcast_id}/test")
async def test_broadcast(broadcast_id: str) -> list[str]:
    """Send a draft to the test accounts only; return their addresses."""
    log.set(operation="test_broadcast", broadcast={"id": broadcast_id})
    return await drafts.test_broadcast(broadcast_id)


@router.post("/broadcasts/{broadcast_id}/send")
async def send_broadcast(broadcast_id: str, body: BroadcastSend) -> BroadcastDetail:
    """Start sending to everyone in the audience."""
    log.set(operation="send_broadcast", broadcast={"id": broadcast_id})
    started = await drafts.start_broadcast(broadcast_id, body)
    log.audit(
        "broadcast_started",
        actor=AUDIT_ACTOR_MAILROOM,
        broadcast=started.key,
        people=started.waiting,
    )
    return started


@router.post("/broadcasts/{broadcast_id}/pause")
async def pause_broadcast(broadcast_id: str) -> BroadcastDetail:
    """Stop owing more email until it is resumed."""
    log.set(operation="pause_broadcast", broadcast={"id": broadcast_id})
    return await drafts.move_broadcast(broadcast_id, BroadcastStatus.PAUSED)


@router.post("/broadcasts/{broadcast_id}/resume")
async def resume_broadcast(broadcast_id: str) -> BroadcastDetail:
    """Go on with whoever is still waiting."""
    log.set(operation="resume_broadcast", broadcast={"id": broadcast_id})
    return await drafts.move_broadcast(broadcast_id, BroadcastStatus.SENDING)


@router.post("/broadcasts/{broadcast_id}/cancel")
async def cancel_broadcast(broadcast_id: str) -> BroadcastDetail:
    """Stop for good; whoever is still waiting gets nothing."""
    log.set(operation="cancel_broadcast", broadcast={"id": broadcast_id})
    stopped = await drafts.move_broadcast(broadcast_id, BroadcastStatus.CANCELLED)
    log.audit(
        "broadcast_stopped",
        actor=AUDIT_ACTOR_MAILROOM,
        broadcast=stopped.key,
        people=stopped.waiting,
    )
    return stopped
