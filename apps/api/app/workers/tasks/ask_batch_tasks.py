"""Tell a user everything GAIA's own work is waiting on them for, as one message.

A question, a browser step or a signed-out integration (its status reads expired) from a
todo's or a workflow's run is queued when it is made (hil/notify.py). Once ASK_BATCH_WINDOW
has passed, this job takes what is queued and sends it: each ask's own text, as the run
wrote it, under one short heading. A question needs no link where a reply in the user's chat
app answers it; a browser step, a sign-in, or a question with no chat to reply in carries the
link to go to. A question of a todo or workflow that reports in the brief is held for the
brief instead. A sign-in and the question the run asked about it are one item, and an
integration signed out is one item however many runs hit it.

The job keeps what it took until the message went out and was recorded, and retries a failed
send on the channels that failed; a send that went out is never sent again.
"""

from dataclasses import dataclass

from arq import Retry

from app.config.settings import settings
from app.constants.briefing import BriefItemSource
from app.constants.notifications import (
    ASK_BATCH_MAX_TRIES,
    ASK_BATCH_RETRY_DELAY,
    ASK_BATCH_STATE_KEY_PREFIX,
    ASK_BATCH_STATE_TTL_SECONDS,
    ASK_CHAT_LINK_LABEL,
    ASK_SIGN_IN_LINE,
    ASK_SIGN_IN_LINK_LABEL,
    ASKS_HEADING_MANY,
    ASKS_HEADING_ONE,
    NotificationChannel,
    ProactiveMessageClass,
)
from app.constants.waits import AskAnnouncement, WaitCondition, WaiterKind
from app.constants.workflows import WorkflowDelivery
from app.db.redis import redis_cache
from app.db.repositories.todos import todo_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.repositories.waits import wait_repository
from app.db.repositories.workflows import workflow_repository
from app.db.unit_of_work import unit_of_work
from app.models.notification.notification_models import (
    ActionConfig,
    ActionType,
    ChannelConfig,
    NotificationAction,
    NotificationContent,
    NotificationRecord,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationStatus,
    RedirectConfig,
    notification_id,
)
from app.models.wait_models import WaitDocument
from app.services.briefing.held import HeldSource, brief_carries_today, hold_for_brief
from app.services.browser.store import load_record
from app.services.delivery.chat_channel import (
    ChatChannel,
    bot_chat_address,
    resolve_proactive_target,
)
from app.services.hil.notify import (
    PendingHandoffAsk,
    clear_ask_batch_mark,
    clear_handoff_asks,
    pending_handoff_asks,
)
from app.services.notification_service import notification_service
from app.utils.artifact_utils import FILE_LINKS
from app.utils.integration_links import integration_connect_path
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


class AskBatchUndeliveredError(RuntimeError):
    """A channel the ask message was sent to failed, so it is sent again on that channel."""


@dataclass(frozen=True, slots=True)
class _Owner:
    """The todo or workflow whose run asked: its name, and where its results go."""

    title: str
    delivery: WorkflowDelivery


@dataclass(frozen=True, slots=True)
class _Link:
    """A page the user has to go to: its label and where it opens."""

    label: str
    url: str

    @property
    def markdown(self) -> str:
        return f"[{self.label}]({self.url})"


@dataclass(frozen=True, slots=True)
class _Ask:
    """One item of the message: what the run asked, the page to go to if any, and the waits and browser steps it stands for."""

    text: str
    link: _Link | None
    waits: tuple[WaitDocument, ...]
    handoff_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Plan:
    """What a batch does: the asks to send, the questions the brief carries, and whether a chat can reply."""

    asks: list[_Ask]
    held: list[tuple[HeldSource, str]]
    chat: ChatChannel | None

    @property
    def handoff_ids(self) -> list[str]:
        return [id_ for ask in self.asks for id_ in ask.handoff_ids]


async def _owner_of(wait: WaitDocument) -> _Owner | None:
    if wait.waiter is WaiterKind.TODO:
        todo = await todo_repository.get(wait.waiter_id, user_id=wait.user_id)
        return None if todo is None else _Owner(todo.title, todo.delivery)
    if wait.waiter is WaiterKind.WORKFLOW:
        workflow = await workflow_repository.get_for_user(wait.waiter_id, wait.user_id)
        return None if workflow is None else _Owner(workflow.title, workflow.delivery)
    return None


def _question_ask(wait: WaitDocument, *, chat_replies: bool) -> _Ask:
    """Return a question: with no link where a reply in the chat app answers it, else the chat it was asked in."""
    link = (
        None
        if chat_replies
        else _Link(ASK_CHAT_LINK_LABEL, FILE_LINKS.conversation_page(wait.subject_id))
    )
    return _Ask(wait.subject_name, link, (wait,), ())


def _handoff_ask(
    handoff_id: str, handoff: PendingHandoffAsk, question: WaitDocument | None
) -> _Ask:
    link = _Link(handoff.link_label, handoff.link_url)
    return _Ask(handoff.text, link, (question,) if question else (), (handoff_id,))


def _sign_in_ask(waits: list[WaitDocument]) -> _Ask:
    """One ask for an integration however many runs hit it signed out."""
    first = waits[0]
    url = f"{settings.FRONTEND_URL}{integration_connect_path(first.subject_id)}"
    return _Ask(
        ASK_SIGN_IN_LINE.format(name=first.subject_name),
        _Link(ASK_SIGN_IN_LINK_LABEL, url),
        tuple(waits),
        (),
    )


def _heading(count: int) -> str:
    return ASKS_HEADING_ONE if count == 1 else ASKS_HEADING_MANY.format(count=count)


def _item(number: int | None, ask: _Ask) -> str:
    """Return one item of the message: its text, numbered among several, then the link the user must follow."""
    text = ask.text if number is None else f"{number}. {ask.text}"
    return text if ask.link is None else f"{text}\n{ask.link.markdown}"


def _message(asks: list[_Ask]) -> str:
    numbered = len(asks) > 1
    items = "\n\n".join(
        _item(number if numbered else None, ask) for number, ask in enumerate(asks, start=1)
    )
    return f"{_heading(len(asks))}:\n\n{items}"


def _actions(asks: list[_Ask]) -> list[NotificationAction]:
    """Return a button for each page the asks send the user to, for a notice that has no message to carry links."""
    return [
        NotificationAction(
            type=ActionType.REDIRECT,
            label=ask.link.label,
            config=ActionConfig(redirect=RedirectConfig(url=ask.link.url)),
        )
        for ask in asks
        if ask.link is not None
    ]


async def deliver_ask_batch(ctx: ArqJobContext, user_id: str) -> str:
    """Send the user's queued asks as one message and hold the ones their todo reports in the brief.

    A failed step retries the job with a doubling delay; a batch that never lands lets the
    failure surface and queues what it took again.
    """
    batch_id = ctx["job_id"]
    job_try = ctx.get("job_try", 1)
    await clear_ask_batch_mark(user_id)
    try:
        plan = await _attempt(user_id, batch_id, job_try)
    except Exception as failure:
        log.warning(
            "hil.ask_batch_failed",
            user_id=user_id,
            error_type=type(failure).__name__,
            error=str(failure),
            job_try=job_try,
        )
        if job_try >= ASK_BATCH_MAX_TRIES:
            await wait_repository.release_announcements(user_id, batch_id)
            raise
        raise Retry(defer=ASK_BATCH_RETRY_DELAY * 2 ** (job_try - 1)) from failure
    return f"ask batch {user_id}: sent {len(plan.asks)}, held {len(plan.held)}"


async def _attempt(user_id: str, batch_id: str, job_try: int) -> _Plan:
    """Take the queued asks, send them and record them told; return what was done."""
    taken = await wait_repository.claim_announcements(user_id, batch_id)
    plan = await _plan(user_id, taken)
    await _send(user_id, batch_id, job_try, plan)
    await _record_told(user_id, batch_id, plan.held, [wait.id for wait in taken])
    await clear_handoff_asks(user_id, plan.handoff_ids)
    return plan


async def _plan(user_id: str, taken: list[WaitDocument]) -> _Plan:
    """Decide what each taken ask becomes: a line of the message, or an item the brief carries."""
    target = await resolve_proactive_target(user_id)
    chat = target if isinstance(target, ChatChannel) else None
    handoffs = await _still_waiting(user_id, await pending_handoff_asks(user_id))
    integration_waits = await wait_repository.find_open(
        user_id, WaitCondition.INTEGRATION_CONNECTED
    )
    sign_ins, covered = await _sign_in_asks(user_id, taken, integration_waits)
    questions = [
        wait
        for wait in taken
        if wait.condition is WaitCondition.QUESTION_ANSWERED
        and (wait.waiter, wait.waiter_id) not in covered
    ]
    owners = {wait.id: await _owner_of(wait) for wait in questions}
    reports_in_brief = any(
        owner and owner.delivery is WorkflowDelivery.BRIEF for owner in owners.values()
    ) and await brief_carries_today(user_id)
    asks: list[_Ask] = []
    held: list[tuple[HeldSource, str]] = []
    for wait in questions:
        handoff = _handoff_about(wait, handoffs)
        ask = (
            _handoff_ask(*handoff, wait)
            if handoff
            else _question_ask(wait, chat_replies=chat is not None)
        )
        owner = owners[wait.id]
        # A browser step lapses within minutes: it never waits for the brief.
        if (
            reports_in_brief
            and owner
            and owner.delivery is WorkflowDelivery.BRIEF
            and not ask.handoff_ids
        ):
            held.append(
                (
                    HeldSource(
                        BriefItemSource.ASK,
                        wait.waiter_id,
                        owner.title,
                        wait.subject_id,
                        ask_wait_id=wait.id,
                        asked_by=wait.waiter,
                    ),
                    ask.text,
                )
            )
        else:
            asks.append(ask)
    asked_about = {wait.subject_id for wait in questions}
    asks.extend(
        _handoff_ask(handoff_id, handoff, None)
        for handoff_id, handoff in handoffs.items()
        if handoff.conversation_id not in asked_about
    )
    asks.extend(sign_ins)
    return _Plan(asks, held, chat)


@unit_of_work
async def _record_told(
    user_id: str,
    batch_id: str,
    held: list[tuple[HeldSource, str]],
    told_wait_ids: list[str],
) -> None:
    """Hold what reports in the brief and mark every taken ask told, together: a rerun never holds one twice."""
    for source, text in held:
        await hold_for_brief(user_id, source, [text])
    await wait_repository.mark_announced(told_wait_ids, batch_id)


async def _still_waiting(
    user_id: str, handoffs: dict[str, PendingHandoffAsk]
) -> dict[str, PendingHandoffAsk]:
    """Return the queued browser steps the user still has to take; drop the ones they finished or stopped."""
    waiting: dict[str, PendingHandoffAsk] = {}
    finished: list[str] = []
    for handoff_id, handoff in handoffs.items():
        record = await load_record(handoff.conversation_id)
        if record and record.handoff and record.handoff.handoff_id == handoff_id:
            waiting[handoff_id] = handoff
        else:
            finished.append(handoff_id)
    await clear_handoff_asks(user_id, finished)
    return waiting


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
    user_id: str, taken: list[WaitDocument], integration_waits: list[WaitDocument]
) -> tuple[list[_Ask], set[tuple[WaiterKind, str]]]:
    """Return one ask for each integration newly signed out, and the waiters whose sign-in is told.

    An integration already told and still signed out is not told again, but its waiters' questions
    about it are still covered. One that does not read signed out covers nothing.
    """
    taken_ids = {wait.id for wait in taken}
    told = {
        wait.subject_id
        for wait in integration_waits
        if wait.announcement is AskAnnouncement.SENT and wait.id not in taken_ids
    }
    fresh: dict[str, list[WaitDocument]] = {}
    for wait in taken:
        if wait.condition is WaitCondition.INTEGRATION_CONNECTED and wait.subject_id not in told:
            fresh.setdefault(wait.subject_id, []).append(wait)
    signed_out = {
        integration_id
        for integration_id in {*told, *fresh}
        if await user_integration_repository.is_expired(user_id, integration_id)
    }
    covered = {
        (wait.waiter, wait.waiter_id) for wait in integration_waits if wait.subject_id in signed_out
    }
    return [_sign_in_ask(waits) for key, waits in fresh.items() if key in signed_out], covered


def _failed_channels(record: NotificationRecord) -> list[str]:
    return [
        str(channel.channel_type)
        for channel in record.channels
        if channel.status is NotificationStatus.FAILED and not channel.skipped
    ]


def _state_key(kind: str, batch_id: str) -> str:
    return f"{ASK_BATCH_STATE_KEY_PREFIX}{kind}:{batch_id}"


async def _send(user_id: str, batch_id: str, job_try: int, plan: _Plan) -> None:
    """Send the message once: a try after one that went out sends nothing, and one after a failure sends to the channels that failed."""
    if not plan.asks or await redis_cache.client.exists(_state_key("sent", batch_id)):
        return
    chat = plan.chat
    if chat is not None:
        for wait in (wait for ask in plan.asks for wait in ask.waits):
            if wait.condition is WaitCondition.QUESTION_ANSWERED:
                await wait_repository.address(
                    wait.id, reply_to=bot_chat_address(chat.source, user_id)
                )
    failed_before = {
        str(channel)
        for channel in await redis_cache.client.smembers(_state_key("failed", batch_id))
    }
    channels = [
        ChannelConfig(channel_type=channel)
        for channel in (
            NotificationChannel.INAPP,
            *([NotificationChannel(chat.source.value)] if chat else []),
        )
        if not failed_before or str(channel) in failed_before
    ]
    notified = await notification_service.notify(
        NotificationRequest(
            id=notification_id(user_id, "ask_batch", batch_id, str(job_try)),
            user_id=user_id,
            source=NotificationSourceEnum.BACKGROUND_JOB,
            channels=channels,
            content=NotificationContent(
                title=_heading(len(plan.asks)),
                body="\n".join(ask.text for ask in plan.asks),
                actions=_actions(plan.asks),
            ),
            message=_message(plan.asks),
            # A browser step lapses within minutes: quiet hours must not hold it.
            message_class=(
                ProactiveMessageClass.EXPIRING
                if plan.handoff_ids
                else ProactiveMessageClass.ROUTINE
            ),
        )
    )
    if failed := _failed_channels(notified.record):
        await redis_cache.client.sadd(_state_key("failed", batch_id), *failed)
        await redis_cache.client.expire(_state_key("failed", batch_id), ASK_BATCH_STATE_TTL_SECONDS)
        raise AskBatchUndeliveredError(
            f"{', '.join(failed)} failed to deliver {len(plan.asks)} asks"
        )
    await redis_cache.client.set(_state_key("sent", batch_id), "1", ex=ASK_BATCH_STATE_TTL_SECONDS)
    log.info("hil.ask_batch_sent", user_id=user_id, asks=len(plan.asks))
