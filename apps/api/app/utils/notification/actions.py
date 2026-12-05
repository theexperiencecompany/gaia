from abc import ABC, abstractmethod
from collections.abc import Mapping
from datetime import UTC, datetime

from fastapi import Request
import httpx

from app.constants.log_tags import LogTag
from app.models.notification.notification_models import (
    ActionResult,
    ActionType,
    NotificationAction,
    NotificationRecord,
    NotificationStatus,
    NotificationUpdate,
)
from shared.py.wide_events import log


class ActionHandler(ABC):
    """Base class for all action handlers."""

    @property
    @abstractmethod
    def action_type(self) -> str:
        pass

    @abstractmethod
    def can_handle(self, action: NotificationAction) -> bool:
        pass

    @abstractmethod
    async def execute(
        self,
        action: NotificationAction,
        notification: NotificationRecord,
        user_id: str,
        request: Request | None,
    ) -> ActionResult:
        pass


# Action Handlers
class ApiCallActionHandler(ActionHandler):
    """Handler for API call actions."""

    @property
    def action_type(self) -> str:
        return "api_call"

    def can_handle(self, action: NotificationAction) -> bool:
        return action.type == ActionType.API_CALL and action.config.api_call is not None

    async def execute(
        self,
        action: NotificationAction,
        notification: NotificationRecord,
        user_id: str,
        request: Request | None,
    ) -> ActionResult:
        api_config = action.config.api_call
        log.set(user={"id": user_id})
        log.set_ns("notification", operation="dispatch", notification_id=notification.id)
        log.info(f"{LogTag.NOTIFICATION} Resolved API call action config", api_config=api_config)

        if api_config is None:
            log.error(
                f"{LogTag.NOTIFICATION} API call configuration missing for action in notification",
                id=action.id,
                user_id=user_id,
            )
            return ActionResult(
                success=False,
                message="API call configuration is missing",
                error_code="CONFIG_ERROR",
            )

        try:
            # Prepare headers with authentication
            headers = {
                "Content-Type": "application/json",
                "X-User-ID": user_id,
                "X-Notification-ID": notification.id,
                **(api_config.headers or {}),
            }

            details = notification.original_request.details
            # Prepare payload with context
            payload = {
                **(api_config.payload or {}),
                "user_id": user_id,
                "notification_id": notification.id,
                "action_id": action.id,
                "details": (
                    details.model_dump(mode="json")  # pragma: no mutate — details are JSON-native
                    if details
                    else None
                ),
            }

            # If the action is internal, use the request base URL
            if request and api_config.is_internal:
                base_url = request.base_url
                api_config.endpoint = f"{base_url}{api_config.endpoint.lstrip('/')}"

            async with httpx.AsyncClient() as client:
                response = await client.request(
                    method=api_config.method,
                    url=api_config.endpoint,
                    headers=headers,
                    json=payload,
                    timeout=30.0,
                    cookies=(request.cookies if request and api_config.is_internal else None),
                )

                response.raise_for_status()
                result_data = response.json() if response.content else {}

                return ActionResult(
                    success=True,
                    message=api_config.success_message or "Action completed successfully",
                    data=result_data,
                    update_notification=NotificationUpdate(status=NotificationStatus.ARCHIVED),
                    update_action={
                        "executed": True,
                        "executed_at": datetime.now(UTC).isoformat(),
                    },
                )

        except httpx.HTTPError as e:
            log.error(
                f"{LogTag.NOTIFICATION} API call failed for action in notification",
                id=action.id,
                error=str(e),
                error_type=type(e).__name__,
                user_id=user_id,
            )
            return ActionResult(
                success=False,
                message=api_config.error_message or f"API call failed: {e!s}",
                error_code="API_ERROR",
            )
        except Exception as e:
            log.error(
                f"{LogTag.NOTIFICATION} Unexpected error during API call for action in notification",
                id=action.id,
                error=str(e),
                error_type=type(e).__name__,
                user_id=user_id,
            )
            return ActionResult(
                success=False,
                message=api_config.error_message or f"Unexpected error: {e!s}",
                error_code="UNKNOWN_ERROR",
            )


class RedirectActionHandler(ActionHandler):
    """Handler for redirect actions (client-side)."""

    @property
    def action_type(self) -> str:
        return "redirect"

    def can_handle(self, action: NotificationAction) -> bool:
        return action.type == ActionType.REDIRECT and action.config.redirect is not None

    async def execute(
        self,
        action: NotificationAction,
        notification: NotificationRecord,  # noqa: ARG002 -- framework contract
        user_id: str,
        request: Request | None,  # noqa: ARG002 -- framework contract
    ) -> ActionResult:
        redirect_config = action.config.redirect

        if redirect_config is None:
            log.error(
                f"{LogTag.NOTIFICATION} Redirect configuration missing for action in notification",
                id=action.id,
                user_id=user_id,
            )
            return ActionResult(
                success=False,
                message="Redirect configuration is missing",
                error_code="CONFIG_ERROR",
            )

        return ActionResult(
            success=True,
            message="Redirecting...",
            data={
                "redirect_url": redirect_config.url,
                "open_in_new_tab": redirect_config.open_in_new_tab,
            },
            update_notification=(
                NotificationUpdate(status=NotificationStatus.READ)
                if redirect_config.close_notification
                else None
            ),
        )


class ModalActionHandler(ActionHandler):
    """Handler for modal actions (client-side)."""

    @property
    def action_type(self) -> str:
        return "modal"

    def can_handle(self, action: NotificationAction) -> bool:
        return action.type == ActionType.MODAL and action.config.modal is not None

    async def execute(
        self,
        action: NotificationAction,
        notification: NotificationRecord,
        user_id: str,
        request: Request | None,  # noqa: ARG002 -- framework contract
    ) -> ActionResult:
        modal_config = action.config.modal

        if modal_config is None:
            log.error(
                f"{LogTag.NOTIFICATION} Modal configuration missing for action in notification",
                id=action.id,
                user_id=user_id,
            )
            return ActionResult(
                success=False,
                message="Modal configuration is missing",
                error_code="CONFIG_ERROR",
            )

        # Process template variables in modal props
        processed_props = self._process_template_variables(
            modal_config.props, notification.id, action.id, user_id
        )

        return ActionResult(
            success=True,
            message="Modal action executed successfully",
            data={
                "modal_component": modal_config.component,
                "modal_props": processed_props,
            },
            update_action={
                "executed": True,
                "executed_at": datetime.now(UTC).isoformat(),
            },
        )

    def _process_template_variables(
        self, props: Mapping[str, object], notification_id: str, action_id: str, user_id: str
    ) -> dict[str, object]:
        """Substitute {{notification_id}}-style placeholders in modal props.

        Props stay an open mapping: they are the arbitrary payload a modal
        component declares for itself (ModalConfig.props), with no fixed key
        set to model.
        """
        if not props:
            return {}

        processed_props: dict[str, object] = {}
        template_map = {
            "{{notification_id}}": notification_id,
            "{{action_id}}": action_id,
            "{{user_id}}": user_id,
        }

        for key, value in props.items():
            if isinstance(value, str):
                # Replace template variables
                for template, replacement in template_map.items():
                    if template in value:
                        value = value.replace(template, replacement)
                processed_props[key] = value
            else:
                processed_props[key] = value

        return processed_props
