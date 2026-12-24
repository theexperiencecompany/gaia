"""Replay the connect-link model on the real connect-link service, one Redis command at a time.

Real: build_connect_link_url, resolve_and_consume_connect_code, preview_connect_code and their
Redis commands (fakeredis). Stubbed: the integration and user lookups the preview names.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.stores import gated_redis
from harness.traces import Behaviour, Step

from app.constants.cache import CONNECT_LINK_PREFIX
from app.services import connect_link_service as service

USER_ID = "6812f0b3c9a14e2b7d5a91cc"


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    scheduler = Scheduler()
    async with gated_redis(scheduler) as redis:
        url = await service.build_connect_link_url(USER_ID, "gmail")
        assert url is not None
        code = url.rsplit("/", 1)[1]
        key = f"{CONNECT_LINK_PREFIX}:{code}"
        resolved = SimpleNamespace(name="Gmail", icon_url=None)

        async def take(step: Step) -> None:
            if step.action == "start":
                await scheduler.spawn(
                    str(step.arguments[0]), service.resolve_and_consume_connect_code(code)
                )
            elif step.action == "open_link":
                await scheduler.step(str(step.arguments[0]), "redis.getdel")
            elif step.action == "preview":
                await service.preview_connect_code(code, None)
            else:
                await redis.delete(key)

        async def check(model: dict[str, object]) -> None:
            _expect("stored", model["stored"], bool(await redis.exists(key)))
            phases = model["phase"]
            assert isinstance(phases, dict)
            admitted = 0
            for tap, phase in phases.items():
                if phase == "done":
                    admitted += scheduler.outcome(tap) is not None
                elif phase != "idle":
                    _expect(f"{tap}'s next step", "redis.getdel", scheduler.at(tap))
            _expect("admitted", model["admitted"], admitted)

        with (
            patch.object(service.IntegrationResolver, "resolve", AsyncMock(return_value=resolved)),
            patch.object(
                service.user_repository,
                "get",
                AsyncMock(return_value=SimpleNamespace(email="a@example.com")),
            ),
        ):
            try:
                await follow(behaviour, take, check)
            finally:
                await scheduler.close()


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
