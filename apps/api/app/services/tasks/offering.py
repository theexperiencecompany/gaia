"""Offering to take something off a to-do the user wrote: one small model call when it is made."""

from pydantic import BaseModel, Field

from app.agents.llm.client import StructuredCallOptions, ainvoke_structured, metered_config
from app.agents.prompts.task_prompts import TASK_OFFER_PROMPT
from app.constants.integrations import IntegrationStatus
from app.constants.tasks import TASK_OFFER_MAX_CHARS, TaskAssignee
from app.db.repositories.tasks import task_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.unit_of_work import unit_of_work
from app.models.outbox_models import TaskOffer
from app.models.task_models import TaskDocument, TaskUpdate
from app.services.hil.utils import untrusted_fence
from app.services.tasks.keeping_up import state_changed

_DETAILS_MAX_CHARS = 2000


class _Reading(BaseModel):
    offer: str | None = Field(description="The one thing GAIA would do, or null")


async def offer_help(owed: TaskOffer) -> None:
    """Put on a to-do the one thing GAIA could do of it, if there is one."""
    task = await task_repository.get(owed.task_id, user_id=owed.user_id)
    if task is None or not _wants_an_offer(task):
        return
    reading = await ainvoke_structured(
        _Reading,
        TASK_OFFER_PROMPT.format(
            apps=await _connected_apps(owed.user_id),
            fence=untrusted_fence(),
            title=task.title,
            details=(task.body or "")[:_DETAILS_MAX_CHARS],
        ),
        label="task_offer",
        config=metered_config(owed.user_id),
        options=StructuredCallOptions(schema_held=True),
    )
    offer = (reading.offer or "").strip()
    if offer and len(offer) <= TASK_OFFER_MAX_CHARS:
        await _put(task, offer)


async def _connected_apps(user_id: str) -> str:
    apps = await user_integration_repository.list_for_user(user_id)
    connected = [app.integration_id for app in apps if app.status is IntegrationStatus.CONNECTED]
    return ", ".join(sorted(connected)) or "none"


def _wants_an_offer(task: TaskDocument) -> bool:
    return (
        task.assignee is TaskAssignee.USER
        and not task.is_reminder
        and task.completed_at is None
        and task.suggestion is None
    )


@unit_of_work
async def _put(read: TaskDocument, offer: str) -> None:
    """Keep the offer, unless the to-do was reworded, done or handed over while it was read."""
    task = await task_repository.lock(read.id, user_id=read.user_id)
    if task is None or not _wants_an_offer(task):
        return
    if (task.title, task.body) != (read.title, read.body):
        return
    await task_repository.update(task.id, user_id=task.user_id, update=TaskUpdate(suggestion=offer))
    state_changed(task.user_id)
