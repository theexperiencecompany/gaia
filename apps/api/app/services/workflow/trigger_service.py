"""
What tasks listen to in the user's apps: the events there are, and asking for them.

Provides high-level trigger operations that delegate to provider-specific handlers.
Handles Composio trigger reference counting to prevent premature deletion.
"""

from collections.abc import Mapping

from app.config.oauth_config import all_integrations
from app.constants.log_tags import LogTag
from app.db.repositories.task_triggers import task_trigger_repository
from app.models.trigger_config import WorkflowTriggerResponse
from app.models.workflow_models import TriggerConfig
from app.services.triggers import get_handler_by_name
from app.utils.exceptions import TriggerRegistrationError
from shared.py.wide_events import log


def build_trigger_config(trigger_name: str, config: Mapping[str, object] | None) -> TriggerConfig:
    """Build the TriggerConfig a handler expects from a trigger's own settings.

    config carries the registration-time knobs the payload cannot express (a calendar's
    minutes_before_start, a Slack channel id). The discriminated union keys on trigger_name,
    so it is stamped into both halves.
    """
    return TriggerConfig.model_validate(
        {
            "trigger_name": trigger_name,
            "trigger_data": {**(config or {}), "trigger_name": trigger_name},
        }
    )


class TriggerService:
    """The events apps can send, and asking an app for them or letting them go.

    Delegates to provider-specific handlers for actual registration/unregistration.
    Handles reference counting for shared Composio triggers.
    """

    @staticmethod
    async def get_all_workflow_triggers() -> list[WorkflowTriggerResponse]:
        """
        Get all available task triggers from OAuth integrations.

        Returns a list of trigger schemas for frontend configuration UI.
        """
        triggers = []

        for integration in all_integrations():
            for trigger_config in integration.associated_triggers:
                if trigger_config.trigger_schema:
                    schema = trigger_config.trigger_schema
                    triggers.append(
                        WorkflowTriggerResponse(
                            slug=schema.slug,
                            composio_slug=schema.composio_slug,
                            name=schema.name,
                            description=schema.description,
                            provider=integration.provider,
                            integration_id=integration.id,
                            config_schema=schema.config_schema,
                        )
                    )

        return triggers

    @staticmethod
    async def get_triggers_safe_to_delete(trigger_ids: list[str]) -> list[str]:
        """Return the trigger ids no task listens through any more.

        Composio upserts identical configs onto one trigger instance, so two tasks can share an id.
        """
        safe_to_delete = []
        for trigger_id in trigger_ids:
            try:
                count = await task_trigger_repository.count_provider_references(trigger_id)
            except Exception as e:
                # Can't verify, so it stays: an orphaned instance costs less than a deaf task.
                log.error(
                    f"{LogTag.WORKFLOW} Error checking trigger references for",
                    trigger_id=trigger_id,
                    error=str(e),
                    error_type=type(e).__name__,
                )
                continue
            if count == 0:
                safe_to_delete.append(trigger_id)
        return safe_to_delete

    @staticmethod
    async def register_triggers(
        user_id: str,
        owner_id: str,
        trigger_name: str,
        trigger_config: TriggerConfig,
    ) -> list[str]:
        """Register triggers for a task.

        Returns the registered Composio trigger IDs (may be empty on success, e.g.
        account-level Gmail has no IDs of its own). Raises TriggerRegistrationError
        when the handler is missing or fails, so an empty result never stands for a failure.
        """
        handler = get_handler_by_name(trigger_name)
        if not handler:
            raise TriggerRegistrationError(
                f"No handler found for trigger: {trigger_name}", trigger_name
            )
        try:
            return await handler.register(user_id, owner_id, trigger_name, trigger_config)
        except (TypeError, TriggerRegistrationError):
            raise
        except Exception as e:
            raise TriggerRegistrationError(
                f"Error registering triggers: {type(e).__name__}: {e!s}", trigger_name
            ) from e

    @staticmethod
    async def unregister_triggers(
        user_id: str,
        trigger_name: str,
        trigger_ids: list[str],
    ) -> bool:
        """Unregister triggers using the appropriate handler.

        Only deletes a trigger from Composio when no task still listens through it.
        """
        if not trigger_ids:
            return True

        handler = get_handler_by_name(trigger_name)
        if not handler:
            log.error(
                f"{LogTag.WORKFLOW} No handler found for trigger",
                trigger_name=trigger_name,
                user_id=user_id,
            )
            return False

        try:
            # Filter to only triggers safe to delete
            safe_to_delete = await TriggerService.get_triggers_safe_to_delete(trigger_ids)

            if not safe_to_delete:
                log.info(
                    f"{LogTag.WORKFLOW} No triggers safe to delete - another task still listens through each",
                    trigger_ids_count=len(trigger_ids),
                )
                return True

            if len(safe_to_delete) < len(trigger_ids):
                log.info(
                    f"{LogTag.WORKFLOW} Only of triggers are safe to delete (others still referenced)",
                    safe_to_delete_count=len(safe_to_delete),
                    trigger_ids_count=len(trigger_ids),
                )

            return await handler.unregister(user_id, safe_to_delete)
        except Exception as e:
            log.error(
                f"{LogTag.WORKFLOW} Error unregistering triggers",
                error=str(e),
                error_type=type(e).__name__,
                user_id=user_id,
            )
            return False
