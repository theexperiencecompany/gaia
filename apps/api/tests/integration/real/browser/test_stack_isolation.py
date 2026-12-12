"""Two browser stacks, one per xdist worker, share no store their app processes use.

A stack reads every conversation in its Postgres database against the executor locks in
its own Redis; on a shared database one stack's live runs looked lost to the other,
so their results woke a step in the wrong stack and never reached the user.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from redis.asyncio import Redis

from app.constants.browser import BrowserEngine
from tests.integration.real.browser._stack.processes import StackProcess, browser_host
from tests.integration.real.browser._stack.progress import Progress
from tests.integration.real.browser._stack.stack import CLAIM_KEY, BrowserStack


def _stores_of(
    worker: str, tmp_path: Path, progress: Progress, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, str, str]:
    """Build (not start) the stack worker would boot; return the Redis, Postgres database and RabbitMQ its app processes get."""
    monkeypatch.setenv("PYTEST_XDIST_WORKER", worker)
    stack = BrowserStack(tmp_path / worker, progress, sandbox_venv=tmp_path / "venv")
    site = ((), tmp_path / "ca.pem")
    stack.chrome = browser_host(BrowserEngine.CHROMIUM, "chrome", stack.host_key, site, tmp_path)
    stack.obscura = browser_host(BrowserEngine.OBSCURA, "obscura", stack.host_key, site, tmp_path)
    env = stack._app_environment()
    assert stack.bot.rabbitmq_url == env["RABBITMQ_URL"]
    return env["REDIS_URL"], env["POSTGRES_URL"], env["RABBITMQ_URL"]


def test_stacks_on_two_workers_share_no_store(
    tmp_path: Path, progress: Progress, monkeypatch: pytest.MonkeyPatch
) -> None:
    # On one vhost, each stack's bot consumed the other's outbound deliveries.
    redis_a, postgres_a, rabbit_a = _stores_of("gw0", tmp_path, progress, monkeypatch)
    redis_b, postgres_b, rabbit_b = _stores_of("gw1", tmp_path, progress, monkeypatch)

    assert redis_a != redis_b
    assert postgres_a != postgres_b
    assert rabbit_a != rabbit_b


async def test_a_stack_this_process_abandoned_is_ended_and_its_database_taken_over(
    tmp_path: Path, progress: Progress
) -> None:
    """Run 47084398983: a teardown the timeout cut short kept this process's claim, and the rerun's boot refused it."""
    abandoned = BrowserStack(tmp_path / "abandoned", progress, sandbox_venv=tmp_path / "venv")
    await abandoned._own_the_stores()
    api = abandoned.api = StackProcess(
        name="api", argv=["sleep", "300"], env=dict(os.environ), log_path=tmp_path / "api.log"
    )
    api.start()
    rerun = BrowserStack(tmp_path / "rerun", progress, sandbox_venv=tmp_path / "venv")
    try:
        await rerun._own_the_stores()
        assert api.proc is not None
        assert api.proc.poll() is not None, (
            "the abandoned stack's API still takes this Redis's jobs"
        )
    finally:
        await rerun.stop()
        api.kill()


async def test_a_stack_refused_the_claim_leaves_the_holders_database_alone(
    tmp_path: Path, progress: Progress
) -> None:
    stack = BrowserStack(tmp_path / "refused", progress, sandbox_venv=tmp_path / "venv")
    holder = Redis.from_url(stack.redis_url, decode_responses=True)
    try:
        await holder.set(CLAIM_KEY, "another-host:1")
        await holder.set("its-queued-job", "1")
        with pytest.raises(RuntimeError, match="already a browser stack's"):
            await stack._own_the_stores()
        await stack.stop()
        assert await holder.get("its-queued-job") == "1"
    finally:
        await holder.flushdb()
        await holder.aclose()
