"""Browser task-history service: record a finished task and list a user's history.

A row records the step screenshots the run actually uploaded, rather than deriving
them from the session id on read. Deriving looks tidier, since the R2 key is
deterministic, but services/browser/screenshots.py is best-effort by design
and returns None when an upload fails, so a derived URL is a guess that
renders as a permanently broken thumbnail whenever that happens. Store what
happened; do not recompute what might not exist.
"""

from dataclasses import dataclass

from app.constants.browser import BROWSER_FAILURES_WAITING_ON_USER, BrowserRunFailure
from app.db.repositories.browser_tasks import browser_task_repository
from app.models.browser_task_models import BrowserTaskDocument
from app.schemas.browser import BrowserResultSnapshot, BrowserTaskFrame, BrowserTaskResponse
from app.services.browser.storage_persistence import last_login_saved_on
from app.utils.sites import host_of, registrable_domain, written_hosts


@dataclass(frozen=True)
class BrowserTaskRecord:
    """Identity and provenance of a finished browser run, and why it stopped: what a later run reads back.

    Not what it showed per step. Grouped into one object because these fields
    always travel together and the seam already sits at the argument ceiling.
    """

    user_id: str
    conversation_id: str
    task: str
    session_id: str
    source: str = ""
    failure: BrowserRunFailure | None = None
    #: The registrable domain of the page the run last handed to the user on.
    handoff_domain: str | None = None


async def record_browser_task(
    record: BrowserTaskRecord,
    result: BrowserResultSnapshot,
    *,
    actions: int,
    step_goals: list[str] | None = None,
    step_screenshots: list[str] | None = None,
) -> None:
    """Persist a finished browser task (any outcome) so it appears in the user's history."""
    await browser_task_repository.create(
        BrowserTaskDocument(
            user_id=record.user_id,
            conversation_id=record.conversation_id,
            task=record.task,
            status=result.status,
            success=result.success,
            failure=record.failure,
            handoff_domain=record.handoff_domain,
            session_id=record.session_id,
            steps=result.steps,
            actions=actions,
            step_goals=step_goals or [],
            step_screenshots=step_screenshots or [],
            source=record.source,
            replay_url=result.replay_url,
        )
    )


async def site_waiting_on_user(user_id: str, task: str, start_url: str | None) -> str | None:
    """Return a domain this run would open whose last handoff for the user went unanswered, with nothing changed since.

    The run opens its start page and every host its task names. Every unattended run
    there (any todo, any workflow) is held back on it, so the user is asked once per
    domain. A later handoff there that ended otherwise (the user answered), or a login
    the user saved on the domain after it, frees it.
    """
    hosts = (host for host in [host_of(start_url), *written_hosts(task)] if host)
    for domain in dict.fromkeys(d for d in map(registrable_domain, hosts) if d):
        last = await browser_task_repository.latest_handoff_on(user_id, domain)
        if last is None or last.failure not in BROWSER_FAILURES_WAITING_ON_USER:
            continue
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
    """Recap frames (screenshot URL + step caption), in step order.

    Uses the screenshots the run actually uploaded. A step whose upload failed
    has no frame rather than a URL that 404s.
    """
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
