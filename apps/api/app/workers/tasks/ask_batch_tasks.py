"""Tell a user everything GAIA's own work is waiting on them for, as one message.

A question, a browser step or a signed-out integration (its status reads expired) from a todo's or a workflow's run
is queued when it is made (hil/notify.py). Once ASK_BATCH_WINDOW has passed, this job
takes what is queued and sends it: each ask's own text, as the run wrote it, with its
link, under one short heading. A question of a todo or workflow that reports in the brief
is held for the brief instead. A sign-in and the question the run asked about it are one
item, and an integration signed out is one item however many runs hit it.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from app.config.settings import settings
from app.constants.briefing import BriefItemSource
from app.constants.notifications import (
    ASK_CHAT_LINK_LABEL,
    ASK_SIGN_IN_LINE,
    ASK_SIGN_IN_LINK_LABEL,
    ASKS_HEADING_MANY,
    ASKS_HEADING_ONE,
    ProactiveMessageClass,
)
from app.constants.waits import WaitCondition, WaiterKind
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.todos import todo_repository
from app.db.repositories.user_integrations import user_integration_repository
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
    clear_ask_batch_mark,
    clear_handoff_asks,
    pending_handoff_asks,
)
from app.services.notification_service import notification_service
from app.utils.artifact_utils import FILE_LINKS
from app.utils.integration_links import integration_connect_path
from shared.py.wide_events import log


@dataclass(frozen=True, slots=True)
class _Owner:
    """The todo or workflow whose run asked: its name, and where its results go."""

    title: str
    delivery: WorkflowDelivery


@dataclass(frozen=True, slots=True)
class _Ask:
    """One item of the message: what the run asked, its link, and the waits and browser steps it stands for."""

    text: str
    link: str
    waits: tuple[WaitDocument, ...]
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
    return _Ask(wait.subject_name, f"[{ASK_CHAT_LINK_LABEL}]({page})", (wait,), ())


def _handoff_ask(
    handoff_id: str, handoff: PendingHandoffAsk, question: WaitDocument | None
) -> _Ask:
    return _Ask(handoff.text, handoff.link, (question,) if question else (), (handoff_id,))


def _sign_in_ask(waits: list[WaitDocument]) -> _Ask:
    """One ask for an integration however many runs hit it signed out."""
    first = waits[0]
    url = f"{settings.FRONTEND_URL}{integration_connect_path(first.subject_id)}"
    return _Ask(
        ASK_SIGN_IN_LINE.format(name=first.subject_name),
        f"[{ASK_SIGN_IN_LINK_LABEL}]({url})",
        tuple(waits),
        (),
    )


def _heading(count: int) -> str:
    return ASKS_HEADING_ONE if count == 1 else ASKS_HEADING_MANY.format(count=count)


def _message(asks: list[_Ask]) -> str:
    items = "\n\n".join(f"**{ask.text}**\n{ask.link}" for ask in asks)
    return f"{_heading(len(asks))}:\n\n{items}"


async def deliver_ask_batch(_ctx: Mapping[str, object], user_id: str) -> str:
    """Send the user's queued asks as one message and hold the ones their todo reports in the brief.

    Each ask is marked told by the write that takes it, so an ask queued meanwhile waits for
    the next batch; a batch that fails queues what it took again.
    """
    await clear_ask_batch_mark(user_id)
    taken = await wait_repository.claim_announcements(user_id)
    handoffs = await pending_handoff_asks(user_id)
    try:
        sent, held = await _tell(user_id, taken, handoffs)
    except Exception:
        await wait_repository.release_announcements([wait.id for wait in taken])
        raise
    return f"ask batch {user_id}: sent {sent}, held {held}"


async def _tell(
    user_id: str, taken: list[WaitDocument], handoffs: dict[str, PendingHandoffAsk]
) -> tuple[int, int]:
    """Hold what reports in the brief, send the rest as one message; returns how many of each."""
    integration_waits = await wait_repository.find_open(
        user_id, WaitCondition.INTEGRATION_CONNECTED
    )
    questions = _unexplained_questions(taken, integration_waits)
    owners = {wait.id: await _owner_of(wait) for wait in questions}
    reports_in_brief = any(
        owner and owner.delivery is WorkflowDelivery.BRIEF for owner in owners.values()
    ) and await brief_carries_today(user_id)
    asks: list[_Ask] = []
    held = 0
    for wait in questions:
        handoff = _handoff_about(wait, handoffs)
        ask = _handoff_ask(*handoff, wait) if handoff else _question_ask(wait)
        owner = owners[wait.id]
        if reports_in_brief and owner and owner.delivery is WorkflowDelivery.BRIEF:
            held_source = HeldSource(
                BriefItemSource.ASK, wait.waiter_id, owner.title, wait.subject_id
            )
            await hold_for_brief(user_id, held_source, [ask.text])
            await clear_handoff_asks(user_id, list(ask.handoff_ids))
            held += 1
        else:
            asks.append(ask)
    asked_about = {wait.subject_id for wait in questions}
    asks.extend(
        _handoff_ask(handoff_id, handoff, None)
        for handoff_id, handoff in handoffs.items()
        if handoff.conversation_id not in asked_about
    )
    asks.extend(await _sign_in_asks(user_id, taken, integration_waits))
    if asks:
        await _send(user_id, asks)
    return len(asks), held


def _unexplained_questions(
    taken: list[WaitDocument], integration_waits: list[WaitDocument]
) -> list[WaitDocument]:
    """Return the taken questions, less the ones a run asked about its own sign-in: the sign-in is that ask."""
    waiters = {(wait.waiter, wait.waiter_id) for wait in integration_waits}
    return [
        wait
        for wait in taken
        if wait.condition is WaitCondition.QUESTION_ANSWERED
        and (wait.waiter, wait.waiter_id) not in waiters
    ]


def _handoff_about(
    question: WaitDocument, handoffs: dict[str, PendingHandoffAsk]
) -> tuple[str, PendingHandoffAsk] | None:
    return next(
        (
            (handoff_id, handoff)
            for handoff_id, handoff in handoffs.items()
            if handoff.conversation_id == question.subject_id
        ),
        None,
    )


async def _sign_in_asks(
    user_id: str, taken: list[WaitDocument], told_before: list[WaitDocument]
) -> list[_Ask]:
    """Return one ask for each integration that reads signed out and was not told already, however many runs hit it."""
    taken_ids = {wait.id for wait in taken}
    told = {wait.subject_id for wait in told_before if wait.id not in taken_ids}
    by_integration: dict[str, list[WaitDocument]] = {}
    for wait in taken:
        if wait.condition is WaitCondition.INTEGRATION_CONNECTED and wait.subject_id not in told:
            by_integration.setdefault(wait.subject_id, []).append(wait)
    return [
        _sign_in_ask(waits)
        for integration_id, waits in by_integration.items()
        if await user_integration_repository.is_expired(user_id, integration_id)
    ]


async def _send(user_id: str, asks: list[_Ask]) -> None:
    target = await resolve_proactive_target(user_id)
    chat = target if isinstance(target, ChatChannel) else None
    waits = [wait for ask in asks for wait in ask.waits]
    if chat is not None:
        for wait in waits:
            if wait.condition is WaitCondition.QUESTION_ANSWERED:
                await wait_repository.address(
                    wait.id, reply_to=bot_chat_address(chat.source, user_id)
                )
    ids = sorted([*(wait.id for wait in waits), *(id_ for ask in asks for id_ in ask.handoff_ids)])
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
    await clear_handoff_asks(user_id, [id_ for ask in asks for id_ in ask.handoff_ids])
    log.info("hil.ask_batch_sent", user_id=user_id, asks=len(asks))
