"""How one run of a task went."""

from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.tasks import task_repository
from app.models.short_link_models import (
    LinkSnapshot,
    LinkViewerKind,
    PublicWorkflowRun,
    RecordTarget,
    ShortLink,
    ShortLinkTargetType,
)
from app.services.links.spec import LinkTargetSpec, PreviewFacts


async def _run(owner_id: str, target: RecordTarget) -> PublicWorkflowRun | None:
    run = await task_run_repository.get(target.id, user_id=owner_id)
    if run is None:
        return None
    task = await task_repository.get(run.task_id, user_id=owner_id)
    if task is None:
        return None
    return PublicWorkflowRun(
        target_type=ShortLinkTargetType.WORKFLOW_RUN,
        workflow_title=task.title,
        status=run.status,
        started_at=run.started_at,
        completed_at=run.completed_at,
        summary=run.summary or "",
    )


async def _project(
    link: ShortLink, target: RecordTarget, _viewer: LinkViewerKind
) -> PublicWorkflowRun | None:
    return await _run(link.user_id, target)


async def _preview(
    owner_id: str, target: RecordTarget, _snapshot: LinkSnapshot | None
) -> PreviewFacts | None:
    run = await _run(owner_id, target)
    return PreviewFacts(title=run.workflow_title, image_url=None) if run else None


SPEC = LinkTargetSpec(
    type=ShortLinkTargetType.WORKFLOW_RUN,
    target=RecordTarget,
    kind_line="What GAIA did, shared with you.",
    project=_project,
    preview=_preview,
)
