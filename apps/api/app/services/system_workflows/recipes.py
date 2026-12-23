"""Store the playbook a task GAIA sets up ships with, so its first run replays.

The recipe is stored like any written playbook: hashed against the task it was stored for, so a
user's edit retires it exactly as it retires one the agent wrote.
"""

from datetime import UTC, datetime

from app.db.repositories.playbooks import playbook_repository
from app.models.playbook_models import PlaybookDocument
from app.models.task_models import TaskDocument
from app.services.system_workflows.definitions import SYSTEM_RECIPES
from app.services.workflow.playbook.task_hash import task_hash
from shared.py.wide_events import log


async def install_recipe(task: TaskDocument) -> PlaybookDocument | None:
    """Store the recipe a task ships with as its playbook; None when it ships none."""
    recipe = SYSTEM_RECIPES.get(task.system_key) if task.system_key is not None else None
    if recipe is None:
        return None
    body = recipe()
    now = datetime.now(UTC)
    stored = await playbook_repository.upsert_for_task(
        PlaybookDocument(
            task_id=task.id,
            user_id=task.user_id,
            task_hash=task_hash(task.title, task.body),
            created_at=now,
            updated_at=now,
            description=body.description,
            steps=body.steps,
        )
    )
    log.set_ns("system_tasks", recipe_installed=task.system_key, playbook_id=stored.playbook_id)
    return stored
