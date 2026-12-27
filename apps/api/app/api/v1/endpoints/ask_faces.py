"""What the people of an ask look like, on the signed-in page and on a card opened from a message."""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.v1.dependencies.oauth_dependencies import get_user_id
from app.api.v1.endpoints.ask_link import LinkOwner
from app.models.task_ask_models import AskFaces
from app.schemas.errors import error_responses
from app.services.tasks.ask_faces import faces_for
from shared.py.wide_events import log

router = APIRouter()

_NOT_ASKED = error_responses({409: "The task asks for nothing right now"})


@router.get("/tasks/{task_id}/ask/faces", responses=_NOT_ASKED)
async def get_ask_faces(task_id: str, user_id: Annotated[str, Depends(get_user_id)]) -> AskFaces:
    """Return a picture of each person a task's ask names."""
    log.set(user={"id": user_id}, user_task={"operation": "read_faces", "id": task_id})
    return await faces_for(user_id, task_id)


@router.get("/asks/link/{task_id}/faces", responses=_NOT_ASKED)
async def get_link_faces(task_id: str, user_id: LinkOwner) -> AskFaces:
    """Return those pictures on a card opened from a message."""
    log.set(user={"id": user_id}, user_task={"operation": "read_faces_by_link", "id": task_id})
    return await faces_for(user_id, task_id)
