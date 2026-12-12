"""Tell a user everything GAIA's own work is waiting on them for, as one message.

A question or a browser step from a todo's or a workflow's run is queued when it is made
(hil/notify.py). Once ASK_BATCH_WINDOW has passed, this job sends what is queued: each
ask's own text, as the run wrote it, with its link, under one short heading. An ask of a
todo or workflow that reports in the brief is held for the brief instead. A sign-in and
the question the run asked about it are one item.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from app.constants.briefing import BriefItemSource
from app.constants.notifications import (
    ASK_CHAT_LINK_LABEL,
    ASKS_HEADING_MANY,
    ASKS_HEADING_ONE,
    ProactiveMessageClass,
)
from app.constants.waits import WaiterKind
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.todos import todo_repository
from app.db.repositories.waits import wait_repository
from app.db.repositories.workflows import workflow_repository
from app.models.notification.notification_models import (
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
    notification_id,
)
from app.models.wait_models import WaitDocument
from app.services.briefing.held import HeldSource, brief_carries_today, hold_for_brief
from app.services.delivery.chat_channel import (
    ChatChannel,
    bot_chat_address,
    resolve_proactive_target,
)
from app.services.delivery.unwatched import waiting_channels
from app.services.hil.notify import (
    PendingHandoffAsk,
    clear_handoff_asks,
    pending_handoff_asks,
)
from app.services.notification_service import notification_service
from app.utils.artifact_utils import FILE_LINKS
from shared.py.wide_events import log


@dataclass(frozen=True, slots=True)
class _Owner:
    """The todo or workflow whose run asked: its name, and where its results go."""

    title: str
    delivery: WorkflowDelivery


@dataclass(frozen=True, slots=True)
class _Ask:
    """One item of the message: what the run asked, its link, and the records it stands for."""

    text: str
    link: str
    wait_ids: tuple[str, ...]
    handoff_ids: tuple[str, ...]


async def _owner_of(wait: WaitDocument) -> _Owner | None:
    if wait.waiter is WaiterKind.TODO:
        todo = await todo_repository.get(wait.waiter_id, user_id=wait.user_id)
        return None if todo is None else _Owner(todo.title, todo.delivery)
    if wait.waiter is WaiterKind.WORKFLOW:
        workflow = await workflow_repository.get_for_user(wait.waiter_id, wait.user_id)
        return None if workflow is None else _Owner(workflow.title, workflow.delivery)
    return None


def _question_ask(wait: WaitDocument) -> _Ask:
    page = FILE_LINKS.conversation_page(wait.subject_id)
    return _Ask(wait.subject_name, f"[{ASK_CHAT_LINK_LABEL}]({page})", (wait.id,), ())


def _handoff_ask(handoff_id: str, handoff: PendingHandoffAsk, wait: WaitDocument | None) -> _Ask:
    return _Ask(handoff.text, handoff.link, (wait.id,) if wait else (), (handoff_id,))


def _heading(count: int) -> str:
    return ASKS_HEADING_ONE if count == 1 else ASKS_HEADING_MANY.format(count=count)


def _message(asks: list[_Ask]) -> str:
    items = "\n\n".join(f"**{ask.text}**\n{ask.link}" for ask in asks)
    return f"{_heading(len(asks))}:\n\n{items}"


async def deliver_ask_batch(_ctx: Mapping[str, object], user_id: str) -> str:
    """Send the user's queued asks as one message, hold the ones their todo reports in the brief, and mark all told."""
    waits = await wait_repository.find_to_announce(user_id)
    handoffs = await pending_handoff_asks(user_id)
    owners = {wait.id: await _owner_of(wait) for wait in waits}
    reports_in_brief = any(
        owner and owner.delivery is WorkflowDelivery.BRIEF for owner in owners.values()
    ) and await brief_carries_today(user_id)
    waits_by_chat = {wait.subject_id: wait for wait in waits}
    asks: list[_Ask] = []
    held = 0
    for wait in waits:
        handoff = next(
            (
                (handoff_id, ask)
                for handoff_id, ask in handoffs.items()
                if ask.conversation_id == wait.subject_id
            ),
            None,
        )
        ask = _handoff_ask(*handoff, wait) if handoff else _question_ask(wait)
        owner = owners[wait.id]
        if reports_in_brief and owner and owner.delivery is WorkflowDelivery.BRIEF:
            await hold_for_brief(
                user_id,
                HeldSource(BriefItemSource.ASK, wait.waiter_id, owner.title, wait.subject_id),
                [ask.text],
            )
            await _settle(user_id, ask)
            held += 1
        else:
            asks.append(ask)
    asks.extend(
        _handoff_ask(handoff_id, handoff, None)
        for handoff_id, handoff in handoffs.items()
        if handoff.conversation_id not in waits_by_chat
    )
    if asks:
        await _send(user_id, asks)
    return f"ask batch {user_id}: sent {len(asks)}, held {held}"


async def _send(user_id: str, asks: list[_Ask]) -> None:
    target = await resolve_proactive_target(user_id)
    chat = target if isinstance(target, ChatChannel) else None
    if chat is not None:
        for wait_id in (wait_id for ask in asks for wait_id in ask.wait_ids):
            await wait_repository.address(wait_id, reply_to=bot_chat_address(chat.source, user_id))
    ids = sorted(id_ for ask in asks for id_ in (*ask.wait_ids, *ask.handoff_ids))
    await notification_service.notify(
        NotificationRequest(
            id=notification_id(user_id, "ask_batch", ",".join(ids)),
            user_id=user_id,
            source=NotificationSourceEnum.BACKGROUND_JOB,
            channels=waiting_channels(chat),
            content=NotificationContent(
                title=_heading(len(asks)), body="\n".join(ask.text for ask in asks)
            ),
            message=_message(asks),
            # A browser step lapses within minutes: quiet hours must not hold it.
            message_class=(
                ProactiveMessageClass.EXPIRING
                if any(ask.handoff_ids for ask in asks)
                else ProactiveMessageClass.ROUTINE
            ),
        )
    )
    for ask in asks:
        await _settle(user_id, ask)
    log.info("hil.ask_batch_sent", user_id=user_id, asks=len(asks))


async def _settle(user_id: str, ask: _Ask) -> None:
    if ask.wait_ids:
        await wait_repository.mark_announced(list(ask.wait_ids))
    await clear_handoff_asks(user_id, list(ask.handoff_ids))
