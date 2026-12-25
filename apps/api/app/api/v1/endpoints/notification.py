import asyncio
from typing import Annotated

from fastapi import (
    APIRouter,
    Body,
    Depends,
    Form,
    HTTPException,
    Path,
    Query,
    Request,
)
from fastapi.responses import HTMLResponse

from app.api.v1.dependencies.oauth_dependencies import get_current_user, get_user_id
from app.constants.email import EmailTopic
from app.constants.log_tags import LogTag
from app.constants.notifications import (
    DeliveryChannelType,
)
from app.db.repositories.users import user_repository
from app.models.device_token_models import (
    PushTokenRequest,
    PushUnregisterRequest,
)
from app.models.notification.notification_models import (
    ChannelPreferences,
    ChannelPreferencesUpdate,
    EmailTopicPreferences,
    EmailTopicPreferencesUpdate,
    NotificationListFilters,
    NotificationRecord,
    NotificationStatus,
    NotificationView,
)
from app.models.notification.request_models import (
    ActionExecutionResponse,
    BulkActionRequest,
    BulkActionSummary,
    MarkAllReadSummary,
    NotificationResponse,
    PaginatedNotificationsResponse,
)
from app.models.user_models import AuthenticatedUser
from app.schemas.errors import NON_JSON_ROUTE_ERROR_RESPONSES, error_responses
from app.services import device_token_service
from app.services.account_fs import schedule_account_sync
from app.services.analytics_service import capture
from app.services.notification.channel_preferences import (
    fetch_channel_preferences,
    fetch_email_topics,
)
from app.services.notification.opt_out import stop_email
from app.services.notification.unsubscribe import read_unsubscribe_token
from app.services.notification.unsubscribe_page import Stop, ask_page, done_page, invalid_page
from app.services.notification_service import notification_service
from shared.py.analytics import UserId
from shared.py.analytics.catalog.notifications import (
    NotificationActionExecuted,
    NotificationBulkAction,
    NotificationRead,
    NotificationUnsubscribed,
)
from shared.py.analytics.catalog.settings import (
    SettingsEmailTopicsToggled,
    SettingsNotificationsToggled,
)
from shared.py.wide_events import NotificationContext, log

USER_NOT_AUTHENTICATED = "User not authenticated or user_id not found"


router = APIRouter()


@router.get(
    "/notifications/unsubscribe",
    response_class=HTMLResponse,
    responses={
        **NON_JSON_ROUTE_ERROR_RESPONSES,
        400: {
            "description": "Invalid unsubscribe token",
            "content": {"text/html": {"schema": {"type": "string"}}},
        },
    },
)
async def unsubscribe_confirmation(token: Annotated[str, Query()]) -> HTMLResponse:
    """The page an unsubscribe link opens, no login needed. It only asks: a mail scanner
    opens links too, so nothing stops until a button is pressed."""
    link = read_unsubscribe_token(token)
    if link is None:
        return HTMLResponse(content=invalid_page(), status_code=400)
    log.set(operation="unsubscribe_email_confirmation")
    return HTMLResponse(content=ask_page(token, link.topic))


@router.post(
    "/notifications/unsubscribe",
    response_class=HTMLResponse,
    responses={**NON_JSON_ROUTE_ERROR_RESPONSES, 400: {"description": "Invalid unsubscribe token"}},
)
async def unsubscribe_from_emails(
    token: Annotated[str, Query()], stop: Annotated[Stop, Form()] = Stop.TOPIC
) -> HTMLResponse:
    """Stop the link's email. A mail app posts here with no button (RFC 8058) and ignores the page."""
    link = read_unsubscribe_token(token)
    if link is None:
        return HTMLResponse(content=invalid_page(), status_code=400)
    topic = None if stop is Stop.ALL else link.topic
    log.set(user={"id": link.user_id}, operation="unsubscribe_email_one_click", topic=topic)
    # Built before the write, so a token signed for a non-user id fails before it unsubscribes anyone.
    user = UserId(link.user_id)
    await stop_email(link.user_id, topic)
    schedule_account_sync(link.user_id)
    log.set(outcome="success")
    capture(user, NotificationUnsubscribed(topic=topic.value if topic else "all"))
    return HTMLResponse(content=done_page(token, topic))


@router.get(
    "/notifications",
    responses=error_responses({401: USER_NOT_AUTHENTICATED, 500: "Failed to get notifications"}),
)
async def get_notifications(
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    status: Annotated[NotificationStatus | None, Query(description="Filter by status")] = None,
    limit: Annotated[
        int, Query(ge=1, le=100, description="Number of notifications to return")
    ] = 50,
    offset: Annotated[int, Query(ge=0, description="Number of notifications to skip")] = 0,
    channel_type: Annotated[
        DeliveryChannelType | None, Query(description="Filter by channel type (e.g., email, sms)")
    ] = None,
) -> PaginatedNotificationsResponse:
    """Get user's notifications with pagination."""
    user_id = current_user.user_id

    log.set(
        user={"id": user_id},
        operation="list",
        notification=NotificationContext(operation="list", channel=channel_type)
        if channel_type
        else NotificationContext(operation="list"),
    )

    try:
        filters = NotificationListFilters(
            status=status, channel_type=channel_type, limit=limit, offset=offset
        )
        notifications, notification_count = await asyncio.gather(
            notification_service.get_user_notifications(user_id, filters=filters),
            notification_service.get_user_notifications_count(user_id, status, channel_type),
        )

        log.set(outcome="success")
        log.set_ns("notification", result_count=len(notifications), success=True)
        return PaginatedNotificationsResponse(
            notifications=notifications,
            total=notification_count,
            limit=limit,
            offset=offset,
        )

    except Exception as e:
        log.error(
            f"{LogTag.NOTIFICATION} Failed to get notifications",
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to get notifications") from e


@router.get(
    "/notifications/preferences/channels",
    responses=error_responses(
        {
            401: USER_NOT_AUTHENTICATED,
            500: "Failed to get channel preferences",
        }
    ),
)
async def get_channel_preferences(
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> ChannelPreferences:
    """Get user's notification channel preferences."""
    user_id = current_user.user_id

    log.set(user={"id": user_id})

    try:
        prefs = await fetch_channel_preferences(user_id)
        log.set(operation="get_channel_preferences", outcome="success")
        return ChannelPreferences.model_validate(prefs)
    except Exception as e:
        log.error(
            f"{LogTag.NOTIFICATION} Failed to get channel preferences",
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to get channel preferences") from e


@router.put(
    "/notifications/preferences/channels",
    responses=error_responses(
        {
            401: USER_NOT_AUTHENTICATED,
            500: "Failed to update channel preferences",
        }
    ),
)
async def update_channel_preferences(
    preferences: Annotated[ChannelPreferencesUpdate, Body()],
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> ChannelPreferences:
    """Update user's notification channel preferences."""
    user_id = current_user.user_id

    log.set(
        user={"id": user_id},
        notification={"channel_preferences_update": preferences.model_dump(exclude_none=True)},
    )

    try:
        await user_repository.set_channel_preferences(
            user_id, preferences.model_dump(exclude_none=True)
        )
        schedule_account_sync(user_id)

        prefs = await fetch_channel_preferences(user_id)
        changed = preferences.model_dump(exclude_unset=True)
        capture(
            UserId(user_id),
            SettingsNotificationsToggled(
                changed_channel_count=len(changed),
                channels_enabled=sorted(c for c, on in changed.items() if on is True),
                channels_disabled=sorted(c for c, on in changed.items() if on is False),
            ),
        )
        log.set(operation="update_channel_preferences", outcome="success")
        return ChannelPreferences.model_validate(prefs)
    except Exception as e:
        log.error(
            f"{LogTag.NOTIFICATION} Failed to update channel preferences",
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to update channel preferences") from e


@router.get(
    "/notifications/preferences/email-topics",
    responses=error_responses({401: USER_NOT_AUTHENTICATED}),
)
async def get_email_topics(
    user_id: Annotated[str, Depends(get_user_id)],
) -> EmailTopicPreferences:
    """Which sorts of email the user gets while email is on; briefs have their own settings."""
    log.set(user={"id": user_id}, operation="get_email_topics")
    return await fetch_email_topics(user_id)


@router.put(
    "/notifications/preferences/email-topics",
    responses=error_responses({401: USER_NOT_AUTHENTICATED}),
)
async def update_email_topics(
    topics: Annotated[EmailTopicPreferencesUpdate, Body()],
    user_id: Annotated[str, Depends(get_user_id)],
) -> EmailTopicPreferences:
    """Turn sorts of email on or off; one left out is untouched."""
    log.set(user={"id": user_id}, operation="update_email_topics")
    changed = {EmailTopic(name): on for name, on in topics.model_dump(exclude_none=True).items()}
    await user_repository.set_email_topics(user_id, changed)
    schedule_account_sync(user_id)
    capture(
        UserId(user_id),
        SettingsEmailTopicsToggled(
            topics_enabled=sorted(topic.value for topic, on in changed.items() if on),
            topics_disabled=sorted(topic.value for topic, on in changed.items() if not on),
        ),
    )
    return await fetch_email_topics(user_id)


@router.post(
    "/notifications/{notification_id}/actions/{action_id}/execute",
    responses=error_responses(
        {
            400: "Bad Request",
            401: USER_NOT_AUTHENTICATED,
            500: "Failed to execute action",
        }
    ),
)
async def execute_action(
    request: Request,
    notification_id: Annotated[str, Path(description="Notification ID")],
    action_id: Annotated[str, Path(description="Action ID")],
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> ActionExecutionResponse:
    """Execute a notification action.

    ``data`` stays a free-form dict: it is whatever the matched ``ActionHandler``
    produced (``ActionResult.data``), which is open by design.
    """
    user_id = current_user.user_id

    log.set(
        user={"id": user_id},
        operation="execute_action",
        notification=NotificationContext(operation="dispatch", notification_id=notification_id),
    )

    try:
        result = await notification_service.execute_action(
            notification_id, action_id, user_id, request=request
        )

        if not result.success:
            raise HTTPException(status_code=400, detail=result.message)

        log.set(outcome="success")
        log.set_ns("notification", success=True)
        capture(UserId(user_id), NotificationActionExecuted())
        return ActionExecutionResponse(
            success=True,
            message=result.message or "Action executed successfully",
            data=result.data,
        )

    except HTTPException:
        raise
    except Exception as e:
        log.error(
            f"{LogTag.NOTIFICATION} Failed to execute action",
            user_id=user_id,
            notification_id=notification_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to execute action") from e


@router.post(
    "/notifications/{notification_id}/read",
    responses=error_responses(
        {
            401: USER_NOT_AUTHENTICATED,
            404: "Notification not found",
            500: "Failed to mark notification as read",
        }
    ),
)
async def mark_as_read(
    notification_id: Annotated[str, Path(description="Notification ID")],
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> NotificationResponse[NotificationRecord]:
    """Mark notification as read.

    ``data`` is the stored record, not the flattened ``NotificationView`` that
    ``GET /notifications/{id}`` returns — the two endpoints have always returned
    different shapes under the same key.
    """
    user_id = current_user.user_id

    log.set(
        user={"id": user_id},
        operation="mark_read",
        notification=NotificationContext(operation="read", notification_id=notification_id),
    )

    try:
        updated_notification = await notification_service.mark_as_read(notification_id, user_id)
        if not updated_notification:
            raise HTTPException(status_code=404, detail="Notification not found")

        log.set(outcome="success")
        log.set_ns("notification", success=True)
        capture(UserId(user_id), NotificationRead(count=1))
        return NotificationResponse(
            success=True,
            message="Notification marked as read",
            data=updated_notification,
        )

    except HTTPException:
        raise
    except Exception as e:
        log.error(
            f"{LogTag.NOTIFICATION} Failed to mark notification as read",
            user_id=user_id,
            notification_id=notification_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to mark notification as read") from e


@router.post(
    "/notifications/bulk-actions",
    responses=error_responses(
        {
            400: "No notification IDs provided",
            401: USER_NOT_AUTHENTICATED,
            500: "Failed to perform bulk actions",
        }
    ),
)
async def bulk_actions(
    request: Annotated[BulkActionRequest, Body()],
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> NotificationResponse[BulkActionSummary]:
    """Perform bulk actions on multiple notifications."""
    user_id = current_user.user_id

    notification_ids = request.notification_ids or []
    log.set(
        user={"id": user_id},
        operation="bulk_actions",
        notification=NotificationContext(
            operation="mark_all_read", result_count=len(notification_ids)
        ),
    )

    try:
        if not notification_ids:
            raise HTTPException(status_code=400, detail="No notification IDs provided")

        results = await notification_service.bulk_actions(notification_ids, user_id, request.action)

        successful = sum(1 for success in results.values() if success)
        total = len(results)

        log.set_ns(
            "notification",
            result_count=successful,
            success=successful == total,
        )
        capture(
            UserId(user_id),
            NotificationBulkAction(action=request.action, successful=successful, total=total),
        )
        return NotificationResponse(
            success=True,
            message=f"Bulk action completed: {successful}/{total} successful",
            data=BulkActionSummary(results=results, successful=successful, total=total),
        )

    except Exception as e:
        log.error(
            f"{LogTag.NOTIFICATION} Failed to perform bulk actions",
            user_id=user_id,
            notification_count=len(notification_ids),
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to perform bulk actions") from e


@router.post(
    "/notifications/mark-all-read",
    responses=error_responses(
        {
            401: USER_NOT_AUTHENTICATED,
            500: "Failed to mark all notifications as read",
        }
    ),
)
async def mark_all_read(
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    channel_type: Annotated[
        DeliveryChannelType | None, Query(description="Only mark notifications on this channel")
    ] = None,
) -> NotificationResponse[MarkAllReadSummary]:
    """Mark every delivered notification for the user as read, server-side.

    Operates on every matching notification, not just the ones the caller has
    currently loaded — this is what lets "mark all as read" cover notifications
    beyond the first page a paginated client has fetched.
    """
    user_id = current_user.user_id

    log.set(
        user={"id": user_id},
        operation="mark_all_read",
        notification=NotificationContext(operation="mark_all_read", channel=channel_type)
        if channel_type
        else NotificationContext(operation="mark_all_read"),
    )

    try:
        updated_count = await notification_service.mark_all_read(user_id, channel_type=channel_type)

        log.set(outcome="success")
        log.set_ns("notification", result_count=updated_count, success=True)
        return NotificationResponse(
            success=True,
            message=f"Marked {updated_count} notifications as read",
            data=MarkAllReadSummary(updated_count=updated_count),
        )

    except Exception as e:
        log.error(
            f"{LogTag.NOTIFICATION} Failed to mark all notifications as read",
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(
            status_code=500, detail="Failed to mark all notifications as read"
        ) from e


@router.post(
    "/notifications/register-device",
    status_code=204,
    responses=error_responses({409: "Notifications are already on for as many phones as allowed"}),
)
async def register_device_token(
    phone: PushTokenRequest, user_id: Annotated[str, Depends(get_user_id)]
) -> None:
    """Turn notifications on for one phone, or renew them: the app calls this on every open."""
    log.set(
        operation="register_device",
        user={"id": user_id},
        device={"platform": phone.platform, "device_id": phone.device_id},
    )
    await device_token_service.turn_on(user_id, phone)


@router.post("/notifications/unregister-device", status_code=204)
async def unregister_device_token(
    phone: PushUnregisterRequest, user_id: Annotated[str, Depends(get_user_id)]
) -> None:
    """Turn notifications off for one phone."""
    log.set(
        operation="unregister_device",
        user={"id": user_id},
        device={"device_id": phone.device_id},
    )
    await device_token_service.turn_off(user_id, phone.device_id)


@router.get(
    "/notifications/{notification_id}",
    responses=error_responses(
        {
            401: USER_NOT_AUTHENTICATED,
            404: "Notification not found",
            500: "Failed to get notification",
        }
    ),
)
async def get_notification(
    notification_id: Annotated[str, Path(description="Notification ID")],
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> NotificationResponse[NotificationView]:
    """Get a specific notification."""
    user_id = current_user.user_id

    log.set(
        user={"id": user_id},
        operation="get",
        notification=NotificationContext(operation="read", notification_id=notification_id),
    )

    try:
        notification = await notification_service.get_notification(notification_id, user_id)
        if not notification:
            raise HTTPException(status_code=404, detail="Notification not found")

        log.set(outcome="success")
        log.set_ns("notification", success=True)
        return NotificationResponse(
            success=True,
            message="Notification retrieved successfully",
            data=notification,
        )

    except HTTPException:
        raise
    except Exception as e:
        log.error(
            f"{LogTag.NOTIFICATION} Failed to get notification",
            user_id=user_id,
            notification_id=notification_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to get notification") from e
