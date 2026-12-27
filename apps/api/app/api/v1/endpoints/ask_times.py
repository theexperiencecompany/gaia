"""When the user is free for what a task asks a time for, on the signed-in page and on a card opened from a message."""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.v1.dependencies.oauth_dependencies import get_user_id
from app.api.v1.endpoints.ask_link import LinkOwner
from app.models.task_ask_models import AskFreeTimes
from app.schemas.errors import error_responses
from app.services.tasks.ask_times import times_for
from shared.py.wide_events import log

router = APIRouter()

_NOT_ASKED = error_responses({409: "The task asks for no time right now"})


@router.get("/tasks/{task_id}/ask/times", responses=_NOT_ASKED)
async def get_ask_times(
    task_id: str, user_id: Annotated[str, Depends(get_user_id)]
) -> AskFreeTimes:
    """List the times the user is free at that would answer what a task asks."""
    log.set(user={"id": user_id}, user_task={"operation": "read_times", "id": task_id})
    return await times_for(user_id, task_id)


@router.get("/asks/link/{task_id}/times", responses=_NOT_ASKED)
async def get_link_times(task_id: str, user_id: LinkOwner) -> AskFreeTimes:
    """List those times on a card opened from a message."""
    log.set(user={"id": user_id}, user_task={"operation": "read_times_by_link", "id": task_id})
    return await times_for(user_id, task_id)
