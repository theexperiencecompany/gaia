"""Replay the member-removal model on the real stop_acting_for_removed_member.

Real: stop_acting_for_removed_member, its step list, its per-item failure handling and the 503.
Stubbed at seams: the link and connected-app revocations, the repositories that say what still runs (they follow the replay's world) and
the two stop calls, which park at "stop_w" / "stop_r" and then work or raise as the model says.
"""

from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.traces import Behaviour, Step

from app.services import member_offboarding
from app.utils.errors import AppError

USER_ID = "6812f0b3c9a14e2b7d5a91cc"


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    scheduler = Scheduler()
    world = {"w": "running", "r": "running", "works": True, "runs": 0}

    async def activated(*_: object, **__: object) -> list[object]:
        return [SimpleNamespace(id="wf")] if world["w"] != "stopped" else []

    async def scheduled(*_: object) -> list[object]:
        return [SimpleNamespace(id="rm")] if world["r"] != "stopped" else []

    def stopper(item: str, gate: str) -> Callable[..., Awaitable[None]]:
        async def stop(*_: object, **__: object) -> None:
            await scheduler.gate(gate)
            if not world["works"]:
                world[item] = "failed"
                raise RuntimeError(f"could not stop {item}")
            world[item] = "stopped"

        return stop

    async def take(step: Step) -> None:
        if step.action == "begin":
            world["runs"] += 1
            for item in ("w", "r"):
                if world[item] == "failed":
                    world[item] = "running"
            await scheduler.spawn(
                f"run{world['runs']}", member_offboarding.stop_acting_for_removed_member(USER_ID)
            )
        elif step.action in ("stop_w", "stop_r"):
            world["works"] = bool(step.arguments[0])
            await scheduler.step(f"run{world['runs']}", step.action)
        else:
            outcome = scheduler.outcome(f"run{world['runs']}")
            reported = "incomplete" if isinstance(outcome, AppError) else "ok"
            if scheduler.at(f"run{world['runs']}") != "finished":
                raise ConformanceError(
                    "the model finishes the removal, the code is still stopping items"
                )
            world["reported"] = reported

    async def check(model: dict[str, object]) -> None:
        _expect("w", model["w"], world["w"])
        _expect("r", model["r"], world["r"])
        if model["phase"] == "finished":
            _expect("reported", model["reported"], world["reported"])
        elif model["phase"] == "removing":
            actor = f"run{world['runs']}"
            want = (
                "stop_w"
                if model["w"] == "running"
                else "stop_r"
                if model["r"] == "running"
                else "finished"
            )
            _expect("the removal's next step", want, scheduler.at(actor))

    with (
        patch.object(member_offboarding, "revoke_all_links_for_user", AsyncMock()),
        patch.object(member_offboarding, "revoke_all_for_removed_member", AsyncMock()),
        patch.object(member_offboarding.workflow_repository, "find_activated_for_user", activated),
        patch.object(
            member_offboarding.WorkflowService, "deactivate_workflow", stopper("w", "stop_w")
        ),
        patch.object(member_offboarding.reminder_repository, "find_scheduled_for_user", scheduled),
        patch.object(
            member_offboarding.reminder_scheduler, "pause_for_reason", stopper("r", "stop_r")
        ),
        patch.object(
            member_offboarding.todo_repository,
            "find_running_tracked_for_user",
            AsyncMock(return_value=[]),
        ),
        patch.object(
            member_offboarding.PlatformLinkService,
            "get_linked_platforms",
            AsyncMock(return_value={}),
        ),
    ):
        try:
            await follow(behaviour, take, check)
        finally:
            await scheduler.close()


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
