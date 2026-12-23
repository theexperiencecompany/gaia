"""Explore: the public templates, copying one, and publishing a task of your own."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status

from app.api.v1.dependencies.oauth_dependencies import (
    get_user_id,
    get_user_timezone_from_preferences,
)
from app.api.v1.middleware.rate_limiter import limiter
from app.constants.public_pages import PublicPageDomain
from app.decorators import tiered_rate_limit
from app.schemas.task_templates import TaskTemplateListResponse, TaskTemplateResponse
from app.schemas.tasks import TaskDetailResponse
from app.services.analytics_service import capture
from app.services.public_pages import invalidate_public_pages
from app.services.tasks import reading, templates
from shared.py.analytics import UserId as AnalyticsUserId
from shared.py.analytics.catalog.tasks import TaskPublished, TaskUnpublished, TemplateCopied
from shared.py.wide_events import log

router = APIRouter()

UserId = Annotated[str, Depends(get_user_id)]
UserTimezone = Annotated[str, Depends(get_user_timezone_from_preferences)]


@router.get("/task-templates")
@limiter.limit("500/minute")
async def list_task_templates(
    request: Request,  # noqa: ARG001 -- the limiter reads it
    is_featured: bool | None = None,
    integration_id: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TaskTemplateListResponse:
    """List what people can copy, GAIA's own first; needs no sign-in."""
    log.set(task_template={"operation": "list", "integration_id": integration_id})
    return await templates.list_templates(
        is_featured=is_featured, integration_id=integration_id, limit=limit, offset=offset
    )


@router.get("/task-templates/{reference}")
@limiter.limit("500/minute")
async def get_task_template(
    request: Request,  # noqa: ARG001 -- the limiter reads it
    reference: str,
) -> TaskTemplateResponse:
    """Read one template by its slug or id; needs no sign-in."""
    log.set(task_template={"operation": "get", "reference": reference})
    return await templates.get_template(reference)


@router.post("/task-templates/{reference}/copy", status_code=status.HTTP_201_CREATED)
@tiered_rate_limit("task_operations")
async def copy_task_template(
    reference: str, user_id: UserId, timezone: UserTimezone
) -> TaskDetailResponse:
    """Make the user a task of their own from a template."""
    log.set(user={"id": user_id}, task_template={"operation": "copy", "reference": reference})
    task = await templates.copy_template(user_id, reference, timezone)
    capture(AnalyticsUserId(user_id), TemplateCopied())
    return await reading.get_task(user_id, task.id)


@router.put("/tasks/{task_id}/template")
async def publish_task(task_id: str, user_id: UserId) -> TaskTemplateResponse:
    """Put a copy of a task on Explore, or bring its copy there up to date."""
    log.set(user={"id": user_id}, user_task={"operation": "publish", "id": task_id})
    published = await templates.publish(user_id, task_id)
    await invalidate_public_pages(PublicPageDomain.WORKFLOWS)
    capture(AnalyticsUserId(user_id), TaskPublished())
    return published


@router.delete("/tasks/{task_id}/template", status_code=status.HTTP_204_NO_CONTENT)
async def unpublish_task(task_id: str, user_id: UserId) -> None:
    """Take a task's copy off Explore."""
    log.set(user={"id": user_id}, user_task={"operation": "unpublish", "id": task_id})
    await templates.unpublish(user_id, task_id)
    await invalidate_public_pages(PublicPageDomain.WORKFLOWS)
    capture(AnalyticsUserId(user_id), TaskUnpublished())
