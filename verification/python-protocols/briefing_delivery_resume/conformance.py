"""Replay the delivery model's behaviours on the real deliver_brief, one external call at a time.

Real: deliver_brief, its step order, its record-before-next-slow-call rule and its skip of
recorded steps. Stubbed at their seams, each parking at a gate where the model steps: the
notification send (_notify), the Briefings message (post_brief_message), the chat post
(_post_to_chat), and the repository's record_step / complete_delivery, which write an in-memory
brief row that survives a crash. The held-results, draws, shown-items and settlement writes
answer at once (the brief carries none); the message text is a fixed string.
"""

from contextlib import ExitStack
import traceback
from unittest.mock import AsyncMock, MagicMock, patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.traces import Behaviour, Step

from app.constants.briefing import BriefChannel
from app.constants.notifications import NotificationKind
from app.models.brief_document_models import BriefDelivery, DeliveryStep
from app.models.chat_models import ConversationSource
from app.services.briefing import delivery
from app.services.delivery.chat_channel import ChatChannel

GATE = {
    "notify": "notify",
    "rec_n": "record",
    "conv": "converse",
    "rec_c": "record",
    "chat": "chat",
    "rec_p": "record",
    "complete": "complete",
}
STEP_OF = {"rec_n": DeliveryStep.NOTIFICATION, "rec_c": DeliveryStep.CONVERSATION}


class _Row:
    """The stored brief: what a crash cannot lose."""

    def __init__(self) -> None:
        self.done: list[DeliveryStep] = []
        self.completed = False
        self.sent = {"notify": 0, "converse": 0, "chat": 0}
        self.resent_recorded = False


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    scheduler = Scheduler()
    row = _Row()
    runs: list[str] = []
    user = MagicMock(id="6812f0b3c9a14e2b7d5a91cc")
    target = ChatChannel(source=ConversationSource.TELEGRAM, platform_user_id="42")

    def stored_brief() -> MagicMock:
        brief = MagicMock(id="brief_1", edition=None, delivered_channels=[])
        brief.delivery = BriefDelivery(
            push=True,
            channels=list(BriefChannel),
            notification_kind=NotificationKind.BRIEFING_NOTE,
            done=list(row.done),
        )
        return brief

    def sending(gate: str, step: DeliveryStep) -> object:
        async def send(*_: object, **__: object) -> list[object] | bool | None:
            await scheduler.gate(gate)
            if step in row.done:
                row.resent_recorded = True
            row.sent[gate] += 1
            return [] if gate == "notify" else True if gate == "chat" else None

        return send

    async def record_step(_user: str, _brief: str, step: DeliveryStep, _reached: object) -> None:
        await scheduler.gate("record")
        if step not in row.done:
            row.done.append(step)

    async def complete_delivery(*_: object) -> None:
        await scheduler.gate("complete")
        row.completed = True

    async def take(step: Step) -> None:
        if step.action == "crash":
            await scheduler.crash(runs[-1])
            return
        if step.action == "start":
            runs.append(f"run{len(runs)}")
            await scheduler.spawn(runs[-1], delivery.deliver_brief(user, stored_brief()))
            if scheduler.at(runs[-1]) == "finished" and not row.completed:
                raise ConformanceError(
                    f"deliver_brief ended without completing the delivery: {_trace(scheduler.outcome(runs[-1]))}"
                )
            return
        await scheduler.step(runs[-1], GATE[step.action])

    async def check(state: dict[str, object]) -> None:
        for name, recorded in (
            ("done_n", DeliveryStep.NOTIFICATION),
            ("done_c", DeliveryStep.CONVERSATION),
            ("done_p", DeliveryStep.CHAT),
        ):
            _expect(name, state[name], recorded in row.done)
        _expect("completed", state["completed"], row.completed)
        _expect("sent_n", state["sent_n"], row.sent["notify"])
        _expect("sent_c", state["sent_c"], row.sent["converse"])
        _expect("sent_p", state["sent_p"], row.sent["chat"])
        _expect("resent_a_recorded_step", state["resent_a_recorded_step"], row.resent_recorded)

    with ExitStack() as stack:
        for name, stub in {
            "_notify": sending("notify", DeliveryStep.NOTIFICATION),
            "post_brief_message": sending("converse", DeliveryStep.CONVERSATION),
            "_post_to_chat": sending("chat", DeliveryStep.CHAT),
            "resolve_proactive_target": AsyncMock(return_value=target),
            "delivered_message": MagicMock(return_value="brief text"),
            "persist_draws": AsyncMock(),
            "settle_brief": AsyncMock(),
        }.items():
            stack.enter_context(patch.object(delivery, name, stub))
        stack.enter_context(patch.object(delivery.briefing_repository, "record_step", record_step))
        stack.enter_context(
            patch.object(delivery.briefing_repository, "complete_delivery", complete_delivery)
        )
        stack.enter_context(
            patch.object(delivery.signal_memory_repository, "mark_shown", AsyncMock())
        )
        try:
            await follow(behaviour, take, check)
        finally:
            await scheduler.close()


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")


def _trace(outcome: object) -> str:
    if isinstance(outcome, BaseException):
        return "".join(traceback.format_exception(outcome))[-900:]
    return repr(outcome)
