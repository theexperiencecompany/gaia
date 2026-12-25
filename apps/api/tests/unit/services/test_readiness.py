"""Readiness aggregation: every dependency answers for itself, and none can stall the probe."""

import asyncio
import contextlib
import gc
from types import SimpleNamespace
from unittest.mock import AsyncMock, create_autospec, patch

import pytest

from app.constants.log_tags import LogTag
from app.db.rabbitmq import RabbitMQPublisher
from app.services import readiness
from app.services.readiness import DependencyNotConnectedError
from tests.helpers import captured_wide_event


async def _answers() -> None:
    return None


async def _refuses() -> None:
    raise ConnectionRefusedError("connect to chromadb:8000 refused — secret-host")


async def _hangs() -> None:
    await asyncio.sleep(60)


async def _hangs_through_cancellation() -> None:
    try:
        await asyncio.sleep(60)
    except asyncio.CancelledError:
        await asyncio.sleep(60)  # asyncpg's cancel waits on a paused server


@pytest.fixture
def checks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(readiness, "READINESS_CHECK_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(
        readiness,
        "DEPENDENCY_CHECKS",
        {"postgres": _answers, "chromadb": _refuses, "redis": _hangs},
    )


async def test_each_dependency_reports_its_own_outcome(checks: None) -> None:
    result = await readiness.check_readiness()

    by_name = {d.name: d for d in result.dependencies}
    assert result.status == "not_ready"
    assert by_name["postgres"].ok is True
    assert by_name["chromadb"].error_type == "ConnectionRefusedError"
    assert by_name["redis"].error_type == "TimeoutError"


async def test_a_hung_dependency_is_cut_off_at_the_timeout(checks: None) -> None:
    started = asyncio.get_running_loop().time()

    await readiness.check_readiness()

    assert asyncio.get_running_loop().time() - started < 1


async def test_a_ping_that_outlives_its_cancellation_cannot_stall_the_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(readiness, "READINESS_CHECK_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(readiness, "DEPENDENCY_CHECKS", {"postgres": _hangs_through_cancellation})

    result = await asyncio.wait_for(readiness.check_readiness(), timeout=1)

    [status] = result.dependencies
    assert (result.status, status.ok, status.error_type) == ("not_ready", False, "TimeoutError")


async def test_failures_expose_the_exception_type_never_its_message(checks: None) -> None:
    result = await readiness.check_readiness()

    assert "secret-host" not in result.model_dump_json()


async def test_all_answering_is_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(readiness, "DEPENDENCY_CHECKS", {"postgres": _answers, "redis": _answers})

    result = await readiness.check_readiness()

    assert result.status == "ready"


def _clock(monkeypatch: pytest.MonkeyPatch, *readings: float) -> None:
    ticks = iter(readings)
    # Only readiness's clock: the event loop keeps reading the real one.
    monkeypatch.setattr(readiness, "time", SimpleNamespace(monotonic=lambda: next(ticks)))


@pytest.mark.parametrize(
    ("ping", "ok"), [(_answers, True), (_refuses, False)], ids=["answers", "refuses"]
)
async def test_latency_is_the_checks_own_wall_time_in_milliseconds(
    monkeypatch: pytest.MonkeyPatch, ping, ok: bool
) -> None:
    monkeypatch.setattr(readiness, "DEPENDENCY_CHECKS", {"chromadb": ping})
    _clock(monkeypatch, 10.0, 10.0123456)

    [status] = (await readiness.check_readiness()).dependencies

    assert (status.ok, status.latency_ms) == (ok, 12.35)


async def test_each_failure_is_warned_naming_its_dependency(checks: None) -> None:
    async with captured_wide_event() as event:
        await readiness.check_readiness()

    assert sorted(event["warnings"], key=lambda w: w["dependency"]) == [
        {
            "msg": f"{LogTag.STARTUP} Readiness check failed",
            "dependency": "chromadb",
            "error": "connect to chromadb:8000 refused — secret-host",
            "error_type": "ConnectionRefusedError",
        },
        {
            "msg": f"{LogTag.STARTUP} Readiness check failed",
            "dependency": "redis",
            "error": "",
            "error_type": "TimeoutError",
        },
    ]


async def test_an_abandoned_ping_is_held_until_it_finishes_then_released(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = asyncio.Event()

    async def slow_to_stop() -> None:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            await release.wait()
            raise

    monkeypatch.setattr(readiness, "READINESS_CHECK_TIMEOUT_SECONDS", 0.01)

    with pytest.raises(TimeoutError):
        await readiness._bounded(slow_to_stop)
    [held] = readiness._cancelling_pings
    release.set()
    await asyncio.wait({held})
    await asyncio.sleep(0)

    assert readiness._cancelling_pings == set()


async def test_an_abandoned_ping_that_fails_while_stopping_is_never_reported_unretrieved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fails_while_stopping() -> None:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            raise ConnectionError("pool closed") from None

    unretrieved: list[dict[str, object]] = []
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "call_exception_handler", unretrieved.append)
    monkeypatch.setattr(readiness, "READINESS_CHECK_TIMEOUT_SECONDS", 0.01)

    with pytest.raises(TimeoutError):
        await readiness._bounded(fails_while_stopping)
    [held] = readiness._cancelling_pings
    await asyncio.wait({held})
    await asyncio.sleep(0)
    del held
    gc.collect()

    assert unretrieved == []


@pytest.mark.parametrize("connected", [True, False])
async def test_rabbitmq_is_ready_only_while_its_connection_is_open(connected: bool) -> None:
    publisher = create_autospec(RabbitMQPublisher, instance=True)
    publisher.is_connected.return_value = connected
    refused = contextlib.nullcontext() if connected else pytest.raises(DependencyNotConnectedError)

    with (
        patch.object(readiness, "get_rabbitmq_publisher", AsyncMock(return_value=publisher)),
        refused,
    ):
        await readiness._ping_rabbitmq()
