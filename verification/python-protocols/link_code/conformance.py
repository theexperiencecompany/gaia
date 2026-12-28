"""Replay the link-code model's behaviours on the real redeem_link_code, one Redis command at a time.

Real: redeem_link_code, the code service's claim, release and spend, their Redis commands
(fakeredis). Stubbed at their seams, each parking at a gate where the model steps: the plan check
and complete_platform_link ("link"), resolve_bot_user ("resolve"); the rest (API key, profile,
first-contact text, transcript write) answer at once.
"""

from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, patch

from harness.interleave import ConformanceError, Scheduler, current_actor, follow
from harness.stores import gated_redis
from harness.traces import Behaviour, Step

from app.api.v1.endpoints.bot_links import redeem_link_code
from app.models.bot_models import RedeemLinkCodeRequest, RedeemLinkCodeResponse
from app.models.platform_models import PlatformLinkCompletion, PlatformLinkResult
from app.models.user_models import OnboardingNeed, OnboardingPreferences
from app.services.platform_link_code_service import (
    _claim_key,
    _code_key,
    mint_platform_link_code,
)
from app.services.platform_link_completion import PostLinkSideEffectError
from app.utils.errors import AppError

MODULE = "app.api.v1.endpoints.bot_links"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
PREFS = OnboardingPreferences(profession="founder", needs=[OnboardingNeed.INBOX])
#: The model's actor actions and the gate the real code parks on for each.
OPERATION = {
    "set_nx": "redis.set_nx",
    "get_claim": "redis.get",
    "get_payload": "redis.get",
    "link": "link",
    "release": "redis.delete",
    "spend_marker": "redis.set",
    "spend_record": "redis.delete",
    "resolve": "resolve",
}
#: The model's phase for a tap parked on each gate.
PHASE_GATE = {
    "set_nx": "redis.set_nx",
    "get_claim": "redis.get",
    "get_payload": "redis.get",
    "link": "link",
    "release_refused": "redis.delete",
    "release_gone": "redis.delete",
    "spend_marker": "redis.set",
    "spend_record": "redis.delete",
    "resolve": "resolve",
}
HTTP_ANSWER = {400: "expired", 429: "refused", 503: "busy"}


class _World:
    """The platform side the taps share: whether the account is linked, and how often linking ran."""

    def __init__(self, scheduler: Scheduler) -> None:
        self.scheduler = scheduler
        self.scenario: dict[str, str] = {}
        self.links = 0
        self.acted: set[str] = set()

    async def plan(self, *_: object) -> None:
        if self.scenario[current_actor()] == "refused":
            await self.scheduler.gate("link")
            raise AppError(message="needs a plan", status_code=429)

    async def complete(self, *_: object, **__: object) -> PlatformLinkCompletion:
        await self.scheduler.gate("link")
        self.links += 1
        self.acted.add(current_actor())
        if self.scenario[current_actor()] == "fails_after_link":
            raise PostLinkSideEffectError("greeting not queued")
        return PlatformLinkCompletion(
            link=PlatformLinkResult(
                status="linked",
                platform="telegram",
                platform_user_id="TG42",
                connected_at="2026-09-01T00:00:00Z",
                is_new_link=True,
            ),
            first_contact_delivered=True,
        )

    async def resolve(self, *_: object) -> object:
        await self.scheduler.gate("resolve")
        return MagicMock(user_id=USER_ID) if self.links else None


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    scheduler = Scheduler()
    world = _World(scheduler)
    async with gated_redis(scheduler) as redis:
        code = await mint_platform_link_code(USER_ID, PREFS)

        async def take(step: Step) -> None:
            if step.action == "lapse":
                await redis.delete(_code_key(code))
                return
            tap = str(step.arguments[0])
            if step.action == "start":
                world.scenario[tap] = str(step.arguments[1])
                await scheduler.spawn(tap, redeem_link_code(_request(), _body(code)))
            else:
                await scheduler.step(tap, OPERATION[step.action])

        async def check(state: dict[str, object]) -> None:
            claim = await redis.get(_claim_key(code))
            _expect("claim", state["claim"], {None: "", "1": "held", "spent": "spent"}[claim])
            _expect("code_exists", state["code_exists"], bool(await redis.exists(_code_key(code))))
            _expect("links", state["links"], world.links)
            phases, answers = state["phase"], state["answer"]
            assert isinstance(phases, dict) and isinstance(answers, dict)
            for tap, phase in phases.items():
                if phase == "done":
                    _expect(
                        f"{tap}'s answer",
                        answers[tap],
                        _answer(scheduler.outcome(tap), tap in world.acted),
                    )
                elif phase != "idle":
                    _expect(f"{tap}'s next step", PHASE_GATE[str(phase)], scheduler.at(tap))

        with ExitStack() as stack:
            for name, stub in {
                "require_bot_api_key": AsyncMock(),
                "require_platform_plan": world.plan,
                "get_user_by_id": AsyncMock(return_value=None),
                "build_first_contact": AsyncMock(return_value=["hi"]),
                "complete_platform_link": world.complete,
                "_persist_first_contact": AsyncMock(),
                "resolve_bot_user": world.resolve,
            }.items():
                stack.enter_context(patch(f"{MODULE}.{name}", stub))
            try:
                await follow(behaviour, take, check)
            finally:
                await scheduler.close()


def _body(code: str) -> RedeemLinkCodeRequest:
    return RedeemLinkCodeRequest(platform="telegram", platform_user_id="TG42", code=code)


def _request() -> MagicMock:
    request = MagicMock()
    request.state.bot_platform = "telegram"
    request.state.bot_platform_user_id = "TG42"
    return request


def _answer(outcome: object, acted: bool) -> str:
    if isinstance(outcome, PostLinkSideEffectError):
        return "raised_after_link"
    if isinstance(outcome, AppError):
        return HTTP_ANSWER[outcome.status_code]
    if not isinstance(outcome, RedeemLinkCodeResponse) or not outcome.linked:
        raise ConformanceError(f"the tap ended with {outcome!r}")
    return "linked" if acted else "linked_without_acting"


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
