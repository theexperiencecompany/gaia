"""Replay the member-removal model on the real stop_acting_for_removed_member.

Real: stop_acting_for_removed_member, its step list, its per-item failure handling and the 503.
Stubbed at seams: the link and connected-app revocations, the repository that says what still runs (it follows the replay's world) and
pause_for, which parks at "stop_w" / "stop_r" by task and then works or raises as the model says.
"""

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

    async def acting(*_: object) -> list[object]:
        return [SimpleNamespace(id=item) for item in ("w", "r") if world[item] != "stopped"]

    async def stop(task: SimpleNamespace, *_: object) -> None:
        await scheduler.gate(f"stop_{task.id}")
        if not world["works"]:
            world[task.id] = "failed"
            raise RuntimeError(f"could not stop {task.id}")
        world[task.id] = "stopped"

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
        patch.object(member_offboarding.task_repository, "acting_for", acting),
        patch.object(member_offboarding, "pause_for", stop),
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
