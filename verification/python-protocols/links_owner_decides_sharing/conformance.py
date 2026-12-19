"""Replay the link-sharing model on the real attach_link and its state reading.

Real: attach_link, access.link_state / SHARING_OFF. Stubbed at seams: the repository's newest-link
read (it follows the replay's world), share (records the access GAIA asked for), the snapshot refresh.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from harness.interleave import ConformanceError, follow
from harness.traces import Behaviour, Step

from app.models.short_link_models import (
    LinkAccess,
    RecordTarget,
    RevokeReason,
    ShortLink,
    ShortLinkTargetType,
)
from app.services.links import service

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
TARGET = RecordTarget(type=ShortLinkTargetType.TODO_DELIVERABLE, id="todo-1")


def _link(world: dict[str, object]) -> ShortLink | None:
    """Build the target's newest link as the world's state says it stands."""
    base = {"slug": "abcdefghijk", "user_id": USER_ID, "target": TARGET, "access": world["access"]}
    state = world["state"]
    if state == "none":
        return None
    if state == "live":
        return ShortLink(**base)
    if world["off_how"] == "stopped":
        return ShortLink(**base, revoked=True, revoked_reason=RevokeReason.OWNER)
    if world["off_how"] == "expired":
        return ShortLink(**base, expires_at=datetime.now(UTC) - timedelta(hours=1))
    return ShortLink(**base, revoked=True, revoked_reason=RevokeReason.TAKEDOWN)


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    world: dict[str, object] = {
        "state": "none",
        "access": LinkAccess.OWNER,
        "origin": "owner",
        "off_how": "",
        "widened": False,
    }

    async def latest(*_: object) -> ShortLink | None:
        return _link(world)

    async def share(_user: str, _target: object, settings: object, **kwargs: object) -> ShortLink:
        world.update(
            state="live",
            access=settings.access,
            origin="gaia" if kwargs.get("gaia_attached") else "owner",
        )
        return _link(world)

    async def take(step: Step) -> None:
        if step.action == "attach":
            await service.attach_link(USER_ID, TARGET)
        elif step.action == "share":
            if world["state"] != "live":
                world.update(
                    state="live",
                    access=LinkAccess.PUBLIC if step.arguments[0] else LinkAccess.OWNER,
                    origin="owner",
                    widened=False,
                )
        elif step.action == "widen":
            if world["state"] == "live" and world["access"] is LinkAccess.OWNER:
                world.update(access=LinkAccess.PUBLIC, widened=True)
        elif world["state"] == "live":
            world.update(state="off", off_how=step.arguments[0])

    async def check(model: dict[str, object]) -> None:
        _expect("state", model["state"], world["state"])
        _expect(
            "off_how",
            model["off_how"],
            world["off_how"] if world["state"] == "off" else model["off_how"],
        )
        _expect(
            "origin",
            model["origin"] if model["state"] == "live" else "-",
            world["origin"] if world["state"] == "live" else "-",
        )
        if model["state"] == "live":
            _expect(
                "access",
                model["access"],
                "owner" if world["access"] is LinkAccess.OWNER else "wide",
            )

    with (
        patch.object(service.short_link_repository, "get_latest_for_target", latest),
        patch.object(service, "share", share),
        patch.object(service, "_refresh_snapshot", AsyncMock()),
    ):
        await follow(behaviour, take, check)


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
