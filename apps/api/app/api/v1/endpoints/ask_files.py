"""The files on what a task asks, for the signed-in page and for a card opened from a message."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from app.api.v1.dependencies.oauth_dependencies import get_user_id
from app.api.v1.endpoints.ask_link import LinkOwner
from app.constants.ask_files import PAGES_AT_ONCE
from app.models.ask_file_models import AskFilePages
from app.schemas.errors import error_responses
from app.services.tasks.opening_files import open_file, pages_of
from app.utils.sandboxed_file_response import private_file_response
from shared.py.wide_events import log

router = APIRouter()

UserId = Annotated[str, Depends(get_user_id)]
_Most = Annotated[int, Query(ge=1, le=PAGES_AT_ONCE, description="The pages to draw at most")]
_NOT_THERE = error_responses({404: "Nothing that waits for an answer has that file on it"})


async def _whole(user_id: str, task_id: str, file_id: str) -> Response:
    opened = await open_file(user_id, task_id, file_id)
    return private_file_response(opened.data, opened.file.type)


async def _pages(user_id: str, task_id: str, file_id: str, most: int) -> AskFilePages:
    return AskFilePages(pictures=await pages_of(user_id, task_id, file_id, most))


@router.get("/tasks/{task_id}/ask/files/{file_id}", response_class=Response, responses=_NOT_THERE)
async def get_ask_file(task_id: str, file_id: str, user_id: UserId) -> Response:
    """Return one of the files on what a task asks, whole, while it waits for an answer."""
    log.set(user={"id": user_id}, user_task={"operation": "open_file", "id": task_id})
    return await _whole(user_id, task_id, file_id)


@router.get("/tasks/{task_id}/ask/files/{file_id}/pages", responses=_NOT_THERE)
async def get_ask_file_pages(
    task_id: str, file_id: str, user_id: UserId, most: _Most = PAGES_AT_ONCE
) -> AskFilePages:
    """Return one of those files as pictures of its first pages; none for a type nobody draws."""
    log.set(user={"id": user_id}, user_task={"operation": "look_at_file", "id": task_id})
    return await _pages(user_id, task_id, file_id, most)


@router.get("/asks/link/{task_id}/files/{file_id}", response_class=Response, responses=_NOT_THERE)
async def get_link_file(task_id: str, file_id: str, user_id: LinkOwner) -> Response:
    """Return one of the files on a card opened from a message, whole, while it waits for an answer."""
    log.set(user={"id": user_id}, user_task={"operation": "open_file_by_link", "id": task_id})
    return await _whole(user_id, task_id, file_id)


@router.get("/asks/link/{task_id}/files/{file_id}/pages", responses=_NOT_THERE)
async def get_link_file_pages(
    task_id: str, file_id: str, user_id: LinkOwner, most: _Most = PAGES_AT_ONCE
) -> AskFilePages:
    """Return one of those files as pictures of its first pages; none for a type nobody draws."""
    log.set(user={"id": user_id}, user_task={"operation": "look_at_file_by_link", "id": task_id})
    return await _pages(user_id, task_id, file_id, most)
