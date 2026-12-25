"""Deliver a stored brief step by step, recording each step on the brief the moment it succeeds.

The steps are the notification (in-app, plus email when the user set it for this kind), GAIA's
message in the Briefings conversation, and, when pushed to chat, the edition in the user's chat
app. A run that dies mid-delivery leaves the done steps recorded, so the retry sends only what is
left; the step that completes the delivery settles what the run owes, fresh or resumed: the held
results, the draws, the items shown and the reader's briefing state.
"""

from collections.abc import Sequence
from datetime import UTC, datetime

from app.agents.core.background.platform_chat import ProactiveMessage, post_to_platform_chat
from app.constants.briefing import (
    BRIEF_FAILED_NOTICE,
    BRIEF_NOTIFICATION_ACTION_LABEL,
    BRIEF_NOTIFICATION_PRIORITY,
    BriefChannel,
    BriefingKind,
    EditionVariant,
)
from app.constants.email import EmailTopic
from app.constants.notifications import (
    LINK_BUTTON_LABELS,
    BriefNotificationKind,
    DeliveryChannelType,
    NotificationChannel,
    NotificationKind,
    ProactiveMessageClass,
)
from app.db.repositories.briefings import briefing_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.pending_brief_items import pending_brief_items_repository
from app.db.repositories.signal_memory import signal_memory_repository
from app.db.unit_of_work import unit_of_work
from app.models.brief_document_models import BriefDelivery, BriefingModel, DeliveryStep
from app.models.brief_view_models import (
    BriefCard,
    BriefEditionNotification,
    BriefNoteNotification,
    BriefNotificationMetadata,
)
from app.models.chat_models import SystemPurpose
from app.models.conversation_log_models import NoticeLink
from app.models.notification.notification_models import (
    ActionConfig,
    ActionStyle,
    ActionType,
    ChannelConfig,
    NotificationAction,
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
    RedirectConfig,
    notification_id,
)
from app.models.user_models import UserDocument
from app.services.briefing.clock import resolve_clock
from app.services.briefing.conversation import post_brief_message
from app.services.briefing.edition_draws import persist_draws
from app.services.briefing.edition_image import edition_url
from app.services.briefing.lifecycle import already_delivered, settle_brief
from app.services.briefing.message import (
    brief_links,
    brief_message,
    brief_path,
    brief_title,
    email_subject,
    notification_body,
)
from app.services.briefing.view import briefing_card
from app.services.delivery.chat_channel import (
    ChatChannel,
    InApp,
    Phone,
    resolve_proactive_target,
)
from app.services.notification.channel_preferences import wants_email
from app.services.notification_service import notification_service
from app.services.outbound_delivery import OutboundResult
from app.services.tasks.ask_link import ask_link
from app.services.tasks.asks import asks_of
from app.utils.auth_utils import build_user_context
from shared.py.wide_events import log


def _notification_metadata(
    brief: BriefingModel, kind: BriefNotificationKind, card: BriefCard | None
) -> BriefNotificationMetadata:
    """Return what the brief's notification carries: a note its kind, an edition its link and card."""
    if kind is NotificationKind.BRIEFING_NOTE:
        return BriefNoteNotification(kind=kind)
    if brief.link is None or card is None:
        raise ValueError(f"{kind} brief {brief.id} was stored without its link or edition")
    return BriefEditionNotification(kind=kind, brief_url=brief.link, card=card)


def _notification(
    user: UserDocument,
    brief: BriefingModel,
    plan: BriefDelivery,
    card: BriefCard | None,
    channels: Sequence[NotificationChannel],
) -> NotificationRequest:
    """Return the brief's one notification, to send on channels."""
    payload = brief.payload
    return NotificationRequest(
        id=notification_id(user.id, "brief", brief.id),
        user_id=user.id,
        source=NotificationSourceEnum.BACKGROUND_JOB,
        priority=BRIEF_NOTIFICATION_PRIORITY,
        channels=[ChannelConfig(channel_type=c) for c in channels],
        content=NotificationContent(
            title=brief_title(brief.kind, payload),
            email_subject=email_subject(brief.kind, payload),
            body=notification_body(payload),
            actions=[
                NotificationAction(
                    type=ActionType.REDIRECT,
                    label=BRIEF_NOTIFICATION_ACTION_LABEL,
                    style=ActionStyle.PRIMARY,
                    config=ActionConfig(
                        redirect=RedirectConfig(
                            url=brief_path(brief.id),
                            open_in_new_tab=False,
                            close_notification=True,
                        )
                    ),
                )
            ],
        ),
        details=_notification_metadata(brief, plan.notification_kind, card),
    )


async def _notify(
    user: UserDocument, brief: BriefingModel, plan: BriefDelivery, card: BriefCard | None
) -> list[DeliveryChannelType]:
    """Notify in-app and, when pushed to email and wanted, by email; return the channels it reached."""
    by_email = (
        plan.push and BriefChannel.EMAIL in plan.channels and wants_email(user, EmailTopic.BRIEFS)
    )
    channels = [NotificationChannel.INAPP] + ([NotificationChannel.EMAIL] if by_email else [])
    notified = await notification_service.notify(_notification(user, brief, plan, card, channels))
    channels_sent = notified.record.channels
    reached = [c.channel_type for c in channels_sent if c.reached_user]
    if NotificationChannel.EMAIL in channels and NotificationChannel.EMAIL not in reached:
        log.warning(
            "briefing.email_not_sent",
            statuses={c.channel_type: c.status.value for c in channels_sent},
        )
    return reached


async def _what_waits(user_id: str) -> tuple[NoticeLink, ...]:
    """Return the button that opens everything their tasks wait for them on; none when nothing does."""
    if not await asks_of(user_id, datetime.now(UTC)):
        return ()
    link = ask_link(user_id)
    return (NoticeLink(label=LINK_BUTTON_LABELS[link.purpose], url=link.url),)


async def _post_to_chat(user: UserDocument, channel: ChatChannel, brief: BriefingModel) -> bool:
    """Post the edition captioned with GAIA's message into the user's DM, like a text.

    A note has no edition or link and posts as text. A reply there lands with the brief in context.
    """
    payload, edition = brief.payload, brief.edition
    result = await post_to_platform_chat(
        user=build_user_context(user, auth_provider=None),
        channel=channel,
        message=ProactiveMessage(
            notice_id=f"brief:{brief.id}:{channel.source.value}",
            text=brief_message(payload),
            origin=f"{brief.kind} brief",
            links=(*await _what_waits(user.id), *brief_links(payload, brief.link)),
            message_class=ProactiveMessageClass.ROUTINE,
            image_url=await edition_url(
                edition.key,
                EditionVariant.JPG,
                datetime.now(UTC),  # pragma: no mutate — naive now() is the same instant
            )
            if edition is not None
            else None,
        ),
    )
    return result is OutboundResult.PUBLISHED


async def _send_to_place(
    user: UserDocument,
    target: ChatChannel | Phone,
    brief: BriefingModel,
    plan: BriefDelivery,
    card: BriefCard | None,
) -> bool:
    """Send the brief to the one place the user is reached; the Briefings chat already holds it for a phone."""
    match target:
        case ChatChannel():
            return await _post_to_chat(user, target, brief)
        case Phone():
            briefings = await conversation_repository.find_system_conversation(
                user.id, SystemPurpose.BRIEFING
            )
            request = _notification(user, brief, plan, card, [target.channel])
            if briefings is not None:
                request.conversation_id = briefings.conversation_id
            notified = await notification_service.notify(request)
            return any(
                sent.channel_type is target.channel and sent.reached_user
                for sent in notified.record.channels
            )


@unit_of_work
async def _record_steps(
    user_id: str, brief_id: str, steps: list[tuple[DeliveryStep, list[DeliveryChannelType]]]
) -> None:
    """Record delivery steps done since the last slow call, together, before the next one starts."""
    for step, reached in steps:
        await briefing_repository.record_step(user_id, brief_id, step, reached)


@unit_of_work
async def _complete(
    user_id: str,
    brief_id: str,
    plan: BriefDelivery,
    done: list[tuple[DeliveryStep, list[DeliveryChannelType]]],
) -> None:
    """Record the last steps and settle everything the delivered brief consumed, as one transaction."""
    await _record_steps(user_id, brief_id, done)
    if plan.held_ids:
        await pending_brief_items_repository.consume(user_id, plan.held_ids)
    await persist_draws(user_id, plan.draws)
    await signal_memory_repository.mark_shown(user_id, plan.shown, datetime.now(UTC))
    await settle_brief(user_id, plan.settlement)
    await briefing_repository.complete_delivery(user_id, brief_id)


async def deliver_brief(user: UserDocument, brief: BriefingModel) -> list[DeliveryChannelType]:
    """Run every delivery step the stored brief has left, then complete it; return the channels it reached.

    The orchestrator gets only in-app (plus email when wanted), never the chat platform: that
    message is the edition photo, posted through post_to_platform_chat.
    """
    plan = brief.delivery
    if plan is None:
        raise ValueError(f"brief {brief.id} was stored without a delivery plan")
    reached = list(brief.delivered_channels)
    card = await briefing_card(brief) if brief.edition is not None else None
    done: list[tuple[DeliveryStep, list[DeliveryChannelType]]] = []
    if DeliveryStep.NOTIFICATION not in plan.done:
        notified = await _notify(user, brief, plan, card)
        done.append((DeliveryStep.NOTIFICATION, notified))
        reached += notified
    if DeliveryStep.CONVERSATION not in plan.done:
        await _record_steps(user.id, brief.id, done)
        done = []
        await post_brief_message(
            user.id,
            brief.id,
            brief_message(brief.payload),
            card,
            brief_links(brief.payload, link=None),
        )
        done.append((DeliveryStep.CONVERSATION, []))
    if plan.push and BriefChannel.CHAT in plan.channels and DeliveryStep.CHAT not in plan.done:
        await _record_steps(user.id, brief.id, done)
        done = []
        target = await resolve_proactive_target(user.id)
        posted = not isinstance(target, InApp) and await _send_to_place(
            user, target, brief, plan, card
        )
        if isinstance(target, Phone) and not posted:
            target = await resolve_proactive_target(user.id, skip_phone=True)
            posted = isinstance(target, ChatChannel) and await _post_to_chat(user, target, brief)
        platform: list[DeliveryChannelType] = [target.channel] if posted else []
        done.append((DeliveryStep.CHAT, platform))
        reached += platform
    await _complete(user.id, brief.id, plan, done)
    return reached


async def tell_brief_failed(user: UserDocument, kind: BriefingKind) -> bool:
    """Tell the user, once a day, that today's brief could not be written; False when not posted.

    Only to their chat app, and never once that day's brief went out.
    """
    clock = resolve_clock(user.timezone)
    if await already_delivered(user.id, clock, kind):
        return False
    target = await resolve_proactive_target(user.id)
    if not isinstance(target, ChatChannel):
        return False
    result = await post_to_platform_chat(
        user=build_user_context(user, auth_provider=None),
        channel=target,
        message=ProactiveMessage(
            notice_id=f"brief-failed:{user.id}:{kind}:{clock.today.isoformat()}",
            text=BRIEF_FAILED_NOTICE,
            origin=f"{kind} brief",
            message_class=ProactiveMessageClass.ROUTINE,
        ),
    )
    return result is OutboundResult.PUBLISHED
