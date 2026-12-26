"""The conversation runtime's composition root: the production RuntimePorts, and the steps they run here.

Built and installed once at process startup (API lifespan, ARQ worker startup). A kick
starts advance as a tracked task; while the process drains for shutdown it starts none,
and the sweeper (or the next process) advances what was left.
"""

import asyncio
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from app.agents.core.background.work_cancel import cancel_named_work, stop_idle_browser
from app.agents.llm.client import init_llm
from app.agents.middleware.factory import create_comms_history_fold
from app.config.settings import settings
from app.constants.conversation import STEP_DRAIN_GRACE_SECONDS, STEP_TICK_SECONDS
from app.db.repositories.conversation_log import conversation_log_repository
from app.memory.chat_index import index_chat
from app.models.chat_models import ReactionBy
from app.models.conversation_frame_models import EntryUpdatedFrame
from app.models.conversation_log_models import (
    CancelWork,
    LoggedEntry,
    Reaction,
    Reply,
    UserMessage,
    WithdrawApprovals,
)
from app.models.work_cancel_models import WorkCancelled
from app.services.analytics_service import capture
from app.services.conversation.ack import decide_reaction
from app.services.conversation.bot_wake import BotWakingFrames
from app.services.conversation.comms_runner import CommsGraphRunner
from app.services.conversation.comms_turn import build_comms_turn
from app.services.conversation.event_stream import RedisStreamFrames
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation.ports import ConversationAnalyticsEvent, Frames, RuntimePorts
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.step import advance, fold_history
from app.services.hil.ledger_decide import cancel_ledger_approvals
from app.services.hil.open_items import answer_plain_reply
from app.services.workflow.thread_reset import reset_workflow_threads
from app.utils.artifact_utils import FILE_LINKS
from app.utils.background_tasks import spawn_background_task
from shared.py.analytics import Dedupe, UserId
from shared.py.analytics.context import AnalyticsContext, analytics_context
from shared.py.approvals import ApprovalOutcome
from shared.py.wide_events import log, spawn_logged_task

# The entries before a message the instant reaction reads GAIA's previous words from.
_REACTION_CONTEXT_ENTRIES = 20


def _now() -> datetime:
    return datetime.now(UTC)


async def _tick() -> None:
    await asyncio.sleep(STEP_TICK_SECONDS)


class _Steps:
    """The steps running in this process, and whether it still starts new ones."""

    def __init__(self) -> None:
        self.running: set[asyncio.Task[None]] = set()  # pragma: no mutate — built at import
        self.draining = False  # pragma: no mutate — only read as truthiness


_steps = _Steps()


class _Folds:
    """The conversations folding their history in this process, and those asked to fold again."""

    def __init__(self) -> None:
        self.running: set[str] = set()  # pragma: no mutate — built at import
        self.again: set[str] = set()  # pragma: no mutate — built at import


_folds = _Folds()


class RuntimeEffects:
    """The Effects port: start a step, cancel named work, react to a just-accepted message."""

    def __init__(
        self,
        log: ConversationLogStore,
        frames: Frames,
        ports: Callable[[], RuntimePorts],
    ) -> None:
        self._log = log
        self._frames = frames
        self._ports = ports

    async def kick(self, conversation_id: str, user_id: str) -> None:
        """Start advancing the conversation here, unless this process is draining for shutdown."""
        if _steps.draining:
            return
        task = spawn_background_task(
            advance(self._ports(), conversation_id, user_id), name="conversation_step"
        )
        _steps.running.add(task)
        task.add_done_callback(_steps.running.discard)

    async def cancel_work(
        self, conversation_id: str, user_id: str, cancel: CancelWork
    ) -> WorkCancelled:
        """Cancel exactly the named tasks, running or queued, and close the approvals they wait on."""
        return await cancel_named_work(
            conversation_id,
            user_id,
            cancel.task_ids,
            approval_ids=cancel.approval_ids,
            by=cancel.by,
        )

    async def stop_browser(self, conversation_id: str, user_id: str) -> WorkCancelled:
        """Release the browser waiting between runs, as the Stop that covered no work asks."""
        return await stop_idle_browser(conversation_id, user_id)

    async def withdraw_approvals(
        self, conversation_id: str, user_id: str, withdraw: WithdrawApprovals
    ) -> None:
        """Withdraw the approvals an ended run left waiting; nothing waits on them, so nothing is told."""
        await cancel_ledger_approvals(
            conversation_id, user_id, withdraw.approval_ids, ApprovalOutcome.WITHDRAWN
        )

    async def start_ack(self, conversation_id: str, user_id: str, message_id: str) -> None:
        """Decide the instant reaction beside the step; the accept that asked never waits for it."""
        spawn_logged_task(
            "conversation_instant_reaction",
            self._react(conversation_id, user_id, message_id),
            conversation_id=conversation_id,
        )

    async def reset_workflow_threads(self, conversation_id: str) -> None:
        """Clear the fire's threads when resets are on; the previous run reaches it as its recorded trace."""
        if settings.WORKFLOW_THREAD_RESET_ENABLED:
            await reset_workflow_threads(conversation_id)

    async def fold_history(self, conversation_id: str, user_id: str) -> None:
        """Fold the settled thread beside the step; asked while one folds, it folds once more after."""
        if _steps.draining:
            return
        if conversation_id in _folds.running:
            _folds.again.add(conversation_id)
            return
        _folds.running.add(conversation_id)
        task = spawn_background_task(
            self._fold(conversation_id, user_id), name="conversation_history_fold"
        )
        _steps.running.add(task)
        task.add_done_callback(_steps.running.discard)

    async def remember(self, conversation_id: str, user_id: str) -> None:
        """Index the settled exchange for search beside the step; the hourly catch-up repeats a lost one."""
        spawn_logged_task(
            "memory_index_chat",
            index_chat(conversation_id, user_id),
            conversation_id=conversation_id,
        )

    async def _fold(self, conversation_id: str, user_id: str) -> None:
        try:
            while True:
                _folds.again.discard(conversation_id)
                await fold_history(self._ports(), conversation_id, user_id)
                if conversation_id not in _folds.again:
                    return
        finally:
            _folds.running.discard(conversation_id)

    async def _react(self, conversation_id: str, user_id: str, message_id: str) -> None:
        state = await self._log.state(conversation_id, user_id)
        recent = await self._log.read_after(
            conversation_id, user_id, max(0, state.head - _REACTION_CONTEXT_ENTRIES)
        )
        said = next(
            (
                logged.entry
                for logged in recent
                if isinstance(logged.entry, UserMessage) and logged.entry.id == message_id
            ),
            None,
        )
        if said is None:
            return
        decision = await decide_reaction(
            said.text, _previous_reply_text(recent, message_id), said.surface, user_id=user_id
        )
        if decision.emoji is None:
            return
        reacted = await self._log.react_once(
            conversation_id, user_id, message_id, Reaction(emoji=decision.emoji, by=ReactionBy.JEV)
        )
        if reacted is not None:
            await self._frames.publish(
                conversation_id, EntryUpdatedFrame(seq=reacted.seq, entry=reacted.entry)
            )


class PostHogTurnAnalytics:
    """Send a turn's end to PostHog under the analytics context of the message it answered."""

    def capture(
        self,
        user_id: str,
        event: ConversationAnalyticsEvent,
        context: AnalyticsContext,
        dedupe: Dedupe,
    ) -> None:
        """Capture the event on the user's profile with the message's attribution bound."""
        with analytics_context(context):
            capture(UserId(user_id), event, dedupe)


def _previous_reply_text(recent: Sequence[LoggedEntry], message_id: str) -> str:
    """Return GAIA's last reply before the message, or empty when it opens the conversation."""
    text = ""
    for logged in recent:
        if logged.entry.id == message_id:
            break
        if isinstance(logged.entry, Reply) and logged.entry.text:
            text = logged.entry.text
    return text


def build_runtime_ports() -> RuntimePorts:
    """Build the production ports: the Postgres log, the comms graph runner, the Redis frames stream."""
    log = ConversationLogStore(conversation_log_repository, _now)
    frames = BotWakingFrames(RedisStreamFrames())
    return RuntimePorts(
        log=log,
        # The model resolves per fold: a fresh self-host boots before its LLM key is saved.
        runner=CommsGraphRunner(
            build_comms_turn, history_fold=lambda: create_comms_history_fold(init_llm())
        ),
        frames=frames,
        effects=RuntimeEffects(log, frames, runtime_ports),
        approvals=answer_plain_reply,
        analytics=PostHogTurnAnalytics(),
        clock=_now,
        tick=_tick,
        links=FILE_LINKS,
    )


def running_steps() -> tuple[asyncio.Task[None], ...]:
    """Return the conversation steps running in this process."""
    return tuple(_steps.running)


async def drain_conversation_steps(grace_seconds: float = STEP_DRAIN_GRACE_SECONDS) -> int:
    """Stop starting steps and wait up to grace_seconds for the running ones; return how many were cut off.

    A step cut off keeps its unsettled inputs, and its alive key lapses, so the next process's sweep resumes it.
    """
    _steps.draining = True
    running = running_steps()
    cut_off = 0
    if running:
        _done, pending = await asyncio.wait(running, timeout=grace_seconds)
        for task in pending:
            task.cancel()
        cut_off = len(pending)
    log.set(conversation_drain={"running": len(running), "cut_off": cut_off})
    return cut_off
