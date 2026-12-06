"""Drain the state the deleted browser job path left behind, so nothing waits on it.

The release that removed background browser jobs and the handoff flow can deploy while
production still holds their state, which the new code never reads or cleans:

- the job keys under browser:job: and browser:jobs: (state, events, latest, ending, alive,
  wait, inbox, lock, and the live / suspect / to_wake sets);
- the ARQ jobs queued on arq:queue:browser (run_browser_job, reap_browser_jobs) and their payloads;
- the handoff keys under browser:handoff: (records, settled, wake, reply);
- the browser-host session each live job still holds, found on its card feed and released
  so the host context does not wait out its lease;
- the pending approvals of the deleted browser_task tool, closed on the ledger as withdrawn;
  a row from before the conversation log asked approvals has no card, so only its row closes.

The browser_tasks collection is untouched: the new code keeps writing it.

The new code writes its own live-view handoff keys under the same browser:handoff:
prefix (app/services/browser/registry.py), and this drain deletes every key there. So it
must only ever run before the new image serves, as post_deploy runs it; run once the new
image serves, it deletes live handoffs and strands their users.

    cd apps/api && uv run python -m scripts.drain_browser_jobs [--apply]
"""

import asyncio
from collections import defaultdict
from dataclasses import dataclass, field

from pydantic import BaseModel

from app.config.settings import settings
from app.db.mongodb.collections import get_async_collection
from app.db.redis import redis_cache
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.services.browser import host_client
from app.services.browser.exceptions import BrowserSessionGone
from app.services.browser.session import chrome_host_url
from app.services.conversation.work_log import logged_request
from app.services.hil.ledger_decide import cancel_ledger_approvals
from app.utils.redis_utils import RedisPoolManager
from scripts._cli import apply_requested
from shared.py.approvals import ApprovalOutcome

#: The old job path's keys, which the app no longer defines. A job id has no colon, so the
#: browser:jobs: pattern is separate from browser:job: and neither reaches browser:live: or browser:sess:.
JOB_KEY_PATTERN = "browser:job:*"
JOB_SET_PATTERN = "browser:jobs:*"
HANDOFF_KEY_PATTERN = "browser:handoff:*"
JOB_EVENTS_PREFIX = "browser:job:events:"
JOB_LIVE_SET = "browser:jobs:live"
JOB_SUSPECT_SET = "browser:jobs:suspect"
BROWSER_QUEUE = "arq:queue:browser"
ARQ_JOB_PREFIX = "arq:job:"
BROWSER_TASK_TOOL = "browser_task"

_SCAN_COUNT = 500
_FEED_START = "-"
_FEED_END = "+"

approval_ledger = get_async_collection("approval_ledger")


class _CardData(BaseModel):
    session_id: str | None = None


class _CardEntry(BaseModel):
    data: _CardData


class _FeedFrame(BaseModel):
    """A card-feed frame: tool_data is one entry, or a list when several cards rode together."""

    tool_data: list[_CardEntry] | _CardEntry | None = None


@dataclass
class DrainReport:
    """What one run found and, when applied, removed."""

    apply: bool
    keys: set[str] = field(default_factory=set)
    queued_jobs: list[str] = field(default_factory=list)
    sessions: set[str] = field(default_factory=set)
    released_sessions: int = 0
    gone_sessions: int = 0
    approvals: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    withdrawn_approvals: int = 0

    @property
    def approval_count(self) -> int:
        return sum(len(ids) for ids in self.approvals.values())


async def _scan(pattern: str) -> set[str]:
    return {key async for key in redis_cache.client.scan_iter(match=pattern, count=_SCAN_COUNT)}


def _frame_session_ids(fields: dict[str, str]) -> set[str]:
    """Return the session ids one card-feed entry names; empty for the closing frame."""
    frame = _FeedFrame.model_validate_json(fields["payload"])
    entries = frame.tool_data if isinstance(frame.tool_data, list) else [frame.tool_data]
    return {entry.data.session_id for entry in entries if entry and entry.data.session_id}


async def _held_sessions() -> set[str]:
    """Return every session id the live and suspect jobs' card feeds name."""
    job_ids = set(await redis_cache.client.smembers(JOB_LIVE_SET))
    job_ids |= set(await redis_cache.client.smembers(JOB_SUSPECT_SET))
    sessions: set[str] = set()
    for job_id in sorted(job_ids):
        feed = await redis_cache.client.xrange(
            f"{JOB_EVENTS_PREFIX}{job_id}", _FEED_START, _FEED_END
        )
        for _entry_id, fields in feed:
            sessions |= _frame_session_ids(fields)
    return sessions


def _job_id(member: object) -> str:
    """Decode one arq queue member; the pool reads raw bytes, so anything else is a misread queue."""
    if not isinstance(member, bytes):
        raise TypeError(f"{BROWSER_QUEUE} member is {type(member).__name__}, not bytes")
    return member.decode()


async def _queued_browser_jobs() -> list[str]:
    pool = await RedisPoolManager.get_pool()
    return [_job_id(member) for member in await pool.zrange(BROWSER_QUEUE, 0, -1)]


async def _pending_browser_approvals() -> dict[tuple[str, str], list[str]]:
    """Return the undecided browser_task approvals, by the (conversation, user) the ledger closes them under."""
    grouped: dict[tuple[str, str], list[str]] = defaultdict(list)
    cursor = approval_ledger.find(
        {"tool_name": BROWSER_TASK_TOOL, "outcome": None},
        {"approval_id": 1, "conversation_id": 1, "user_id": 1},
    )
    async for row in cursor:
        grouped[(row["conversation_id"], row["user_id"])].append(row["approval_id"])
    return dict(grouped)


async def _release_session(session_id: str) -> bool:
    """Dispose the session on whichever host holds it; False when neither does."""
    for host_url in dict.fromkeys((chrome_host_url(), settings.BROWSER_HOST_URL)):
        try:
            await host_client.delete_session(session_id, host_url)
        except BrowserSessionGone:
            continue
        return True
    return False


async def _drain(report: DrainReport) -> None:
    for session_id in sorted(report.sessions):
        if await _release_session(session_id):
            report.released_sessions += 1
        else:
            report.gone_sessions += 1
    if report.queued_jobs:
        pool = await RedisPoolManager.get_pool()
        await pool.delete(BROWSER_QUEUE, *[f"{ARQ_JOB_PREFIX}{job}" for job in report.queued_jobs])
    if report.keys:
        await redis_cache.client.delete(*sorted(report.keys))
    for (conversation_id, user_id), approval_ids in report.approvals.items():
        await _withdraw(report, conversation_id, user_id, approval_ids)


async def _withdraw(
    report: DrainReport, conversation_id: str, user_id: str, approval_ids: list[str]
) -> None:
    """Withdraw the approvals through the log; one the log never asked has only its ledger row to close."""
    logged: list[str] = []
    for approval_id in approval_ids:
        if await logged_request(conversation_id, user_id, approval_id) is not None:
            logged.append(approval_id)
        elif await approval_ledger_repository.settle(approval_id, ApprovalOutcome.WITHDRAWN):
            report.withdrawn_approvals += 1
    withdrawn = await cancel_ledger_approvals(
        conversation_id, user_id, logged, ApprovalOutcome.WITHDRAWN
    )
    report.withdrawn_approvals += len(withdrawn)


async def migrate(apply: bool) -> DrainReport:
    """Release the live jobs' sessions, then delete the old job, handoff and queue state; return what it did."""
    report = DrainReport(apply=apply)
    report.keys = (
        await _scan(JOB_KEY_PATTERN)
        | await _scan(JOB_SET_PATTERN)
        | await _scan(HANDOFF_KEY_PATTERN)
    )
    report.sessions = await _held_sessions()
    report.queued_jobs = await _queued_browser_jobs()
    report.approvals = await _pending_browser_approvals()
    if apply:
        await _drain(report)
    _render(report)
    return report


def _render(report: DrainReport) -> None:
    mode = "APPLY" if report.apply else "DRY RUN"
    print(f"[{mode}] browser job and handoff keys:     {len(report.keys)}")
    print(f"[{mode}] queued ARQ browser jobs:          {len(report.queued_jobs)}")
    print(f"[{mode}] host sessions held by live jobs:  {len(report.sessions)}")
    print(f"[{mode}] pending browser_task approvals:   {report.approval_count}")
    if report.apply:
        print(
            f"released {report.released_sessions} sessions "
            f"({report.gone_sessions} already gone from the hosts); "
            f"withdrew {report.withdrawn_approvals} approvals"
        )
    else:
        print("Re-run with --apply to write these changes.")


if __name__ == "__main__":
    asyncio.run(migrate(apply=apply_requested(__doc__)))
