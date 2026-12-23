"""Todoist trigger handler."""

from typing import Any, ClassVar, override

from app.constants.log_tags import LogTag
from app.db.repositories.workflows import workflow_repository
from app.models.trigger_configs import TodoistNewTaskCreatedConfig
from app.models.workflow_models import TriggerConfig, Workflow
from app.services.triggers.base import TriggerHandler
from app.utils.exceptions import TriggerRegistrationError
from shared.py.wide_events import log


class TodoistTriggerHandler(TriggerHandler):
    """Handler for Todoist triggers."""

    SUPPORTED_TRIGGERS: ClassVar[list[str]] = ["todoist_new_task_created"]

    SUPPORTED_EVENTS: ClassVar[set[str]] = {"TODOIST_NEW_TASK_CREATED"}

    TRIGGER_TO_COMPOSIO: ClassVar[dict[str, str]] = {
        "todoist_new_task_created": "TODOIST_NEW_TASK_CREATED",
    }

    @property
    @override
    def trigger_names(self) -> list[str]:
        return self.SUPPORTED_TRIGGERS

    @property
    @override
    def event_types(self) -> set[str]:
        return self.SUPPORTED_EVENTS

    @override
    async def register(
        self,
        user_id: str,
        _owner_id: str,
        trigger_name: str,
        trigger_config: TriggerConfig,
    ) -> list[str]:
        """Register Todoist triggers.

        Raises:
            TriggerRegistrationError: If trigger registration fails
        """
        composio_slug = self.TRIGGER_TO_COMPOSIO.get(trigger_name)
        if not composio_slug:
            raise TriggerRegistrationError(
                f"Unknown Todoist trigger: {trigger_name}",
                trigger_name,
            )

        trigger_data = trigger_config.trigger_data

        # Validate trigger_data type if provided
        if trigger_data is not None and not isinstance(trigger_data, TodoistNewTaskCreatedConfig):
            raise TypeError(
                f"Expected TodoistNewTaskCreatedConfig for trigger '{trigger_name}', "
                f"but got {type(trigger_data).__name__}"
            )

        # No config needed for Todoist new task trigger
        composio_trigger_config: dict[str, Any] = {}

        # Use the base class helper for consistent error handling
        return await self._register_triggers_parallel(
            user_id=user_id,
            trigger_name=trigger_name,
            configs=[composio_trigger_config],
            composio_slug=composio_slug,
        )

    @override
    async def find_workflows(
        self, event_type: str, trigger_id: str, _data: dict[str, object]
    ) -> list[Workflow]:
        """Find workflows matching a Todoist trigger event."""
        log.set_ns("trigger", integration_id="todoist", trigger_type=event_type)
        try:
            workflows: list[Workflow] = []
            workflows.extend(await workflow_repository.find_active_by_composio_trigger(trigger_id))
            return workflows

        except Exception as e:
            log.error(
                f"{LogTag.TRIGGER} Error finding workflows for trigger",
                trigger_id=trigger_id,
                error=str(e),
                error_type=type(e).__name__,
            )
            return []


todoist_trigger_handler = TodoistTriggerHandler()
