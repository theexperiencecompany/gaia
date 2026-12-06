"""The browser job drain removes only the deleted job path's state, and only on --apply."""

from collections.abc import AsyncIterator, Iterator
import json
from unittest.mock import AsyncMock, MagicMock, patch

from arq.connections import ArqRedis
import fakeredis.aioredis
import pytest
from redis.typing import EncodableT, FieldT
from scripts.drain_browser_jobs import BROWSER_QUEUE, migrate

from app.config.settings import settings
from app.db.redis import redis_cache
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.conversation_log import conversation_log_repository
from app.services.browser import host_client
from app.services.browser.exceptions import BrowserSessionGone
from scripts import drain_browser_jobs as drain
from shared.py.approvals import ApprovalOutcome

PRIMARY_HOST = "http://obscura-host"
CHROME_HOST = "http://chrome-host"
FEEDS = ("browser:job:events:j1", "browser:job:events:j2")
SURVIVORS = ("browser:live:x", "browser:sess:y", "arq:queue:default")
JOB_KEYS = (
    "browser:job:j1",
    "browser:job:latest:conv-1",
    "browser:job:ending:j1",
    "browser:job:alive:j1",
    "browser:job:wait:j1",
    "browser:job:inbox:j1",
    "browser:job:lock:conv-1",
    "browser:jobs:to_wake",
)
HANDOFF_KEYS = (
    "browser:handoff:h1",
    "browser:handoff:h1:settled",
    "browser:handoff:h1:wake",
    "browser:handoff:reply:telegram:u1",
)


def _card_frame(session_id: str | None) -> dict[FieldT, EncodableT]:
    entry = {
        "tool_name": "browser_task_data",
        "data": {"kind": "session", "session_id": session_id},
    }
    return _frame({"tool_data": [entry]})


def _frame(payload: dict[str, object]) -> dict[FieldT, EncodableT]:
    return {"payload": json.dumps(payload)}


class _Cursor:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def __aiter__(self) -> AsyncIterator[dict]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[dict]:
        for row in self._rows:
            yield row


class _Ledger:
    """Applies the equality filter the drain sends, so selecting the wrong rows fails a test."""

    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows

    def find(self, query: dict, _projection: dict) -> _Cursor:
        return _Cursor([row for row in self.rows if all(row.get(k) == v for k, v in query.items())])


def _approval(approval_id: str, tool_name: str, outcome: str | None = None) -> dict:
    return {
        "approval_id": approval_id,
        "tool_name": tool_name,
        "outcome": outcome,
        "conversation_id": "conv-1",
        "user_id": "user-1",
    }


@pytest.fixture
async def redis(fake_redis: fakeredis.aioredis.FakeRedis) -> fakeredis.aioredis.FakeRedis:
    for key in (*JOB_KEYS, *HANDOFF_KEYS, *SURVIVORS):
        await fake_redis.set(key, "1")
    await redis_cache.client.sadd("browser:jobs:live", "j1")
    await redis_cache.client.sadd("browser:jobs:suspect", "j2")
    await fake_redis.xadd("browser:job:events:j1", _card_frame("sess-a"))
    await fake_redis.xadd("browser:job:events:j1", _card_frame("sess-a"))
    await fake_redis.xadd("browser:job:events:j1", _card_frame(None))
    await fake_redis.xadd("browser:job:events:j2", _card_frame("sess-b"))
    await fake_redis.xadd("browser:job:events:j1", _frame({"browser_job_done": True}))
    return fake_redis


@pytest.fixture
async def queued(arq_queue: ArqRedis) -> ArqRedis:
    await arq_queue.enqueue_job("run_browser_job", {}, _queue_name=BROWSER_QUEUE, _job_id="q1")
    await arq_queue.enqueue_job("reap_browser_jobs", _queue_name=BROWSER_QUEUE, _job_id="q2")
    await arq_queue.enqueue_job("other_task", _queue_name="arq:queue:default", _job_id="keep")
    return arq_queue


@pytest.fixture
def ledger() -> Iterator[_Ledger]:
    rows = _Ledger(
        [
            _approval("ap_pending", "browser_task"),
            _approval("ap_decided", "browser_task", "approved"),
            _approval("ap_other_tool", "send_email"),
        ]
    )
    with patch.object(drain, "approval_ledger", rows):
        yield rows


@pytest.fixture
def hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "BROWSER_HOST_URL", PRIMARY_HOST)
    monkeypatch.setattr(settings, "BROWSER_CHROME_HOST_URL", CHROME_HOST)


@pytest.fixture
def delete_session() -> Iterator[AsyncMock]:
    with patch.object(host_client, "delete_session", AsyncMock()) as mock:
        yield mock


@pytest.fixture
def cancel() -> Iterator[AsyncMock]:
    with (
        patch.object(drain, "logged_request", AsyncMock(return_value=MagicMock())),
        patch.object(drain, "cancel_ledger_approvals", AsyncMock(side_effect=_close)) as mock,
    ):
        yield mock


async def _close(
    _conversation: str, _user: str, ids: list[str], _outcome: ApprovalOutcome
) -> list[str]:
    return list(ids)


@pytest.mark.unit
@pytest.mark.usefixtures("ledger", "hosts")
class TestDrainBrowserJobs:
    async def test_a_dry_run_reports_everything_and_writes_nothing(
        self, redis, queued, delete_session, cancel
    ) -> None:
        report = await migrate(apply=False)

        assert len(report.keys) == len(JOB_KEYS) + len(HANDOFF_KEYS) + 4
        assert sorted(report.queued_jobs) == ["q1", "q2"]
        assert report.sessions == {"sess-a", "sess-b"}
        assert report.approvals == {("conv-1", "user-1"): ["ap_pending"]}
        assert await redis.exists(*JOB_KEYS, *HANDOFF_KEYS) == len(JOB_KEYS) + len(HANDOFF_KEYS)
        assert await queued.zcard(BROWSER_QUEUE) == 2
        delete_session.assert_not_called()
        cancel.assert_not_called()

    async def test_apply_deletes_the_job_and_handoff_keys_and_only_those(
        self, redis, queued, delete_session, cancel
    ) -> None:
        await migrate(apply=True)

        assert await redis.exists(*JOB_KEYS, *HANDOFF_KEYS) == 0
        assert await redis.exists(*FEEDS, "browser:jobs:live", "browser:jobs:suspect") == 0
        assert [await redis.exists(key) for key in SURVIVORS] == [1, 1, 1]

    async def test_apply_releases_each_live_jobs_session_once(
        self, redis, queued, delete_session, cancel
    ) -> None:
        await migrate(apply=True)

        released = sorted(call.args for call in delete_session.await_args_list)
        assert released == [("sess-a", CHROME_HOST), ("sess-b", CHROME_HOST)]

    async def test_a_session_the_chrome_host_lost_is_tried_on_the_primary_host(
        self, redis, queued, delete_session, cancel
    ) -> None:
        async def only_the_primary_holds_it(session_id: str, host_url: str) -> None:
            if host_url == CHROME_HOST:
                raise BrowserSessionGone("gone")

        delete_session.side_effect = only_the_primary_holds_it

        report = await migrate(apply=True)

        assert report.released_sessions == 2
        assert [call.args[1] for call in delete_session.await_args_list] == [
            CHROME_HOST,
            PRIMARY_HOST,
            CHROME_HOST,
            PRIMARY_HOST,
        ]

    async def test_a_session_no_host_holds_is_counted_gone_not_an_error(
        self, redis, queued, delete_session, cancel
    ) -> None:
        delete_session.side_effect = BrowserSessionGone("gone")

        report = await migrate(apply=True)

        assert (report.released_sessions, report.gone_sessions) == (0, 2)

    async def test_apply_removes_queued_browser_jobs_and_their_payloads(
        self, redis, queued, delete_session, cancel
    ) -> None:
        await migrate(apply=True)

        assert await queued.zcard(BROWSER_QUEUE) == 0
        assert await queued.exists("arq:job:q1", "arq:job:q2") == 0
        assert await queued.zcard("arq:queue:default") == 1
        assert await queued.exists("arq:job:keep") == 1

    async def test_apply_withdraws_only_pending_browser_task_approvals(
        self, redis, queued, delete_session, cancel
    ) -> None:
        report = await migrate(apply=True)

        cancel.assert_awaited_once_with(
            "conv-1", "user-1", ["ap_pending"], ApprovalOutcome.WITHDRAWN
        )
        assert report.withdrawn_approvals == 1

    @pytest.mark.regression
    async def test_an_approval_the_log_never_asked_closes_on_the_ledger_alone(
        self, redis, queued, delete_session
    ) -> None:
        row = MagicMock(approval_id="ap_pending", conversation_id="conv-1", user_id="user-1")
        with (
            patch.object(conversation_log_repository, "read_log", AsyncMock(return_value=[])),
            patch.object(
                approval_ledger_repository, "get_by_approval_id", AsyncMock(return_value=row)
            ),
            patch.object(
                approval_ledger_repository, "claim_delivery", AsyncMock(return_value=None)
            ),
            patch.object(
                approval_ledger_repository, "settle", AsyncMock(return_value=True)
            ) as settle,
        ):
            report = await migrate(apply=True)

        settle.assert_awaited_once_with("ap_pending", ApprovalOutcome.WITHDRAWN)
        assert report.withdrawn_approvals == 1

    async def test_an_unreadable_card_frame_fails_the_step_instead_of_skipping_a_session(
        self, redis, queued, delete_session, cancel
    ) -> None:
        await redis.xadd("browser:job:events:j1", {"payload": json.dumps({"tool_data": "nope"})})

        with pytest.raises(ValueError, match="tool_data"):
            await migrate(apply=True)

        assert await redis.exists(*JOB_KEYS) == len(JOB_KEYS)
