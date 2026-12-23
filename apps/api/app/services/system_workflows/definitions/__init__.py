"""The tasks GAIA sets up for an integration, by integration id.

The one registry both provisioning and the comms prompt read: what gets made on connect is
exactly what GAIA describes to the user.
"""

from collections.abc import Callable

from app.models.playbook_models import PlaybookBody
from app.services.system_workflows.behaviour import SystemTask
from app.services.system_workflows.definitions.calendar import (
    CALENDAR_SYSTEM_RECIPES,
    CALENDAR_SYSTEM_TASKS,
)

SYSTEM_TASKS_BY_INTEGRATION: dict[str, tuple[SystemTask, ...]] = {
    "googlecalendar": CALENDAR_SYSTEM_TASKS,
}

#: The playbook each system task ships with, by its key.
SYSTEM_RECIPES: dict[str, Callable[[], PlaybookBody]] = {**CALENDAR_SYSTEM_RECIPES}
