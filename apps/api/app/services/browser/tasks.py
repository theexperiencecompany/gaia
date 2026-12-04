"""Browser task-history service: record a released browser and list a user's history.

A row records the step screenshots the run actually uploaded, rather than deriving
them from the session id on read: services/browser/screenshots.py returns None
when an upload fails, so a derived URL is a guess that renders as a permanently
broken thumbnail. Store what happened; do not recompute what might not exist.
A row also keeps why the browser was released and the site of its last user-only
step, which an unattended run reads back (site_waiting_on_user).
"""

from app.constants.browser import BROWSER_ENDS_WAITING_ON_USER, BrowserEnd
from app.db.repositories.browser_tasks import browser_task_repository
from app.models.browser_task_models import BrowserTaskDocument
from app.schemas.browser import BrowserResultSnapshot, BrowserTaskFrame, BrowserTaskResponse
from app.services.browser.storage_persistence import last_login_saved_on
from app.services.browser.store import BrowserRecord, user_records
from app.utils.sites import host_of, registrable_domain


def _domain(url: str | None) -> str | None:
    host = host_of(url)
    return registrable_domain(host) if host else None


async def record_browser_task(
    conversation_id: str, record: BrowserRecord, result: BrowserResultSnapshot, end: BrowserEnd
) -> None:
    """Persist a released browser (any outcome) so it appears in the user's history."""
    step = record.user_step
    await browser_task_repository.create(
        BrowserTaskDocument(
            user_id=record.user_id,
            conversation_id=conversation_id,
            task=record.task,
            status=result.status,
            success=result.success,
            end=end,
            handoff_domain=_domain(step.url) if step else None,
            user_step_waiting=step is not None
            and step.waiting
            and end in BROWSER_ENDS_WAITING_ON_USER,
            session_id=record.host.session_id,
            steps=result.steps,
            actions=record.actions,
            step_goals=[frame.caption or "" for frame in record.frames],
            step_screenshots=[frame.url for frame in record.frames],
            source=record.source.value if record.source else "",
            replay_url=result.replay_url,
        )
    )


async def site_waiting_on_user(user_id: str, url: str | None, run: str | None) -> str | None:
    """Return url's domain when a step only the user can take there is still unresolved; None when a run may go.

    Unresolved: a live browser another run met it in still waits on the user for it, or
    the user's newest browser that met one there was paused with it waiting. A step the
    user took in a live browser there, or a login they saved there since, frees the site.
    Every unattended run (any todo, workflow or trigger) is held on it, so the user is asked once.
    """
    domain = _domain(url)
    if domain is None:
        return None
    for record in (await user_records(user_id)).values():
        step = record.user_step
        if step is None or _domain(step.url) != domain:
            continue
        if not step.waiting:
            return None
        if record.waiting_on_user() and step.met_by != run:
            return domain
    last = await browser_task_repository.latest_handoff_on(user_id, domain)
    if last is None or not last.user_step_waiting:
        return None
    saved_at = await last_login_saved_on(user_id, domain)
    if saved_at is None or (last.created_at is not None and saved_at <= last.created_at):
        return domain
    return None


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
