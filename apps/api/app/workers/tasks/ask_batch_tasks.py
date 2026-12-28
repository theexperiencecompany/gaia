"""Tell a user everything GAIA's own work is waiting on them for, as one message GAIA writes.

A question, a browser step or a signed-out integration (its status reads expired) from a
todo's or a workflow's run is queued when it is made (hil/notify.py), and this job runs at
once: it takes what is queued and hands it to tell_user as the facts of one Tell:
GAIA writes the message, and the pages the user must go to (a browser step, a sign-in) ride
as buttons. A question a reply in the chat app answers carries no link. A question of a todo
or workflow that reports in the brief is held for the brief instead. A sign-in and the
question the run asked about it are one item, and an integration signed out is one item
however many runs hit it.

The Tell is keyed by the asks it carries, so a retry, or a later batch taking the same asks,
hands over the same one. A batch whose handover went through but whose recording failed keeps
its claim: releasing it would tell the user the same asks again.
"""

from dataclasses import dataclass
import hashlib

from arq import Retry

from app.constants.briefing import BriefItemSource
from app.constants.browser import HandoffMode
from app.constants.notifications import (
    ASK_BATCH_MAX_TRIES,
    ASK_BATCH_RETRY_DELAY,
    LinkPurpose,
    NotificationChannel,
    NotificationKind,
    ProactiveMessageClass,
)
from app.constants.timeline import Why
from app.constants.waits import AskAnnouncement, WaitCondition, WaiterKind
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.repositories.waits import wait_repository
from app.db.repositories.workflows import workflow_repository
from app.db.unit_of_work import unit_of_work
from app.models.notification.details_models import (
    AsksNotification,
    BrowserStepNotification,
    NotificationDetails,
    QuestionNotification,
)
from app.models.notification.notification_models import (
    ChannelConfig,
    NotificationSourceEnum,
    notification_id,
)
from app.models.tell_models import (
    AccountSignedOut,
    AskedWhere,
    QuestionAsk,
    Tell,
    TellFact,
    TellLink,
)
from app.models.timeline_models import Outcome, done, nothing
from app.models.wait_models import WaitDocument
from app.services.briefing.held import HeldSource, brief_carries_today, hold_for_brief
from app.services.browser.store import load_record
from app.services.conversation.tell_queue import tell_user
from app.services.delivery.chat_channel import (
    ChatChannel,
    ProactiveTarget,
    bot_chat_address,
    resolve_proactive_target,
)
from app.services.hil.notify import (
    PendingHandoffAsk,
    clear_ask_batch_mark,
    finish_handoff_asks,
    release_handoff_asks,
    take_handoff_asks,
)
from app.utils.artifact_utils import FILE_LINKS
from app.utils.integration_links import integration_connect_path
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


@dataclass(frozen=True, slots=True)
class _Owner:
    """The todo or workflow whose run asked: its name, and where its results go."""

    title: str
    delivery: WorkflowDelivery


@dataclass(frozen=True, slots=True)
class _Ask:
    """One fact of the message, the page the user must go to for it if any, and the waits and browser steps it stands for."""

    fact: TellFact
    link: TellLink | None
    waits: tuple[WaitDocument, ...]
    handoff_ids: tuple[str, ...]
    #: The chat the ask comes from, whose recent turns the writer reads; None when its run has none.
    conversation_id: str | None


@dataclass(frozen=True, slots=True)
class _Plan:
    """What a batch does: the asks to tell, the questions the brief carries, and where the user is reached."""

    asks: list[_Ask]
    held: list[tuple[HeldSource, str]]
    place: ProactiveTarget
    #: Connection waits that needed no telling because the integration is connected.
    skipped: list[str]


class _HandoverUnrecorded(RuntimeError):
    """The Tell was handed over but the asks could not be recorded told."""


async def _owner_of(wait: WaitDocument) -> _Owner | None:
    if wait.waiter is WaiterKind.TODO:
        todo = await todo_repository.get(wait.waiter_id, user_id=wait.user_id)
        return None if todo is None else _Owner(todo.title, todo.delivery)
    if wait.waiter is WaiterKind.WORKFLOW:
        workflow = await workflow_repository.get_for_user(wait.waiter_id, wait.user_id)
        return None if workflow is None else _Owner(workflow.title, workflow.delivery)
    return None


def _question_ask(wait: WaitDocument, *, chat_replies: bool) -> _Ask:
    """Return a question, answered by a reply when a chat app reaches the user, else in GAIA, which a push opens."""
    fact = QuestionAsk(
        question=wait.subject_name,
        answered=AskedWhere.REPLY_HERE if chat_replies else AskedWhere.IN_GAIA,
    )
    link = (
        None
        if chat_replies
        else TellLink(
            purpose=LinkPurpose.OPEN_CHAT, url=FILE_LINKS.conversation_page(wait.subject_id)
        )
    )
    return _Ask(fact, link, (wait,), (), wait.subject_id)


def _handoff_ask(
    handoff_id: str,
    handoff: PendingHandoffAsk,
    question: WaitDocument | None,
    *,
    reply_answers: bool = False,
) -> _Ask:
    """Return a browser step with the question its run ended on; reply_answers says a reply in the chat app answers that question."""
    ask = handoff.ask
    if reply_answers and ask.mode is HandoffMode.REPLY:
        ask = ask.model_copy(update={"answered": AskedWhere.REPLY_HERE})
    return _Ask(
        ask,
        handoff.link,
        (question,) if question else (),
        (handoff_id,),
        handoff.conversation_id,
    )


async def _chat_of_waiter(wait: WaitDocument) -> str | None:
    """Return the chat the waiting run executes in; None when it has not made one."""
    match wait.waiter:
        case WaiterKind.TODO:
            return await conversation_repository.find_todo_conversation_id(
                wait.user_id, wait.waiter_id
            )
        case WaiterKind.WORKFLOW:
            return await conversation_repository.find_workflow_conversation_id(
                wait.user_id, wait.waiter_id
            )
        case WaiterKind.CHAT:
            return wait.waiter_id


async def _sign_in_ask(waits: list[WaitDocument]) -> _Ask:
    """One ask for an integration however many runs hit it signed out."""
    first = waits[0]
    link = TellLink(
        purpose=LinkPurpose.RECONNECT,
        url=integration_connect_path(first.subject_id),
        name=first.subject_name,
    )
    return _Ask(
        AccountSignedOut(integration=first.subject_name),
        link,
        tuple(waits),
        (),
        await _chat_of_waiter(first),
    )


async def deliver_ask_batch(ctx: ArqJobContext, user_id: str) -> Outcome:
    """Tell the user's queued asks as one message GAIA writes, and hold the ones their todo reports in the brief.

    A failed step retries the job with a doubling delay; a batch that never lands lets the
    failure surface and queues what it took again.
    """
    batch_id = ctx["job_id"]
    job_try = ctx.get("job_try", 1)
    await clear_ask_batch_mark(user_id)
    try:
        plan = await _attempt(user_id, batch_id)
    except Exception as failure:
        log.warning(
            "hil.ask_batch_failed",
            user_id=user_id,
            error_type=type(failure).__name__,
            error=str(failure),
            job_try=job_try,
        )
        if job_try >= ASK_BATCH_MAX_TRIES:
            if not isinstance(failure, _HandoverUnrecorded):
                await wait_repository.release_announcements(user_id, batch_id)
                await release_handoff_asks(user_id, batch_id)
            raise
        raise Retry(defer=ASK_BATCH_RETRY_DELAY * 2 ** (job_try - 1)) from failure
    if not plan.asks and not plan.held:
        return nothing(Why.NOTHING_NEW)
    return done(told=len(plan.asks), held_for_brief=len(plan.held))


async def _attempt(user_id: str, batch_id: str) -> _Plan:
    """Take the queued asks, hand them to tell_user and record them told; return what was done."""
    taken, plan = await _claim_and_plan(user_id, batch_id)
    await _hand_over(user_id, plan)
    try:
        await _record_told(user_id, batch_id, plan, taken)
    except Exception as failure:
        raise _HandoverUnrecorded(str(failure)) from failure
    await finish_handoff_asks(user_id, batch_id)
    return plan


async def _hand_over(user_id: str, plan: _Plan) -> None:
    """Hand the asks to tell_user: a browser step with its question as one Tell, the rest as another; nothing when every ask went to the brief."""
    for asks in _deliveries(plan.asks):
        await tell_user(_tell(user_id, plan.place, asks))


def _deliveries(asks: list[_Ask]) -> list[list[_Ask]]:
    """Split the asks into what lapses within minutes (browser steps) and what does not, so quiet hours exempt only the first."""
    lapsing = [ask for ask in asks if ask.handoff_ids]
    steady = [ask for ask in asks if not ask.handoff_ids]
    return [group for group in (lapsing, steady) if group]


def _tell(user_id: str, place: ProactiveTarget, asks: list[_Ask]) -> Tell:
    """Build one Tell: every ask as a fact, in order, and the pages the user must go to."""
    channels = dict.fromkeys((NotificationChannel.INAPP, place.channel))
    return Tell(
        id=notification_id(user_id, "ask_batch", _asks_key(asks)),
        user_id=user_id,
        conversation_id=_conversation_of(asks),
        facts=tuple(ask.fact for ask in asks),
        # A phone's tap opens the first: the live browser, when there is one.
        links=tuple(
            ask.link
            for ask in sorted(asks, key=lambda ask: not _opens_browser(ask))
            if ask.link is not None
        ),
        source=NotificationSourceEnum.BACKGROUND_JOB,
        channels=tuple(ChannelConfig(channel_type=channel) for channel in channels),
        details=_details_of(asks),
        # A browser step lapses within minutes: quiet hours must not hold it.
        message_class=(
            ProactiveMessageClass.EXPIRING
            if any(ask.handoff_ids for ask in asks)
            else ProactiveMessageClass.ROUTINE
        ),
    )


def _opens_browser(ask: _Ask) -> bool:
    return ask.link is not None and ask.link.purpose is LinkPurpose.LIVE_BROWSER


def _details_of(asks: list[_Ask]) -> NotificationDetails:
    """Say what the message is about: a live browser, the one question it asks, else several asks.

    A browser step with no live browser is a question: the user answers it in its chat.
    """
    conversation_id = _conversation_of(asks)
    if any(_opens_browser(ask) for ask in asks):
        return BrowserStepNotification(
            kind=NotificationKind.BROWSER_STEP, conversation_id=conversation_id
        )
    if len(asks) == 1 and (isinstance(asks[0].fact, QuestionAsk) or asks[0].handoff_ids):
        return QuestionNotification(kind=NotificationKind.QUESTION, conversation_id=conversation_id)
    return AsksNotification(kind=NotificationKind.ASKS)


def _asks_key(asks: list[_Ask]) -> str:
    """Key the Tell by the asks it carries, so the same asks are never handed over as two messages."""
    ids = sorted(
        [wait.id for ask in asks for wait in ask.waits]
        + [id_ for ask in asks for id_ in ask.handoff_ids]
    )
    return hashlib.sha256("\n".join(ids).encode()).hexdigest()


def _conversation_of(asks: list[_Ask]) -> str | None:
    """Return the conversation the writer reads for context: the first ask that came from one; None when none did."""
    return next((ask.conversation_id for ask in asks if ask.conversation_id is not None), None)


async def _plan(
    user_id: str, taken: list[WaitDocument], handoffs: dict[str, PendingHandoffAsk]
) -> _Plan:
    """Decide what each taken ask becomes: a fact of the message, or an item the brief carries."""
    target = await resolve_proactive_target(user_id)
    chat = target if isinstance(target, ChatChannel) else None
    integration_waits = await wait_repository.find_open(
        user_id, WaitCondition.INTEGRATION_CONNECTED
    )
    sign_ins, signed_out, skipped = await _sign_in_asks(user_id, taken, integration_waits)
    questions = [
        wait
        for wait in taken
        if wait.condition is WaitCondition.QUESTION_ANSWERED
        and wait.connects_integration not in signed_out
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
            _handoff_ask(*handoff, wait, reply_answers=chat is not None)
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
                    wait.subject_name,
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
    return _Plan(asks, held, target, skipped)


@unit_of_work
async def _claim_and_plan(user_id: str, batch_id: str) -> tuple[list[WaitDocument], _Plan]:
    """Claim the queued asks, decide what each becomes and address the questions told in a chat app to it, in one commit.

    The addresses land before the message goes, so a reply sent the moment it arrives finds its
    question. The browser steps stay under this batch's lease until it ends, so a retry finds the same ones.
    """
    taken = await wait_repository.claim_announcements(user_id, batch_id)
    handoffs = await take_handoff_asks(user_id, batch_id)
    plan = await _plan(user_id, taken, await _still_waiting(handoffs))
    if isinstance(plan.place, ChatChannel):
        for wait in (wait for ask in plan.asks for wait in ask.waits):
            if wait.condition is WaitCondition.QUESTION_ANSWERED:
                await wait_repository.address(
                    wait.id, reply_to=bot_chat_address(plan.place.source, user_id)
                )
    return taken, plan


@unit_of_work
async def _record_told(user_id: str, batch_id: str, plan: _Plan, taken: list[WaitDocument]) -> None:
    """Hold what reports in the brief and mark every taken ask told, together."""
    for source, text in plan.held:
        await hold_for_brief(user_id, source, [text])
    skipped = set(plan.skipped)
    await wait_repository.mark_announced(
        [wait.id for wait in taken if wait.id not in skipped], batch_id
    )
    if plan.skipped:
        await wait_repository.mark_announced(plan.skipped, batch_id, AskAnnouncement.SKIPPED)


async def _still_waiting(
    handoffs: dict[str, PendingHandoffAsk],
) -> dict[str, PendingHandoffAsk]:
    """Return the taken browser steps the user still has to take; drop the ones they finished or stopped."""
    waiting: dict[str, PendingHandoffAsk] = {}
    for handoff_id, handoff in handoffs.items():
        record = await load_record(handoff.conversation_id)
        if record and record.handoff and record.handoff.handoff_id == handoff_id:
            waiting[handoff_id] = handoff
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
) -> tuple[list[_Ask], set[str], list[str]]:
    """Return one ask for each integration newly signed out, the integrations whose sign-in is told, and the connection waits skipped.

    A connection wait for an integration that reads connected needs no telling: it is skipped,
    never recorded as a sign-in that was told.
    An integration already told and still signed out is not told again, but the questions that ride
    with it (connects_integration) are still covered. One that does not read signed out covers nothing.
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
    skipped = [
        wait.id
        for wait in taken
        if wait.condition is WaitCondition.INTEGRATION_CONNECTED
        and wait.subject_id not in signed_out
    ]
    sign_ins = [await _sign_in_ask(waits) for key, waits in fresh.items() if key in signed_out]
    return sign_ins, signed_out, skipped
