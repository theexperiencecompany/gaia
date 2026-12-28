"""The public workflows an app's marketplace page links."""

from app.constants.public_pages import (
    PUBLIC_PAGE_CACHE_TTL,
    PUBLIC_STEP_CATEGORIES_CACHE_KEY,
    RELATED_WORKFLOWS_CACHE_PREFIX,
)
from app.db.repositories.workflows import workflow_repository
from app.decorators.caching import Cacheable
from app.models.workflow_models import (
    PublicWorkflowCard,
    PublicWorkflowsResponse,
    public_workflow_steps,
)
from app.services.workflow.service import ensure_public_workflow_slug
from app.utils.creator import format_creator


@Cacheable(key_pattern=PUBLIC_STEP_CATEGORIES_CACHE_KEY, ttl=PUBLIC_PAGE_CACHE_TTL)
async def _step_categories() -> list[str]:
    return await workflow_repository.public_step_categories()


async def related_workflows(identifier: str, *, limit: int, offset: int) -> PublicWorkflowsResponse:
    """Return public workflows with a step in an app's category, most-run first.

    Matching reads every public workflow, and almost no app of the marketplace has one, so an
    app no step category names is answered without the search.
    """
    wanted = identifier.lower()
    if not any(wanted in category.lower() for category in await _step_categories()):
        return PublicWorkflowsResponse(workflows=[], total=0)
    return await _search(identifier, limit, offset)


@Cacheable(
    key_pattern=RELATED_WORKFLOWS_CACHE_PREFIX + ":{identifier}:{limit}:{offset}",
    ttl=PUBLIC_PAGE_CACHE_TTL,
)
async def _search(identifier: str, limit: int, offset: int) -> PublicWorkflowsResponse:
    rows = await workflow_repository.find_public_by_step_category(
        identifier, limit=limit, offset=offset
    )
    total = await workflow_repository.count_public_by_step_category(identifier)
    for row in rows:
        await ensure_public_workflow_slug(row)
    return PublicWorkflowsResponse(
        workflows=[
            PublicWorkflowCard(
                id=row.id,
                title=row.title,
                description=row.description,
                slug=row.public_slug,
                prompt=row.prompt,
                steps=public_workflow_steps(row),
                total_executions=row.total_executions,
                created_at=row.created_at,
                creator=format_creator(row),
            )
            for row in rows
        ],
        total=total,
    )
