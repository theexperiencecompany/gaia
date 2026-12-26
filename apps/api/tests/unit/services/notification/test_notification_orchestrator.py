"""Unit tests for the notification orchestrator."""

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call as mock_call, patch

import pytest

from app.constants.email import EmailKind
from app.constants.notifications import (
    DeliveryChannelType,
    NotificationChannel,
    NotificationKind,
)
from app.models.chat_models import ConversationSource
from app.models.notification.details_models import TodoNotification
from app.models.notification.notification_models import (
    ActionConfig,
    ActionResult,
    ActionStyle,
    ActionType,
    ApiCallConfig,
    BulkActions,
    ChannelConfig,
    ChannelDeliveryStatus,
    ModalConfig,
    NotificationAction,
    NotificationContent,
    NotificationListFilters,
    NotificationRecord,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationStatus,
    NotificationType,
    NotificationUpdate,
    RedirectConfig,
)
from app.services.delivery.chat_channel import ChatChannel, InApp, Phone, ProactiveTarget
from app.services.notification.channels.email import PlainEmail
from app.services.notification.orchestrator import NotificationOrchestrator, Notified

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_request(
    user_id: str = "user-1",
    channels: list[ChannelConfig] | None = None,
    actions: list[NotificationAction] | None = None,
    notification_id: str = "notif-1",
) -> NotificationRequest:
    """Build a minimal NotificationRequest for testing."""
    return NotificationRequest(
        id=notification_id,
        user_id=user_id,
        source=NotificationSourceEnum.AI_TODO_ADDED,
        type=NotificationType.INFO,
        priority=2,
        # ``[]`` means "names no channel" (the orchestrator picks); ``None`` means
        # the caller did not care, and gets one explicit in-app channel.
        channels=(
            channels
            if channels is not None
            else [ChannelConfig(channel_type=NotificationChannel.INAPP, enabled=True, priority=1)]
        ),
        content=NotificationContent(
            title="Test Notification",
            body="This is a test body",
            actions=actions,
        ),
        details=TodoNotification(kind=NotificationKind.TODO, todo_id="todo-1"),
    )


def _make_record(
    request: NotificationRequest | None = None,
    status: NotificationStatus = NotificationStatus.PENDING,
    channels: list[ChannelDeliveryStatus] | None = None,
) -> NotificationRecord:
    """Build a NotificationRecord wrapping *request*."""
    req = request or _make_request()
    return NotificationRecord(
        id=req.id,
        user_id=req.user_id,
        status=status,
        created_at=req.created_at,
        original_request=req,
        channels=channels or [],
    )


def _mock_channel_adapter(
    channel_type: DeliveryChannelType = NotificationChannel.INAPP,
    can_handle: bool = True,
    transform_return: dict[str, Any] | None = None,
    deliver_return: ChannelDeliveryStatus | None = None,
) -> MagicMock:
    """Build a mock channel adapter with sync can_handle and async transform/deliver."""
    adapter = MagicMock()
    adapter.channel_type = channel_type
    adapter.can_handle.return_value = can_handle
    adapter.transform = AsyncMock(return_value=transform_return or {})
    adapter.deliver = AsyncMock(
        return_value=deliver_return
        or ChannelDeliveryStatus(
            channel_type=channel_type,
            status=NotificationStatus.DELIVERED,
            delivered_at=datetime.now(UTC),
        )
    )
    return adapter


def _make_action(
    action_id: str = "action-1",
    action_type: ActionType = ActionType.REDIRECT,
    executed: bool = False,
    disabled: bool = False,
) -> NotificationAction:
    """Build a NotificationAction for testing."""
    config: ActionConfig
    if action_type == ActionType.REDIRECT:
        config = ActionConfig(redirect=RedirectConfig(url="/test", open_in_new_tab=False))
    elif action_type == ActionType.API_CALL:
        config = ActionConfig(api_call=ApiCallConfig(endpoint="/api/test", method="POST"))
    else:
        raise ValueError(f"Unsupported action type for helper: {action_type}")
    return NotificationAction(
        id=action_id,
        type=action_type,
        label="Test Action",
        style=ActionStyle.PRIMARY,
        config=config,
        executed=executed,
        disabled=disabled,
    )


# ---------------------------------------------------------------------------
# Orchestrator initialisation
# ---------------------------------------------------------------------------


class TestOrchestratorInit:
    """Tests for orchestrator initialisation and component registration."""

    def test_default_components_registered(self) -> None:
        """Default channel adapters and action handlers are registered."""
        orch = NotificationOrchestrator(email_renderers={}, storage=MagicMock())
        assert "mobile" in orch.channel_adapters
        assert "telegram" in orch.channel_adapters
        assert "discord" in orch.channel_adapters
        assert "email" in orch.channel_adapters
        assert "api_call" in orch.action_handlers
        assert "redirect" in orch.action_handlers
        assert "modal" in orch.action_handlers

    async def test_the_email_channel_renders_with_the_renderers_it_was_given(self) -> None:
        rendered = PlainEmail(
            title="Rendered", body="by the kind's renderer", kind=EmailKind.NOTIFICATION
        )
        renderer = AsyncMock(return_value=rendered)
        orch = NotificationOrchestrator(
            email_renderers={NotificationKind.TODO: renderer}, storage=MagicMock()
        )
        request = _make_request()

        assert await orch.channel_adapters[NotificationChannel.EMAIL].transform(request) is rendered
        renderer.assert_awaited_once_with(request)

    def test_custom_storage_is_used(self) -> None:
        """When a custom storage object is passed it replaces the default."""
        custom_storage = MagicMock()
        orch = NotificationOrchestrator(email_renderers={}, storage=custom_storage)
        assert orch.storage is custom_storage

    def test_register_channel_adapter(self) -> None:
        """register_channel_adapter adds adapter under its channel_type key."""
        orch = NotificationOrchestrator(email_renderers={}, storage=MagicMock())
        adapter = MagicMock()
        adapter.channel_type = NotificationChannel.SLACK
        orch.register_channel_adapter(adapter)
        assert orch.channel_adapters[NotificationChannel.SLACK] is adapter

    def test_register_action_handler(self) -> None:
        """register_action_handler adds handler under its action_type key."""
        orch = NotificationOrchestrator(email_renderers={}, storage=MagicMock())
        handler = MagicMock()
        handler.action_type = "custom_action"
        orch.register_action_handler(handler)
        assert orch.action_handlers["custom_action"] is handler


# ---------------------------------------------------------------------------
# notify
# ---------------------------------------------------------------------------


class TestExecuteAction:
    """Tests for NotificationOrchestrator.execute_action."""

    async def test_notification_not_found(self) -> None:
        """Returns NOT_FOUND when storage returns None."""
        storage = AsyncMock()
        storage.get_notification.return_value = None
        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        result = await orch.execute_action("notif-1", "action-1", "user-1", None)

        assert result.success is False
        assert result.error_code == "NOT_FOUND"

    async def test_action_not_found(self) -> None:
        """Returns ACTION_NOT_FOUND when action_id doesn't match."""
        storage = AsyncMock()
        request = _make_request(actions=[_make_action(action_id="other-action")])
        record = _make_record(request=request)
        storage.get_notification.return_value = record
        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        result = await orch.execute_action("notif-1", "missing-action", "user-1", None)

        assert result.success is False
        assert result.error_code == "ACTION_NOT_FOUND"

    async def test_action_already_executed_api_call(self) -> None:
        storage = AsyncMock()
        action = _make_action(action_id="act-1", action_type=ActionType.API_CALL, executed=True)
        request = _make_request(actions=[action])
        record = _make_record(request=request)
        storage.get_notification.return_value = record
        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        result = await orch.execute_action("notif-1", "act-1", "user-1", None)

        assert result.success is False
        assert result.error_code == "ACTION_ALREADY_EXECUTED"

    async def test_action_disabled(self) -> None:
        storage = AsyncMock()
        action = _make_action(action_id="act-1", disabled=True)
        request = _make_request(actions=[action])
        record = _make_record(request=request)
        storage.get_notification.return_value = record
        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        result = await orch.execute_action("notif-1", "act-1", "user-1", None)

        assert result.success is False
        assert result.error_code == "ACTION_DISABLED"

    async def test_no_handler_for_action_type(self) -> None:
        """Returns NO_HANDLER when no handler matches the action type."""
        storage = AsyncMock()
        action = _make_action(action_id="act-1")
        request = _make_request(actions=[action])
        record = _make_record(request=request)
        storage.get_notification.return_value = record

        orch = NotificationOrchestrator(email_renderers={}, storage=storage)
        # Remove all handlers
        orch.action_handlers.clear()

        result = await orch.execute_action("notif-1", "act-1", "user-1", None)

        assert result.success is False
        assert result.error_code == "NO_HANDLER"

    async def test_handler_cannot_handle_action(self) -> None:
        """Returns NO_HANDLER when handler.can_handle returns False."""
        storage = AsyncMock()
        action = _make_action(action_id="act-1")
        request = _make_request(actions=[action])
        record = _make_record(request=request)
        storage.get_notification.return_value = record

        orch = NotificationOrchestrator(email_renderers={}, storage=storage)
        handler = MagicMock()
        handler.can_handle.return_value = False
        orch.action_handlers["redirect"] = handler

        result = await orch.execute_action("notif-1", "act-1", "user-1", None)

        assert result.success is False
        assert result.error_code == "NO_HANDLER"

    async def test_successful_execution_marks_action_and_saves(self) -> None:
        """Successful handler execution marks action as executed and saves."""
        storage = AsyncMock()
        action = _make_action(action_id="act-1")
        request = _make_request(actions=[action])
        record = _make_record(request=request)
        storage.get_notification.return_value = record

        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        handler = MagicMock()
        handler.action_type = "redirect"
        handler.can_handle.return_value = True
        handler.execute = AsyncMock(
            return_value=ActionResult(
                success=True,
                message="ok",
                update_notification=None,
            )
        )
        orch.action_handlers["redirect"] = handler

        with patch("app.services.notification.orchestrator.websocket_manager"):
            result = await orch.execute_action("notif-1", "act-1", "user-1", None)

        assert result.success is True
        [(saved_id, content)] = [call.args for call in storage.record_content.await_args_list]
        assert saved_id == "notif-1"
        assert content.actions is not None and content.actions[0].executed is True
        storage.update_notification.assert_not_awaited()

    async def test_successful_execution_with_update_notification(self) -> None:
        """When result.update_notification is set, an additional update + broadcast occurs."""
        storage = AsyncMock()
        action = _make_action(action_id="act-1")
        request = _make_request(actions=[action])
        record = _make_record(request=request)
        storage.get_notification.return_value = record

        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        handler = MagicMock()
        handler.action_type = "redirect"
        handler.can_handle.return_value = True
        handler.execute = AsyncMock(
            return_value=ActionResult(
                success=True,
                message="ok",
                update_notification=NotificationUpdate(status=NotificationStatus.READ),
            )
        )
        orch.action_handlers["redirect"] = handler

        with patch("app.services.notification.orchestrator.websocket_manager") as ws:
            ws.broadcast_to_user = AsyncMock()
            result = await orch.execute_action("notif-1", "act-1", "user-1", None)

        assert result.success is True
        storage.record_content.assert_awaited_once()
        storage.update_notification.assert_awaited_once_with(
            "notif-1", NotificationUpdate(status=NotificationStatus.READ)
        )
        ws.broadcast_to_user.assert_awaited_once()
        payload = ws.broadcast_to_user.call_args[0][1]
        assert payload == {
            "type": "notification.updated",
            "notification_id": "notif-1",
            "updates": {"status": "read"},
        }

    async def test_a_dated_update_reaches_the_websocket_as_json_text(self) -> None:
        read_at = datetime(2026, 12, 9, 10, 30, tzinfo=UTC)
        storage = AsyncMock()
        storage.get_notification.return_value = _make_record(
            request=_make_request(actions=[_make_action(action_id="act-1")])
        )
        orch = NotificationOrchestrator(email_renderers={}, storage=storage)
        handler = MagicMock()
        handler.action_type = "redirect"
        handler.can_handle.return_value = True
        handler.execute = AsyncMock(
            return_value=ActionResult(
                success=True,
                message="ok",
                update_notification=NotificationUpdate(
                    status=NotificationStatus.READ, read_at=read_at
                ),
            )
        )
        orch.action_handlers["redirect"] = handler

        with patch("app.services.notification.orchestrator.websocket_manager") as ws:
            ws.broadcast_to_user = AsyncMock()
            await orch.execute_action("notif-1", "act-1", "user-1", None)

        updates = ws.broadcast_to_user.call_args[0][1]["updates"]
        assert updates == {"status": "read", "read_at": "2026-12-09T10:30:00Z"}

    async def test_modal_action_fills_template_variables_in_props(self) -> None:
        """The real modal handler substitutes the notification, action and user ids into string props only."""
        storage = AsyncMock()
        action = NotificationAction(
            id="act-1",
            type=ActionType.MODAL,
            label="Open",
            style=ActionStyle.PRIMARY,
            config=ActionConfig(
                modal=ModalConfig(
                    component="ReviewModal",
                    props={
                        "href": "/n/{{notification_id}}/a/{{action_id}}?u={{user_id}}",
                        "count": 3,
                    },
                )
            ),
        )
        storage.get_notification.return_value = _make_record(
            request=_make_request(actions=[action])
        )
        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        with patch("app.services.notification.orchestrator.websocket_manager"):
            result = await orch.execute_action("notif-1", "act-1", "user-1", None)

        assert result.success is True
        assert result.data == {
            "modal_component": "ReviewModal",
            "modal_props": {"href": "/n/notif-1/a/act-1?u=user-1", "count": 3},
        }

    async def test_failed_execution_does_not_mark_action(self) -> None:
        """If the handler returns success=False, action is NOT marked as executed."""
        storage = AsyncMock()
        action = _make_action(action_id="act-1")
        request = _make_request(actions=[action])
        record = _make_record(request=request)
        storage.get_notification.return_value = record

        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        handler = MagicMock()
        handler.action_type = "redirect"
        handler.can_handle.return_value = True
        handler.execute = AsyncMock(return_value=ActionResult(success=False, message="nope"))
        orch.action_handlers["redirect"] = handler

        with patch("app.services.notification.orchestrator.websocket_manager"):
            result = await orch.execute_action("notif-1", "act-1", "user-1", None)

        assert result.success is False
        # update_notification should NOT have been called
        storage.update_notification.assert_not_awaited()
        assert action.executed is False


# ---------------------------------------------------------------------------
# mark_as_read
# ---------------------------------------------------------------------------


class TestMarkAsRead:
    """Tests for NotificationOrchestrator.mark_as_read."""

    async def test_marks_notification_as_read(self) -> None:
        """Updates status to READ and broadcasts a websocket event."""
        storage = AsyncMock()
        request = _make_request()
        record = _make_record(request=request, status=NotificationStatus.DELIVERED)
        storage.get_notification.return_value = record

        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        with patch("app.services.notification.orchestrator.websocket_manager") as ws:
            ws.broadcast_to_user = AsyncMock()
            await orch.mark_as_read("notif-1", "user-1")

        storage.update_notification.assert_awaited_once()
        call_args = storage.update_notification.call_args
        update = call_args[0][1]
        assert update.status == NotificationStatus.READ
        assert update.read_at is not None
        assert update.read_at.utcoffset() == timedelta(0)

        ws.broadcast_to_user.assert_awaited_once()
        payload = ws.broadcast_to_user.call_args[0][1]
        assert payload["type"] == "notification.read"

    async def test_returns_none_when_notification_not_found(self) -> None:
        """Returns None if the notification does not exist."""
        storage = AsyncMock()
        storage.get_notification.return_value = None

        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        result = await orch.mark_as_read("notif-1", "user-1")

        assert result is None
        storage.update_notification.assert_not_awaited()


# ---------------------------------------------------------------------------
# archive_notification
# ---------------------------------------------------------------------------


class TestArchiveNotification:
    """Tests for NotificationOrchestrator.archive_notification."""

    async def test_archives_notification(self) -> None:
        """Updates status to ARCHIVED and returns True."""
        storage = AsyncMock()
        request = _make_request()
        record = _make_record(request=request)
        storage.get_notification.return_value = record

        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        result = await orch.archive_notification("notif-1", "user-1")

        assert result is True
        call_args = storage.update_notification.call_args
        update = call_args[0][1]
        assert update.status == NotificationStatus.ARCHIVED

    async def test_returns_false_when_not_found(self) -> None:
        """Returns False when the notification does not exist."""
        storage = AsyncMock()
        storage.get_notification.return_value = None

        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        result = await orch.archive_notification("notif-1", "user-1")

        assert result is False
        storage.update_notification.assert_not_awaited()


# ---------------------------------------------------------------------------
# get_user_notifications / get_notification
# ---------------------------------------------------------------------------


class TestGetNotifications:
    """Tests for notification retrieval methods."""

    async def test_get_user_notifications_serializes_records(self) -> None:
        """get_user_notifications serializes each record via _serialize_notification."""
        storage = AsyncMock()
        records = [
            _make_record(request=_make_request(notification_id="n-1")),
            _make_record(request=_make_request(notification_id="n-2")),
        ]
        storage.get_user_notifications.return_value = records
        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        results = await orch.get_user_notifications("user-1")

        assert len(results) == 2
        assert results[0].id == "n-1"
        assert results[1].id == "n-2"

    async def test_get_user_notifications_passes_filters(self) -> None:
        """The filters object is forwarded to storage unchanged."""
        storage = AsyncMock()
        storage.get_user_notifications.return_value = []
        orch = NotificationOrchestrator(email_renderers={}, storage=storage)
        filters = NotificationListFilters(
            status=NotificationStatus.DELIVERED,
            limit=10,
            offset=5,
            channel_type=NotificationChannel.INAPP,
            notification_type=NotificationType.WARNING,
            source=NotificationSourceEnum.AI_REMINDER,
        )

        await orch.get_user_notifications("user-1", filters=filters)

        storage.get_user_notifications.assert_awaited_once_with("user-1", filters=filters)

    async def test_get_notification_returns_serialized(self) -> None:
        """get_notification returns a NotificationView for a found record."""
        storage = AsyncMock()
        record = _make_record()
        storage.get_notification.return_value = record
        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        result = await orch.get_notification("notif-1", "user-1")

        assert result is not None
        assert result.id == record.id

    async def test_get_notification_returns_none_when_not_found(self) -> None:
        """get_notification returns None when storage returns None."""
        storage = AsyncMock()
        storage.get_notification.return_value = None
        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        result = await orch.get_notification("notif-1", "user-1")

        assert result is None


# ---------------------------------------------------------------------------
# bulk_actions
# ---------------------------------------------------------------------------


class TestBulkActions:
    """Tests for NotificationOrchestrator.bulk_actions."""

    async def test_bulk_mark_read(self) -> None:
        """MARK_READ bulk action calls mark_as_read for each ID."""
        storage = AsyncMock()
        record = _make_record()
        storage.get_notification.return_value = record
        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        with patch("app.services.notification.orchestrator.websocket_manager") as ws:
            ws.broadcast_to_user = AsyncMock()
            results = await orch.bulk_actions(["n-1", "n-2"], "user-1", BulkActions.MARK_READ)

        assert results == {"n-1": True, "n-2": True}
        storage.get_notification.assert_any_await("n-1", "user-1")
        storage.get_notification.assert_any_await("n-2", "user-1")
        assert [c.args[0] for c in storage.update_notification.await_args_list] == ["n-1", "n-2"]

    async def test_bulk_archive(self) -> None:
        """ARCHIVE bulk action calls archive_notification for each ID."""
        storage = AsyncMock()
        record = _make_record()
        storage.get_notification.return_value = record
        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        results = await orch.bulk_actions(["n-1", "n-2"], "user-1", BulkActions.ARCHIVE)

        assert results == {"n-1": True, "n-2": True}
        storage.get_notification.assert_any_await("n-1", "user-1")
        storage.get_notification.assert_any_await("n-2", "user-1")
        assert [c.args[0] for c in storage.update_notification.await_args_list] == ["n-1", "n-2"]

    async def test_bulk_unknown_action_raises_instead_of_reporting_false(self) -> None:
        """Regression: an unknown action left success unbound and the per-ID except turned it into False."""
        storage = AsyncMock()
        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        with pytest.raises(AssertionError, match="unreachable"):
            await orch.bulk_actions(["n-1"], "user-1", MagicMock())

        storage.get_notification.assert_not_called()

    async def test_bulk_action_exception_returns_false(self) -> None:
        """If mark_as_read raises, that ID gets False and others continue."""
        storage = AsyncMock()
        call_count = 0

        async def mock_get(nid: str, uid: str) -> NotificationRecord | None:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise RuntimeError("db error")
            return _make_record()

        storage.get_notification.side_effect = mock_get
        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        with patch("app.services.notification.orchestrator.websocket_manager") as ws:
            ws.broadcast_to_user = AsyncMock()
            results = await orch.bulk_actions(["n-fail", "n-ok"], "user-1", BulkActions.MARK_READ)

        assert results["n-fail"] is False
        # n-ok should still succeed (or at least not crash)

    async def test_bulk_mark_read_not_found(self) -> None:
        """If mark_as_read returns None (not found), result is False."""
        storage = AsyncMock()
        storage.get_notification.return_value = None
        orch = NotificationOrchestrator(email_renderers={}, storage=storage)

        results = await orch.bulk_actions(["n-missing"], "user-1", BulkActions.MARK_READ)

        assert results["n-missing"] is False


# ---------------------------------------------------------------------------
# _serialize_notification
# ---------------------------------------------------------------------------


class TestSerializeNotification:
    """Tests for the _serialize_notification helper."""

    async def test_full_serialization(self) -> None:
        """All expected keys are present in the serialized output."""
        action = _make_action(action_id="a-1")
        request = _make_request(actions=[action])
        record = _make_record(request=request, status=NotificationStatus.DELIVERED)
        record.delivered_at = datetime.now(UTC)
        record.read_at = datetime.now(UTC)
        record.channels = [
            ChannelDeliveryStatus(
                channel_type=NotificationChannel.INAPP,
                status=NotificationStatus.DELIVERED,
                delivered_at=datetime.now(UTC),
            )
        ]

        orch = NotificationOrchestrator(email_renderers={}, storage=MagicMock())
        data = orch._serialize_notification(record).model_dump(mode="json")

        assert data["id"] == record.id
        assert data["user_id"] == record.user_id
        assert data["status"] == "delivered"
        assert data["delivered_at"] is not None
        assert data["read_at"] is not None
        assert data["content"]["title"] == "Test Notification"
        assert data["content"]["body"] == "This is a test body"
        assert len(data["content"]["actions"]) == 1
        assert data["content"]["actions"][0]["id"] == "a-1"
        assert data["source"] == NotificationSourceEnum.AI_TODO_ADDED.value
        assert data["type"] == NotificationType.INFO.value
        assert data["details"] == {"kind": "todo", "todo_id": "todo-1"}
        assert len(data["channels"]) == 1
        assert data["channels"][0]["channel_type"] == "inapp"

    async def test_serialization_with_no_dates(self) -> None:
        """Null dates serialize to None."""
        record = _make_record()
        record.delivered_at = None
        record.read_at = None

        orch = NotificationOrchestrator(email_renderers={}, storage=MagicMock())
        data = orch._serialize_notification(record).model_dump(mode="json")

        assert data["delivered_at"] is None
        assert data["read_at"] is None

    async def test_serialization_with_no_actions(self) -> None:
        """Notification with no actions serializes to empty actions list."""
        request = _make_request(actions=None)
        record = _make_record(request=request)

        orch = NotificationOrchestrator(email_renderers={}, storage=MagicMock())
        data = orch._serialize_notification(record).model_dump(mode="json")

        assert data["content"]["actions"] == []

    async def test_serialization_with_empty_channels(self) -> None:
        """Notification with no channel statuses has empty channels list."""
        record = _make_record()
        record.channels = []

        orch = NotificationOrchestrator(email_renderers={}, storage=MagicMock())
        data = orch._serialize_notification(record).model_dump(mode="json")

        assert data["channels"] == []


TELEGRAM = ChatChannel(source=ConversationSource.TELEGRAM, platform_user_id="tg-1")
IMESSAGE = ChatChannel(source=ConversationSource.IMESSAGE, platform_user_id="im-1")
ORCHESTRATOR = "app.services.notification.orchestrator"


class TestRouting:
    """Channels are chosen once: the inbox and the one chat app the user is reached on, wherever the fact began; push only for an approval."""

    @pytest.mark.parametrize(
        ("target", "set_in", "expected"),
        [
            # Priority is iMessage, reminder set in Telegram: iMessage only.
            (IMESSAGE, ConversationSource.TELEGRAM, ["inapp", "imessage"]),
            # Set in iMessage: iMessage once.
            (IMESSAGE, ConversationSource.IMESSAGE, ["inapp", "imessage"]),
            # Set on the web: the chat app only, no second copy in the web chat.
            (TELEGRAM, ConversationSource.WEB, ["inapp", "telegram"]),
            # Set in the chat the resolver picked: that chat once.
            (TELEGRAM, ConversationSource.TELEGRAM, ["inapp", "telegram"]),
            # No chat app linked: the inbox alone.
            (InApp(), ConversationSource.TELEGRAM, ["inapp"]),
            (InApp(), None, ["inapp"]),
        ],
    )
    async def test_a_fact_reaches_the_one_chat_the_resolver_picks_wherever_it_began(
        self, target: ProactiveTarget, set_in: ConversationSource | None, expected: list[str]
    ) -> None:
        request = _make_request().model_copy(
            update={"channels": [], "conversation_id": f"conv-in-{set_in}"}
        )
        with patch(
            f"{ORCHESTRATOR}.resolve_proactive_target", AsyncMock(return_value=target)
        ) as resolve:
            channels, routed = await NotificationOrchestrator(
                email_renderers={}, storage=MagicMock()
            )._route(request)

        assert (channels, routed) == (expected, target)
        resolve.assert_awaited_once_with("user-1", skip_phone=False)

    async def test_named_channels_are_sent_as_named_and_nothing_is_resolved(self) -> None:
        request = _make_request(channels=[ChannelConfig(channel_type=NotificationChannel.INAPP)])
        with patch(f"{ORCHESTRATOR}.resolve_proactive_target", AsyncMock()) as resolve:
            channels, routed = await NotificationOrchestrator(
                email_renderers={}, storage=MagicMock()
            )._route(request)

        assert (channels, routed) == (["inapp"], None)
        resolve.assert_not_awaited()

    async def test_news_goes_to_the_phone_alone_when_the_user_is_reached_there(self) -> None:
        routed = _make_request(channels=[]).model_copy(
            update={"details": TodoNotification(kind=NotificationKind.TODO, todo_id=None)}
        )
        orchestrator = NotificationOrchestrator(email_renderers={}, storage=MagicMock())
        with patch(
            f"{ORCHESTRATOR}.resolve_proactive_target", AsyncMock(return_value=Phone())
        ) as resolve:
            assert await orchestrator._route(routed) == (["inapp", "mobile"], Phone())
        # A phone that can take the news is never passed over.
        resolve.assert_awaited_once_with("user-1", skip_phone=False)

    @pytest.mark.parametrize("next_place", [TELEGRAM, InApp()], ids=["chat-app", "app-only"])
    async def test_news_the_phone_cannot_take_goes_to_the_next_place(
        self, next_place: ProactiveTarget
    ) -> None:
        """A sender that names no kind of news has nothing a phone could show, and must not go quiet for it."""

        async def resolve(user_id: str, *, skip_phone: bool = False) -> ProactiveTarget:
            assert user_id == "user-1"
            return next_place if skip_phone else Phone()

        orchestrator = NotificationOrchestrator(email_renderers={}, storage=MagicMock())
        with patch(f"{ORCHESTRATOR}.resolve_proactive_target", resolve):
            channels, routed = await orchestrator._route(
                _make_request().model_copy(update={"channels": [], "details": None})
            )

        assert channels == list(dict.fromkeys(["inapp", next_place.channel]))
        assert routed == next_place

    async def test_an_approval_named_for_the_phone_reaches_no_chat_app(self) -> None:
        named = _make_request(channels=[ChannelConfig(channel_type="mobile")]).model_copy(
            update={"details": TodoNotification(kind=NotificationKind.TODO, todo_id=None)}
        )
        orchestrator = NotificationOrchestrator(email_renderers={}, storage=MagicMock())
        with patch(f"{ORCHESTRATOR}.resolve_proactive_target", AsyncMock(return_value=TELEGRAM)):
            assert await orchestrator._route(named) == (["mobile"], None)

    async def test_a_failed_lookup_still_reaches_the_inbox(self) -> None:
        request = _make_request().model_copy(update={"channels": []})
        with patch(
            f"{ORCHESTRATOR}.resolve_proactive_target",
            AsyncMock(side_effect=ConnectionError("down")),
        ):
            channels, routed = await NotificationOrchestrator(
                email_renderers={}, storage=MagicMock()
            )._route(request)

        assert (channels, routed) == (["inapp"], InApp())


class TestNotifyNextPlace:
    """News no phone took goes once to where the user is reached now."""

    @pytest.mark.parametrize(
        ("target", "sent_on"),
        [(TELEGRAM, ["telegram"]), (InApp(), None)],
        ids=["chat-app", "app-only"],
    )
    async def test_it_goes_to_a_chat_app_and_never_back_to_the_phone(
        self, target: ProactiveTarget, sent_on: list[str] | None
    ) -> None:
        request = _make_request(channels=[ChannelConfig(channel_type="mobile")])
        storage = MagicMock(
            get_notification=AsyncMock(return_value=MagicMock(original_request=request))
        )
        orchestrator = NotificationOrchestrator(email_renderers={}, storage=storage)
        with (
            patch(
                f"{ORCHESTRATOR}.resolve_proactive_target", AsyncMock(return_value=target)
            ) as resolve,
            patch.object(
                orchestrator, "notify", AsyncMock(return_value=Notified(MagicMock(), None))
            ) as notify,
        ):
            await orchestrator.notify_next_place("n1", "u1")

        storage.get_notification.assert_awaited_once_with("n1", "u1")
        resolve.assert_awaited_once_with(request.user_id, skip_phone=True)
        channels = [
            [channel.channel_type for channel in call.args[0].channels]
            for call in notify.await_args_list
        ]
        assert channels == ([] if sent_on is None else [sent_on])
        assert all(call.args[0].id == request.id for call in notify.await_args_list)

    async def test_a_notification_the_user_deleted_goes_nowhere(self) -> None:
        storage = MagicMock(get_notification=AsyncMock(return_value=None))
        orchestrator = NotificationOrchestrator(email_renderers={}, storage=storage)
        with (
            patch(f"{ORCHESTRATOR}.resolve_proactive_target", AsyncMock(return_value=TELEGRAM)),
            patch.object(orchestrator, "notify", AsyncMock()) as notify,
        ):
            await orchestrator.notify_next_place("n1", "u1")

        notify.assert_not_awaited()


class TestNotifyWhenThePhoneFails:
    """A phone that takes nothing at once, with no job left to notice, must not leave the news in the inbox alone."""

    @staticmethod
    async def _notify(
        phone: ChannelDeliveryStatus, *, next_place: ProactiveTarget, named: bool = False
    ) -> tuple[Notified, list[tuple[str, ...]]]:
        request = _make_request(
            channels=[ChannelConfig(channel_type=NotificationChannel.MOBILE)] if named else []
        )
        orchestrator = NotificationOrchestrator(email_renderers={}, storage=MagicMock())
        claims: list[tuple[str, ...]] = []

        async def claim(_: NotificationRequest, channels: list[str]) -> list[str]:
            claims.append(tuple(channels))
            return channels

        async def route(asked: NotificationRequest) -> tuple[list[str], ProactiveTarget | None]:
            if asked.channels:
                return [channel.channel_type for channel in asked.channels], None
            return ["mobile"], Phone()

        async def deliver(_: NotificationRequest, adapter: str) -> ChannelDeliveryStatus:
            if adapter == "mobile":
                return phone
            return ChannelDeliveryStatus(
                channel_type=NotificationChannel.TELEGRAM, status=NotificationStatus.DELIVERED
            )

        with (
            patch.object(
                orchestrator, "channel_adapters", {"mobile": "mobile", "telegram": "telegram"}
            ),
            patch.object(orchestrator, "_route", route),
            patch.object(orchestrator, "_claim", claim),
            patch.object(orchestrator, "_deliver_via_channel", deliver),
            patch.object(
                orchestrator, "_record_outcomes", AsyncMock(return_value=_make_record(request))
            ),
            patch(
                f"{ORCHESTRATOR}.resolve_proactive_target", AsyncMock(return_value=next_place)
            ) as resolve,
        ):
            notified = await orchestrator.notify(request)
        for call in resolve.await_args_list:
            assert call == mock_call(request.user_id, skip_phone=True)
        return notified, claims

    @pytest.mark.parametrize("skipped", [True, False], ids=["no-phone-left", "failed"])
    async def test_the_news_goes_to_the_next_chat_app(self, skipped: bool) -> None:
        phone = ChannelDeliveryStatus(
            channel_type=NotificationChannel.MOBILE,
            status=NotificationStatus.FAILED,
            skipped=skipped,
        )
        notified, claims = await self._notify(phone, next_place=TELEGRAM)
        assert (notified.target, claims) == (TELEGRAM, [("mobile",), ("telegram",)])

    async def test_with_no_chat_app_it_stays_in_the_inbox(self) -> None:
        phone = ChannelDeliveryStatus(
            channel_type=NotificationChannel.MOBILE, status=NotificationStatus.FAILED
        )
        notified, claims = await self._notify(phone, next_place=InApp())
        assert (notified.target, claims) == (Phone(), [("mobile",)])

    @pytest.mark.parametrize(
        ("status", "named"),
        [(NotificationStatus.DELIVERED, False), (NotificationStatus.FAILED, True)],
        ids=["the-phone-has-it", "asked-for-by-name"],
    )
    async def test_it_goes_nowhere_else(self, status: NotificationStatus, named: bool) -> None:
        phone = ChannelDeliveryStatus(channel_type=NotificationChannel.MOBILE, status=status)
        _, claims = await self._notify(phone, next_place=TELEGRAM, named=named)
        assert claims == [("mobile",)]


class TestNotifyHeld:
    """Whether a send held the message for quiet hours is what this call's own sends did, never a stored claim."""

    @pytest.mark.parametrize(
        ("claimed", "status", "held"),
        [
            (["telegram"], NotificationStatus.PENDING, True),
            (["telegram"], NotificationStatus.DELIVERED, False),
            # A retry that claimed nothing found an unfinished claim, not a scheduled delivery.
            ([], NotificationStatus.PENDING, False),
        ],
        ids=["held-by-this-send", "delivered", "unfinished-claim-left-by-an-earlier-attempt"],
    )
    async def test_a_send_is_held_only_when_one_of_its_own_channels_held_it(
        self, claimed: list[str], status: NotificationStatus, held: bool
    ) -> None:
        request = _make_request(channels=[ChannelConfig(channel_type=NotificationChannel.TELEGRAM)])
        orchestrator = NotificationOrchestrator(email_renderers={}, storage=MagicMock())
        orchestrator.channel_adapters[NotificationChannel.TELEGRAM] = MagicMock()
        record = _make_record(request)
        outcomes = [
            ChannelDeliveryStatus(channel_type=NotificationChannel.TELEGRAM, status=status)
            for _ in claimed
        ]
        with (
            patch.object(orchestrator, "_route", AsyncMock(return_value=(["telegram"], TELEGRAM))),
            patch.object(orchestrator, "_claim", AsyncMock(return_value=claimed)),
            patch.object(orchestrator, "_deliver_via_channel", AsyncMock(side_effect=outcomes)),
            patch.object(orchestrator, "_record_outcomes", AsyncMock(return_value=record)),
        ):
            notified = await orchestrator.notify(request)

        assert (notified.record, notified.target, notified.held) == (record, TELEGRAM, held)
