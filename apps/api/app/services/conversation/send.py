"""A user message entering a conversation on the step: open the conversation, append the message, return at once.

The reply is the step's, started by the append's kick; the instant reaction is the append's
StartAck effect, decided in the background. Neither delays the accept.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import uuid4

from app.config.rate_limits import PRIMARY_METERED_FEATURE
from app.constants.chat import ConversationSource, TemporaryChat
from app.db.repositories.conversations import conversation_repository
from app.decorators import enforce_turn_limits
from app.models.bot_models import BotChatRequest
from app.models.chat_models import ConversationModel
from app.models.conversation_log_models import BargeIn, UserMessage
from app.models.conversation_send_models import (
    BargeInAccepted,
    BargeInRequest,
    BotMessageAccepted,
    MessageAccepted,
    RetryMessageRequest,
    SendMessageRequest,
)
from app.models.message_models import FileData
from app.models.user_models import AuthenticatedUser
from app.services.analytics_service import capture
from app.services.bot_service import BotService
from app.services.bot_token_service import create_bot_session_token
from app.services.connectors.chat_connect import take_login_reply
from app.services.conversation.bot_followers import follow_start
from app.services.conversation.log import accept
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.temporary import refuse_unless_open
from app.services.conversation.title import title_conversation
from app.services.conversation.turn_prep import start_turn_prep
from app.services.conversation.work_artifacts import adopt_existing_artifacts
from app.services.conversation_service import create_conversation_service
from app.services.files import FileService
from app.services.latency_metrics import observe_turn_steps
from app.services.turn_timings import (
    TurnPhase,
    TurnStep,
    close_ingress,
    render_reports,
    turn_step,
)
from app.utils.background_tasks import IfCut, spawn_background_task
from app.utils.errors import (
    ConversationAlreadyExistsError,
    ConversationEntryNotFoundError,
    ConversationNotFoundError,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.chat import ChatMessageSubmitted
from shared.py.analytics.context import bound_analytics_context
from shared.py.wide_events import log

_TITLE_TASK_NAME = "conversation-title"


@dataclass(frozen=True)
class Sent:
    """An accepted send, the message it logged, and whether it was a resend of one already accepted."""

    accepted: MessageAccepted
    message: UserMessage
    duplicate: bool


async def open_conversation(
    conversation_id: str,
    user: AuthenticatedUser,
    source: ConversationSource,
    connected_app_grant_id: str | None = None,
    temporary: TemporaryChat | None = None,
) -> bool:
    """Create the conversation the accept found missing; True when this call created it, False when a concurrent first send did."""
    try:
        # The id came from the caller, so the session dir may already hold files from a
        # document that was deleted: seed the registry from disk before carding anything.
        await create_conversation_service(
            ConversationModel(conversation_id=conversation_id, source=source),
            user,
            artifacts_unseeded=True,
            connected_app_grant_id=connected_app_grant_id,
            temporary=temporary,
        )
    except ConversationAlreadyExistsError:
        return False
    await adopt_existing_artifacts(user.user_id, conversation_id)
    return True


def _posthog_session_id() -> str | None:
    context = bound_analytics_context()
    session: str | None = context.posthog_session_id if context else None
    return session


async def send_message(
    conversation_id: str,
    user: AuthenticatedUser,
    body: SendMessageRequest,
    surface: ConversationSource,
    *,
    platform_message_id: str | None = None,
) -> Sent:
    """Append the user's message to the conversation and return its seq; a resend returns the first seq."""
    files: list[FileData] = []
    if body.file_ids:
        files = await FileService.get_uploads(body.file_ids, user.user_id, conversation_id)
    reply_to_message = body.reply_to_message
    message = UserMessage(
        id=body.message_id,
        text=body.text,
        # A spoken turn is read aloud, so it answers on the voice surface, not the app it came through.
        surface=ConversationSource.VOICE if body.voice else surface,
        platform_message_id=platform_message_id,
        reply_to=body.reply_to or (reply_to_message.id if reply_to_message else None),
        file_ids=tuple(body.file_ids),
        files=tuple(files),
        selected_tool=body.selected_tool,
        tool_category=body.tool_category,
        selected_workflow=body.selected_workflow,
        selected_calendar_event=body.selected_calendar_event,
        reply_to_message=reply_to_message,
        posthog_session_id=_posthog_session_id(),
    )
    return await _accept_message(conversation_id, user, message, file_ids=body.file_ids)


async def _accept_message(
    conversation_id: str,
    user: AuthenticatedUser,
    message: UserMessage,
    *,
    file_ids: Sequence[str] = (),
) -> Sent:
    async def attach_uploads() -> None:
        # In the entry's transaction: the upload names the conversation the append just proved.
        await FileService.attach_uploads(file_ids, user.user_id, conversation_id)

    with turn_step(TurnStep.ACCEPT):
        accepted = await accept(
            runtime_ports(),
            conversation_id,
            user.user_id,
            message,
            alongside=attach_uploads if file_ids else None,
        )
    _report_ingress(message.surface)
    seq = accepted.appended.logged.seq
    if accepted.kick_failed:
        # The message is durable and unsettled, so the sweeper starts its step.
        log.error(
            "conversation step kick failed after accept; the sweeper will advance it",
            conversation_id=conversation_id,
            seq=seq,
        )
    duplicate = accepted.appended.duplicate
    log.set_ns("conversation", seq=seq, duplicate=duplicate)
    return Sent(
        accepted=MessageAccepted(conversation_id=conversation_id, message_id=message.id, seq=seq),
        message=message,
        duplicate=duplicate,
    )


def _report_ingress(surface: ConversationSource) -> None:
    """Report where the request's ingress went, now that its message is in the log."""
    ingress = close_ingress()
    if ingress is None:
        return
    reports = {TurnPhase.INGRESS: ingress}
    log.set(latency={"steps": render_reports(reports)})
    observe_turn_steps(reports, source=surface.value)


async def charge_turn(user_id: str) -> None:
    """Charge one chat turn to the user's message quota and the day's cost budget; refused, nothing starts."""
    with turn_step(TurnStep.CHARGE):
        await enforce_turn_limits(user_id, PRIMARY_METERED_FEATURE)


async def submit_message(
    conversation_id: str,
    user: AuthenticatedUser,
    body: SendMessageRequest,
    surface: ConversationSource,
    *,
    connected_app_grant_id: str | None = None,
) -> MessageAccepted:
    """Charge the turn, open the conversation on the step, accept the message and count it.

    connected_app_grant_id names the outside app whose message this is; a conversation it opens is that app's.
    """
    opens = body.temporary.opens if body.temporary else None
    if body.temporary:
        await refuse_unless_open(conversation_id, user.user_id, opens)
    await charge_turn(user.user_id)
    # Only once admitted: prep spends provider calls, and overlaps the accept below.
    start_turn_prep(body.text)
    # The accept's own head read is the existence check, so only a first send creates.
    try:
        sent = await send_message(conversation_id, user, body, surface)
    except ConversationNotFoundError:
        created = await open_conversation(
            conversation_id, user, surface, connected_app_grant_id, opens
        )
        sent = await send_message(conversation_id, user, body, surface)
    else:
        created = False
    if sent.duplicate:
        return sent.accepted
    # A title would repeat what was said.
    if created and opens is None:
        spawn_background_task(
            title_conversation(conversation_id, user, sent.message),
            name=_TITLE_TASK_NAME,
            if_cut=IfCut.LOST,
        )
    capture(
        UserId(user.user_id),
        ChatMessageSubmitted(
            source=sent.message.surface.value,
            has_files=bool(body.file_ids),
            stream_id=sent.accepted.message_id,
            is_retry=False,
            is_new_conversation=created,
            file_count=len(body.file_ids),
            is_reply=body.reply_to is not None,
        ),
    )
    return sent.accepted


async def submit_retry(
    conversation_id: str,
    user: AuthenticatedUser,
    body: RetryMessageRequest,
    surface: ConversationSource,
) -> MessageAccepted:
    """Log the target message again as a retry of it, so the step answers it anew and the screen keeps its one bubble."""
    await charge_turn(user.user_id)
    target = await conversation_repository.find_user_message(
        user.user_id, conversation_id, body.target
    )
    if target is None:
        raise ConversationEntryNotFoundError(
            message=f"no user message {body.target} in conversation {conversation_id}",
            meta={"conversation_id": conversation_id, "entry_id": body.target},
        )
    # Only once admitted: prep spends provider calls, and overlaps the accept below.
    start_turn_prep(target.text)
    retry = target.model_copy(
        update={
            "id": body.message_id,
            "surface": surface,
            "platform_message_id": None,
            "retry_of": target.retry_of or target.id,
            "posthog_session_id": _posthog_session_id(),
        }
    )
    sent = await _accept_message(conversation_id, user, retry)
    if not sent.duplicate:
        capture(
            UserId(user.user_id),
            ChatMessageSubmitted(
                source=surface.value,
                has_files=bool(retry.file_ids),
                stream_id=sent.accepted.message_id,
                is_retry=True,
                is_new_conversation=False,
                file_count=len(retry.file_ids),
                is_reply=retry.reply_to is not None,
            ),
        )
    return sent.accepted


async def submit_bot_message(body: BotChatRequest, user: AuthenticatedUser) -> BotMessageAccepted:
    """Accept a bot user's message into their session's conversation, which keeps its history."""
    platform, user_id = body.platform, user.user_id
    with turn_step(TurnStep.SESSION):
        conversation_id = await BotService.get_or_create_session(
            platform, body.platform_user_id, body.channel_id, user, is_dm=body.is_dm
        )
    message_id = (
        f"{platform}:{body.platform_message_id}" if body.platform_message_id else uuid4().hex
    )
    # A code pasted for a waiting sign-in goes to that sign-in: never logged as a message, never the model.
    told = None if body.file_ids else await take_login_reply(conversation_id, user_id, body.message)
    if told is not None:
        reply = MessageAccepted(conversation_id=conversation_id, message_id=message_id, seq=told)
        return await _bot_accepted(body, user_id, reply)
    await charge_turn(user_id)
    # Only once admitted: prep spends provider calls, and overlaps the accept below.
    start_turn_prep(body.message)
    sent = await send_message(
        conversation_id,
        user,
        SendMessageRequest(message_id=message_id, text=body.message, file_ids=body.file_ids or []),
        ConversationSource(platform),
        platform_message_id=body.platform_message_id,
    )
    if not sent.duplicate:
        capture(
            UserId(user_id),
            ChatMessageSubmitted(
                source=platform,
                has_files=bool(body.file_ids or body.file_data),
                stream_id=message_id,
                # Bots have no retry action: a resend is a new message.
                is_retry=False,
            ),
        )
    return await _bot_accepted(body, user_id, sent.accepted)


async def _bot_accepted(
    body: BotChatRequest, user_id: str, accepted: MessageAccepted
) -> BotMessageAccepted:
    """Return what a bot follows an accepted message with: its session token and where the follow starts."""
    token = create_bot_session_token(
        user_id=user_id, platform=body.platform, platform_user_id=body.platform_user_id
    )
    start = await follow_start(accepted.conversation_id, accepted.seq)
    return BotMessageAccepted(
        **accepted.model_dump(),
        session_token=token,
        after_seq=start.delivered_seq,
        partial_reply=start.partial_reply,
        owed_reactions=start.reactions_to_place,
    )


async def submit_barge_in(
    conversation_id: str, user: AuthenticatedUser, body: BargeInRequest
) -> BargeInAccepted:
    """Log that the user spoke over a voice reply; the step cuts the reply to what they heard."""
    barge = BargeIn(
        id=f"{body.reply_id}:barge", reply_id=body.reply_id, heard_through=body.heard_through
    )
    accepted = await accept(runtime_ports(), conversation_id, user.user_id, barge)
    seq = accepted.appended.logged.seq
    log.set_ns("conversation", seq=seq, duplicate=accepted.appended.duplicate)
    return BargeInAccepted(conversation_id=conversation_id, seq=seq)
