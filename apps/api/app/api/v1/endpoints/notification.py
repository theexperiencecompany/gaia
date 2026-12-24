import asyncio
from html import escape
from typing import Annotated

from fastapi import (
    APIRouter,
    Body,
    Depends,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
)
from fastapi.responses import HTMLResponse

from app.api.v1.dependencies.oauth_dependencies import get_current_user
from app.constants.log_tags import LogTag
from app.constants.notifications import (
    EXPO_TOKEN_PATTERN,
    MAX_DEVICES_PER_USER,
    DeliveryChannelType,
    NotificationChannel,
)
from app.db.repositories.users import user_repository
from app.models.device_token_models import (
    PushTokenRequest,
    PushTokenResponse,
)
from app.models.notification.notification_models import (
    ChannelPreferences,
    ChannelPreferencesUpdate,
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
from app.services.notification.channel_preferences import fetch_channel_preferences
from app.services.notification.unsubscribe import verify_unsubscribe_token
from app.services.notification_service import notification_service
from shared.py.analytics import UserId
from shared.py.analytics.catalog.notifications import (
    NotificationActionExecuted,
    NotificationBulkAction,
    NotificationRead,
    NotificationUnsubscribed,
)
from shared.py.analytics.catalog.settings import SettingsNotificationsToggled
from shared.py.wide_events import NotificationContext, log

router = APIRouter()

_UNSUBSCRIBE_INVALID_HTML = (
    "<!doctype html><html><body style='font-family: sans-serif; padding: 40px; "
    "text-align: center;'><p>This unsubscribe link is invalid.</p>"
    "</body></html>"
)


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
    """Unsubscribe confirmation page — no login required. Renders a confirm
    button that POSTs to the same URL, so a GET (mail-client link scanner,
    prefetch) can never silently unsubscribe the user; the POST is the
    one-click target for RFC 8058 clients."""
    if not verify_unsubscribe_token(token):
        return HTMLResponse(content=_UNSUBSCRIBE_INVALID_HTML, status_code=400)

    log.set(operation="unsubscribe_email_confirmation")
    escaped_token = escape(token)
    form = (
        "<!doctype html><html><body style='font-family: sans-serif; padding: 40px; "
        "text-align: center;'><p>Want to stop receiving GAIA emails?</p>"
        f"<form method='post' action='/api/v1/notifications/unsubscribe?token={escaped_token}'>"
        "<button style='background-color: #00bbff; color: #ffffff; padding: 8px 16px; "
        "border: none; border-radius: 4px; cursor: pointer;'>Unsubscribe</button>"
        "</form></body></html>"
    )
    return HTMLResponse(content=form)


@router.post(
    "/notifications/unsubscribe",
    response_class=HTMLResponse,
    responses={**NON_JSON_ROUTE_ERROR_RESPONSES, 400: {"description": "Invalid unsubscribe token"}},
)
async def unsubscribe_from_emails(token: Annotated[str, Query()]) -> Response:
    """RFC 8058 one-click unsubscribe target (List-Unsubscribe-Post). Mail
    clients POST here; the response must be a blank 200."""
    user_id = verify_unsubscribe_token(token)
    if not user_id:
        return Response(status_code=400)

    log.set(user={"id": user_id}, operation="unsubscribe_email_one_click")
    # Built before the write, so a token signed for a non-user id fails before it unsubscribes anyone.
    user = UserId(user_id)
    await _disable_email_channel(user_id)
    log.set(outcome="success")
    capture(user, NotificationUnsubscribed())
    return Response(status_code=200)


async def _disable_email_channel(user_id: str) -> None:
    await user_repository.set_channel_preferences(user_id, {NotificationChannel.EMAIL.value: False})


@router.get(
    "/notifications",
    responses=error_responses(
        {401: "User not authenticated or user_id not found", 500: "Failed to get notifications"}
    ),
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

    if not user_id:
        raise HTTPException(status_code=401, detail="User not authenticated or user_id not found")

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
            401: "User not authenticated or user_id not found",
            500: "Failed to get channel preferences",
        }
    ),
)
async def get_channel_preferences(
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> ChannelPreferences:
    """Get user's notification channel preferences."""
    user_id = current_user.user_id
    if not user_id:
        raise HTTPException(status_code=401, detail="User not authenticated or user_id not found")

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
            401: "User not authenticated or user_id not found",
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
    if not user_id:
        raise HTTPException(status_code=401, detail="User not authenticated or user_id not found")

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


@router.post(
    "/notifications/{notification_id}/actions/{action_id}/execute",
    responses=error_responses(
        {
            400: "Bad Request",
            401: "User not authenticated or user_id not found",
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
    if not user_id:
        raise HTTPException(status_code=401, detail="User not authenticated or user_id not found")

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
            401: "User not authenticated or user_id not found",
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
    if not user_id:
        raise HTTPException(status_code=401, detail="User not authenticated or user_id not found")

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
            401: "User not authenticated or user_id not found",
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
    if not user_id:
        raise HTTPException(status_code=401, detail="User not authenticated or user_id not found")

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
            401: "User not authenticated or user_id not found",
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
    if not user_id:
        raise HTTPException(status_code=401, detail="User not authenticated or user_id not found")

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
    responses=error_responses(
        {
            400: "Bad Request",
            401: "User not authenticated or user_id not found",
            500: "Failed to register device token",
        }
    ),
)
async def register_device_token(
    request: Annotated[PushTokenRequest, Body()],
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> PushTokenResponse:
    """Register a device token for push notifications."""
    user_id = current_user.user_id

    if not user_id:
        raise HTTPException(status_code=401, detail="User not authenticated or user_id not found")

    log.set(
        user={"id": user_id},
        device={"platform": request.platform, "device_id": request.device_id},
    )

    # Validate token format
    if not EXPO_TOKEN_PATTERN.match(request.token):
        raise HTTPException(
            status_code=400,
            detail="Invalid push token format. Expected ExponentPushToken[...]",
        )

    try:
        # Check device limit
        device_count = await device_token_service.get_user_device_count(user_id)
        if device_count >= MAX_DEVICES_PER_USER:
            # Check if this token already exists (update is OK)
            if not await device_token_service.verify_token_ownership(request.token, user_id):
                raise HTTPException(
                    status_code=400,
                    detail=f"Maximum {MAX_DEVICES_PER_USER} devices allowed per user",
                )

        success = await device_token_service.register_device_token(
            user_id=user_id,
            token=request.token,
            platform=request.platform,
            device_id=request.device_id,
        )

        if success:
            log.set(operation="register_device", outcome="success")
            return PushTokenResponse(success=True, message="Device registered successfully")
        raise HTTPException(status_code=500, detail="Failed to register device token")

    except HTTPException:
        raise
    except Exception as e:
        log.error(
            f"{LogTag.NOTIFICATION} Failed to register device token",
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to register device token") from e


@router.post(
    "/notifications/unregister-device",
    responses=error_responses(
        {
            401: "User not authenticated or user_id not found",
            500: "Failed to unregister device token",
        }
    ),
)
async def unregister_device_token(
    token: Annotated[str, Body(embed=True)],
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> PushTokenResponse:
    """Unregister a device token."""
    user_id = current_user.user_id

    if not user_id:
        raise HTTPException(status_code=401, detail="User not authenticated or user_id not found")

    log.set(user={"id": user_id})

    try:
        # Unregister token (service verifies ownership via user_id filter)
        success = await device_token_service.unregister_device_token(token, user_id)

        if success:
            log.set(operation="unregister_device", outcome="success")
            return PushTokenResponse(success=True, message="Device unregistered successfully")
        return PushTokenResponse(success=False, message="Device token not found")

    except HTTPException:
        raise
    except Exception as e:
        log.error(
            f"{LogTag.NOTIFICATION} Failed to unregister device token",
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to unregister device token") from e


@router.get(
    "/notifications/{notification_id}",
    responses=error_responses(
        {
            401: "User not authenticated or user_id not found",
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
    if not user_id:
        raise HTTPException(status_code=401, detail="User not authenticated or user_id not found")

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
