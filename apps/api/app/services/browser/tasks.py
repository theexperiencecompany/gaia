"""Browser task-history service: record a released browser and list a user's history.

A row records the step screenshots the run actually uploaded, rather than deriving
them from the session id on read: services/browser/screenshots.py returns None
when an upload fails, so a derived URL is a guess that renders as a permanently
broken thumbnail. Store what happened; do not recompute what might not exist.
"""

from app.db.repositories.browser_tasks import browser_task_repository
from app.models.browser_task_models import BrowserTaskDocument
from app.schemas.browser import BrowserResultSnapshot, BrowserTaskFrame, BrowserTaskResponse
from app.services.browser.native.store import NativeBrowserRecord


async def record_browser_task(
    conversation_id: str, record: NativeBrowserRecord, result: BrowserResultSnapshot
) -> None:
    """Persist a released browser (any outcome) so it appears in the user's history."""
    await browser_task_repository.create(
        BrowserTaskDocument(
            user_id=record.user_id,
            conversation_id=conversation_id,
            task=record.task,
            status=result.status,
            success=result.success,
            session_id=record.host.session_id,
            steps=result.steps,
            actions=record.actions,
            step_goals=[frame.caption or "" for frame in record.frames],
            step_screenshots=[frame.url for frame in record.frames],
            source=record.source.value if record.source else "",
            replay_url=result.replay_url,
        )
    )


async def delete_browser_task(user_id: str, task_id: str) -> bool:
    """Delete one of the user's browser-task history records."""
    return await browser_task_repository.delete(task_id, user_id=user_id)


def _caption(step_goals: list[str], index: int) -> str | None:
    return (step_goals[index].strip() or None) if index < len(step_goals) else None


def _frames(doc: BrowserTaskDocument) -> list[BrowserTaskFrame]:
    """Recap frames (screenshot URL + step caption), in step order; a step whose upload failed has none."""
    return [
        BrowserTaskFrame(url=url, caption=_caption(doc.step_goals, i))
        for i, url in enumerate(doc.step_screenshots)
        if url
    ]


async def list_browser_tasks(user_id: str, *, limit: int = 20) -> list[BrowserTaskResponse]:
    """Return a user's browser-task history, newest first, each with its recap frames."""
    docs = await browser_task_repository.list_recent_for_user(user_id, limit=limit)
    return [
        BrowserTaskResponse(
            id=doc.id,
            task=doc.task,
            status=doc.status,
            success=doc.success,
            steps=doc.steps,
            created_at=doc.created_at,
            conversation_id=doc.conversation_id,
            source=doc.source,
            frames=_frames(doc),
        )
        for doc in docs
    ]
