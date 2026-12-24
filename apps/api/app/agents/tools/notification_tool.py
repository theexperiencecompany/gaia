from typing import Annotated, Any, Literal, NotRequired, TypeAlias, TypedDict

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import InjectedToolCallId, tool
from pydantic import JsonValue

from app.constants.chat import ConversationSource, SourceCategory
from app.constants.log_tags import LogTag
from app.constants.notifications import (
    EXTERNAL_NOTIFICATION_CHANNELS,
    NOTIFICATION_CHANNEL_TYPES,
    DeliveryChannelType,
    NotificationChannel,
    NotificationKind,
)
from app.constants.workflows import WORKFLOW_RESULT_ROUTED_BY_DELIVERY, WorkflowDelivery
from app.db.repositories.todos import todo_repository
from app.decorators import with_doc, with_rate_limiting
from app.models.agent_config import AgentConfigurableView, read_agent_configurable
from app.models.agent_models import current_stream_writer, get_user_id
from app.models.notification.details_models import AgentMessageNotification
from app.models.notification.notification_card_models import (
    NotificationListCard,
    SentNotificationCard,
)
from app.models.notification.notification_models import (
    BulkActions,
    ChannelConfig,
    NotificationContent,
    NotificationListFilters,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationStatus,
    NotificationType,
    NotificationView,
    notification_id,
)
from app.models.tool_card_registry import tool_card, tool_card_data
from app.services.analytics_service import capture
from app.services.delivery.chat_channel import (
    ProactiveTarget,
    proactive_destination,
    resolve_proactive_target,
)
from app.services.notification.channel_preferences import fetch_channel_preferences
from app.services.notification_service import notification_service
from app.templates.docstrings.notification_tool_docs import (
    GET_NOTIFICATION_COUNT,
    GET_NOTIFICATION_PREFERENCES,
    GET_NOTIFICATIONS,
    MARK_NOTIFICATIONS_READ,
    SEARCH_NOTIFICATIONS,
    SEND_NOTIFICATION,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.notifications import NotificationAgentSent
from shared.py.wide_events import log

# NotificationView.model_dump(mode="json") — json mode matters: python mode
# leaves enum members in the dict, which LangChain then stringifies as
# ``<NotificationStatus.DELIVERED: 'delivered'>`` instead of ``'delivered'``.
SerializedNotification: TypeAlias = dict[str, Any]


# Tool return shapes are plain TypedDicts, not models: LangChain stringifies
# the returned object into the ToolMessage the LLM reads.


class NotificationListResult(TypedDict):
    """``get_notifications`` / ``search_notifications``."""

    notifications: list[SerializedNotification]
    error: NotRequired[str]


class NotificationCountResult(TypedDict):
    """``get_notification_count``."""

    count: int
    error: NotRequired[str]


class MarkReadResult(TypedDict):
    """``mark_notifications_read``."""

    success: bool
    error: NotRequired[str]


#: Where a run's own reply lands: a chat app's conversation, or the GAIA app.


class NotificationFoldedIntoReply(TypedDict):
    """``send_notification`` landing where the run's own result is delivered: nothing is sent."""

    success: Literal[True]
    delivered_channels: list[DeliveryChannelType]
    delivered_via_conversation: NotificationChannel
    note: str


class SendNotificationFailure(TypedDict):
    """``send_notification`` when validation or delivery setup failed."""

    error: str
    success: Literal[False]


class NotificationPreferencesResult(TypedDict):
    """``get_notification_preferences``. The channel lists are absent on the
    error path, which returns only ``error`` and an empty ``preferences``."""

    preferences: dict[str, bool]
    available_channels: NotRequired[list[str]]
    enabled_channels: NotRequired[list[str]]
    error: NotRequired[str]


SENT_NOTIFICATION_CARD = "send_notification_data"


@tool
@with_rate_limiting("notification_operations")
@with_doc(GET_NOTIFICATIONS)
async def get_notifications(
    config: RunnableConfig,
    status: Annotated[
        NotificationStatus | None, "Filter by notification status"
    ] = NotificationStatus.DELIVERED,
    notification_type: Annotated[NotificationType | None, "Filter by notification type"] = None,
    source: Annotated[NotificationSourceEnum | None, "Filter by notification source"] = None,
    limit: Annotated[int, "Maximum number of notifications to return"] = 50,
    offset: Annotated[int, "Number of notifications to skip for pagination"] = 0,
) -> NotificationListResult:
    """Get user notifications with filtering options."""
    user_id = get_user_id(config)

    try:
        log.set(tool={"name": "get_notifications", "action": "get"})

        # Get notifications with all filters
        notifications = await notification_service.get_user_notifications(
            user_id,
            filters=NotificationListFilters(
                status=status,
                notification_type=notification_type,
                source=source,
                limit=limit,
                offset=offset,
            ),
        )

        # The stream/tool payload must stay JSON-shaped (see ToolData.data), so the
        # views are dumped back to dicts here rather than handed over as models.
        serialized = [n.model_dump(mode="json") for n in notifications]

        current_stream_writer()(
            tool_card("notification_data", NotificationListCard(notifications=notifications))
        )

        return {"notifications": serialized}

    except Exception as e:
        log.error(f"{LogTag.TOOL} Error getting notifications", error_type=type(e).__name__)
        return {"error": str(e), "notifications": []}


@tool
@with_rate_limiting("notification_operations")
@with_doc(SEARCH_NOTIFICATIONS)
async def search_notifications(
    config: RunnableConfig,
    query: Annotated[str, "Search query to match against notification titles and content"],
    status: Annotated[NotificationStatus | None, "Filter by notification status"] = None,
    limit: Annotated[int, "Maximum number of results to return"] = 20,
) -> NotificationListResult:
    """Search notifications by content."""
    user_id = get_user_id(config)

    try:
        log.set(tool={"name": "search_notifications", "action": "search"})

        if not query.strip():
            return {"error": "Search query cannot be empty", "notifications": []}

        # Get notifications for searching
        notifications = await notification_service.get_user_notifications(
            user_id,
            filters=NotificationListFilters(status=status, limit=100),
        )

        # Simple text search
        query_lower = query.lower()
        matching_notifications: list[NotificationView] = []

        for notification in notifications:
            content = notification.content
            if query_lower in content.title.lower() or query_lower in content.body.lower():
                matching_notifications.append(notification)

        # Apply limit
        matched = matching_notifications[:limit]
        serialized = [n.model_dump(mode="json") for n in matched]
        current_stream_writer()(
            tool_card("notification_data", NotificationListCard(notifications=matched))
        )

        return {"notifications": serialized}

    except Exception as e:
        log.error(f"{LogTag.TOOL} Error searching notifications", error_type=type(e).__name__)
        return {"error": str(e), "notifications": []}


@tool
@with_rate_limiting("notification_operations")
@with_doc(GET_NOTIFICATION_COUNT)
async def get_notification_count(
    config: RunnableConfig,
    status: Annotated[NotificationStatus | None, "Filter by notification status"] = None,
) -> NotificationCountResult:
    """Get count of notifications."""
    user_id = get_user_id(config)

    try:
        log.set(tool={"name": "get_notification_count", "action": "count"})

        total_count = await notification_service.get_user_notifications_count(
            user_id=user_id, status=status
        )

        return {"count": total_count}

    except Exception as e:
        log.error(f"{LogTag.TOOL} Error getting notification count", error_type=type(e).__name__)
        return {"error": str(e), "count": 0}


@tool
@with_rate_limiting("notification_operations")
@with_doc(MARK_NOTIFICATIONS_READ)
async def mark_notifications_read(
    config: RunnableConfig,
    notification_ids: Annotated[list[str], "List of notification IDs to mark as read"],
) -> MarkReadResult:
    """Mark one or more notifications as read."""
    user_id = get_user_id(config)

    try:
        log.set(tool={"name": "mark_notifications_read", "action": "mark_read"})

        if not notification_ids:
            return {"error": "No notification IDs provided", "success": False}

        # Handle single notification
        if len(notification_ids) == 1:
            single_result = await notification_service.mark_as_read(notification_ids[0], user_id)
            success = bool(single_result)
        else:
            # Handle multiple notifications
            bulk_result = await notification_service.bulk_actions(
                notification_ids=notification_ids,
                user_id=user_id,
                action=BulkActions.MARK_READ,
            )
            success = any(bulk_result.values())

        return {"success": success}

    except Exception as e:
        log.error(f"{LogTag.TOOL} Error marking notifications as read", error_type=type(e).__name__)
        return {"error": str(e), "success": False}


def reply_channel_of_run(configurable: AgentConfigurableView) -> NotificationChannel | None:
    """The notification channel this run's own result is delivered into, or None when it reaches no chat."""
    # Workflow and tracked-todo runs carry no conversation_source, so source + conversation suffice.
    source = ConversationSource.coerce(configurable.conversation_source)
    if source is None or not configurable.conversation_id:
        return None
    match SourceCategory.from_source(source):
        case SourceCategory.UI:
            on_phone = source is ConversationSource.MOBILE
            return NotificationChannel.MOBILE if on_phone else NotificationChannel.INAPP
        case SourceCategory.BOT:
            return NotificationChannel(source.value)
        case SourceCategory.BG:
            pass
    return None


async def result_is_delivered_automatically(
    configurable: AgentConfigurableView, user_id: str
) -> bool:
    """True for a background tracked-todo run whose own result is sent to the user."""
    if configurable.execution_mode != "background":
        return False
    if configurable.active_todo_id:
        todo = await todo_repository.get(configurable.active_todo_id, user_id=user_id)
        return todo is not None and todo.delivery is not WorkflowDelivery.SILENT
    return False


@tool
@with_rate_limiting("notification_operations")
@with_doc(SEND_NOTIFICATION)
async def send_notification(
    config: RunnableConfig,
    tool_call_id: Annotated[str, InjectedToolCallId],
    message: Annotated[str, "Notification body text: keep it concise and actionable"],
    title: Annotated[
        str,
        "Short, specific title summarizing the update (e.g. 'Reminder', 'Task completed', "
        "'Build failed'). Always write a meaningful title, never a generic app name.",
    ],
    channels: Annotated[
        list[str] | None,
        "Channel names to target ('mobile' for the user's phone, 'whatsapp', 'telegram', "
        "'discord', 'slack', 'inapp'). "
        "Pass exactly the channel(s) the user named. Omit it when they named none: the "
        "notification then goes where the user is reachable now. Never ask which channel, "
        "and never broadcast to channels the user did not ask for.",
    ] = None,
    notification_type: Annotated[
        NotificationType | None,
        "Notification type: 'info', 'success', 'warning', or 'error'",
    ] = NotificationType.INFO,
) -> JsonValue | NotificationFoldedIntoReply | SendNotificationFailure:
    """Send a notification to the user on their connected channels."""
    user_id = get_user_id(config)

    try:
        log.set(tool={"name": "send_notification", "action": "send"})

        if not message.strip():
            return {"error": "Notification message cannot be empty", "success": False}

        if not title.strip():
            return {"error": "Notification title cannot be empty", "success": False}

        resolved_title = title.strip()
        resolved_message = message.strip()
        resolved_type = notification_type or NotificationType.INFO

        configurable = read_agent_configurable(config)
        if configurable.execution_mode == "background" and configurable.workflow_id:
            # The workflow's delivery setting is the one owner of where its results go.
            return {"error": WORKFLOW_RESULT_ROUTED_BY_DELIVERY, "success": False}

        # Never an empty list: the orchestrator would auto-inject every user-enabled
        # channel and over-notify. Unnamed means where the user is reachable now, so
        # the fold below still keeps it out of the chat they are already reading.
        reply_channel = reply_channel_of_run(configurable)
        target: ProactiveTarget | None = None
        if not channels:
            target = await resolve_proactive_target(user_id)
            channels = [target.channel]
            # A tracked-todo run's result goes to this same place on its own.
            if reply_channel is None and await result_is_delivered_automatically(
                configurable, user_id
            ):
                reply_channel = target.channel

        # Unknown channel names would otherwise be accepted and silently skipped
        # at delivery, so reject them here where the LLM can read the error and
        # self-correct.
        unknown_channels = [ch for ch in channels if ch not in NOTIFICATION_CHANNEL_TYPES]
        if unknown_channels:
            return {
                "error": (
                    f"Unknown channel(s): {', '.join(unknown_channels)}. "
                    f"Valid channels: {', '.join(NOTIFICATION_CHANNEL_TYPES)}."
                ),
                "success": False,
            }
        # The result already lands in the chat the user is in, so a notification there would
        # say it twice. A reply on the phone is in the app too: it covers both channels.
        covered = (
            {NotificationChannel.INAPP, NotificationChannel.MOBILE}
            if reply_channel is NotificationChannel.MOBILE
            else {reply_channel}
        )
        if reply_channel is not None and covered.intersection(channels):
            channels = [ch for ch in channels if ch not in covered]
            log.set_ns("tool", folded_into_reply=reply_channel)
            if not channels:
                capture(
                    UserId(user_id),
                    NotificationAgentSent(
                        outcome="folded_into_reply", **proactive_destination(target)
                    ),
                )
                place = (
                    f"on {ConversationSource(reply_channel.value).display_name}"
                    if reply_channel in EXTERNAL_NOTIFICATION_CHANNELS
                    else "in the GAIA app"
                )
                return {
                    "success": True,
                    "delivered_channels": [],
                    "delivered_via_conversation": reply_channel,
                    "note": (
                        f"Your result is delivered {place} automatically. Put the update "
                        "in your result instead of notifying."
                    ),
                }
        channel_configs = [ChannelConfig(channel_type=NotificationChannel(ch)) for ch in channels]

        request = NotificationRequest(
            # The tool call is the fact: a replayed call sends nothing twice.
            id=notification_id(user_id, "agent_notification", tool_call_id),
            user_id=user_id,
            source=NotificationSourceEnum.AI_AGENT,
            type=resolved_type,
            channels=channel_configs,
            content=NotificationContent(title=resolved_title, body=resolved_message),
            details=AgentMessageNotification(kind=NotificationKind.AGENT_MESSAGE),
            # A workflow run the gate let through quiet hours sends its pings now too.
            message_class=configurable.workflow_message_class,
        )

        record = (await notification_service.notify(request)).record
        capture(
            UserId(user_id),
            NotificationAgentSent(outcome="sent", **proactive_destination(target)),
        )

        delivered_channels = [ch.channel_type for ch in record.channels if ch.reached_user]

        log.set(
            tool={
                "name": "send_notification",
                "notification_id": record.id,
                "status": record.status.value,
                "delivered_channels": delivered_channels,
            }
        )

        sent = tool_card_data(
            SENT_NOTIFICATION_CARD,
            SentNotificationCard(
                success=True,
                notification_id=record.id,
                title=resolved_title,
                message=resolved_message,
                notification_type=resolved_type,
                status=record.status,
                delivered_channels=delivered_channels,
            ),
        )
        current_stream_writer()({SENT_NOTIFICATION_CARD: sent})

        return sent

    except Exception as e:
        log.error(f"{LogTag.TOOL} Error sending notification", error_type=type(e).__name__)
        return {"error": str(e), "success": False}


@tool
@with_rate_limiting("notification_operations")
@with_doc(GET_NOTIFICATION_PREFERENCES)
async def get_notification_preferences(
    config: RunnableConfig,
) -> NotificationPreferencesResult:
    """Get the user's notification channel preferences."""
    user_id = get_user_id(config)

    try:
        log.set(tool={"name": "get_notification_preferences", "action": "get"})

        preferences = await fetch_channel_preferences(user_id)

        # inapp is always available regardless of per-channel preferences;
        # force it last so it can never be overridden by a stored preference.
        all_preferences = {**preferences, NotificationChannel.INAPP: True}

        return {
            "preferences": all_preferences,
            "available_channels": list(all_preferences.keys()),
            "enabled_channels": [ch for ch, enabled in all_preferences.items() if enabled],
        }

    except Exception as e:
        log.error(
            f"{LogTag.TOOL} Error fetching notification preferences", error_type=type(e).__name__
        )
        return {"error": str(e), "preferences": {}}


# Export tools for registration
tools = [
    get_notifications,
    search_notifications,
    get_notification_count,
    mark_notifications_read,
    send_notification,
    get_notification_preferences,
]
