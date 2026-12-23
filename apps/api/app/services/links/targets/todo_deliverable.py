"""What GAIA made doing a task: its title and the part of its canvas meant for others."""

from app.constants.tasks import TaskDocumentKind
from app.db.repositories.tasks import task_repository
from app.models.short_link_models import (
    LinkSnapshot,
    LinkViewerKind,
    PublicTodoDeliverable,
    RecordTarget,
    ShortLink,
    ShortLinkTargetType,
)
from app.services.canvas_markdown import deliverable_markdown
from app.services.links.spec import LinkTargetSpec, PreviewFacts


async def _project(
    link: ShortLink, target: RecordTarget, _viewer: LinkViewerKind
) -> PublicTodoDeliverable | None:
    task = await task_repository.get(target.id, user_id=link.user_id)
    if task is None:
        return None
    canvas = await task_repository.notes_of([task.id], TaskDocumentKind.CANVAS)
    return PublicTodoDeliverable(
        target_type=ShortLinkTargetType.TODO_DELIVERABLE,
        title=task.title,
        completed=task.completed_at is not None,
        content=deliverable_markdown(canvas.get(task.id, "")),
    )


async def _preview(
    owner_id: str, target: RecordTarget, _snapshot: LinkSnapshot | None
) -> PreviewFacts | None:
    task = await task_repository.get(target.id, user_id=owner_id)
    return PreviewFacts(title=task.title, image_url=None) if task else None


SPEC = LinkTargetSpec(
    type=ShortLinkTargetType.TODO_DELIVERABLE,
    target=RecordTarget,
    kind_line="Something GAIA worked on, shared with you.",
    project=_project,
    preview=_preview,
)
