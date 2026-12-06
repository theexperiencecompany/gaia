"""Two browser stacks, one per xdist worker, share no store their app processes use.

A stack reads every conversation in its Mongo database against the executor locks in
its own Redis; on a shared database one stack's live runs looked lost to the other,
so their results woke a step in the wrong stack and never reached the user.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.constants.browser import BrowserEngine
from tests.integration.real.browser._stack.processes import browser_host
from tests.integration.real.browser._stack.progress import Progress
from tests.integration.real.browser._stack.stack import BrowserStack


def _stores_of(
    worker: str, tmp_path: Path, progress: Progress, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, str, str]:
    """Build (not start) the stack worker would boot; return the Redis, Mongo database and RabbitMQ its app processes get."""
    monkeypatch.setenv("PYTEST_XDIST_WORKER", worker)
    stack = BrowserStack(tmp_path / worker, progress)
    site = ((), tmp_path / "ca.pem")
    stack.chrome = browser_host(BrowserEngine.CHROMIUM, "chrome", stack.host_key, site, tmp_path)
    stack.obscura = browser_host(BrowserEngine.OBSCURA, "obscura", stack.host_key, site, tmp_path)
    env = stack._app_environment()
    assert stack.bot.rabbitmq_url == env["RABBITMQ_URL"]
    return env["REDIS_URL"], env["MONGO_DB_NAME"], env["RABBITMQ_URL"]


def test_stacks_on_two_workers_share_no_store(
    tmp_path: Path, progress: Progress, monkeypatch: pytest.MonkeyPatch
) -> None:
    # On one vhost, each stack's bot consumed the other's outbound deliveries.
    redis_a, mongo_a, rabbit_a = _stores_of("gw0", tmp_path, progress, monkeypatch)
    redis_b, mongo_b, rabbit_b = _stores_of("gw1", tmp_path, progress, monkeypatch)

    assert redis_a != redis_b
    assert mongo_a != mongo_b
    assert rabbit_a != rabbit_b
