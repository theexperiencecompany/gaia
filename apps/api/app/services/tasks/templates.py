"""Templates: tasks people copy from Explore, and publishing one of your own."""

from collections.abc import Sequence
from datetime import UTC, datetime

from pydantic import JsonValue, TypeAdapter

from app.config.oauth_config import get_integration_by_id
from app.constants.tasks import (
    IDEAS_LOOKED_AT,
    IDEAS_SHOWN,
    TaskAssignee,
    TaskOrigin,
    TriggerKind,
    TriggerSetter,
)
from app.db.repositories.task_templates import task_template_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_models import TaskDocument, TaskExtras, TaskTriggerDocument
from app.models.task_template_models import TaskTemplateDocument, TaskTemplateUpdate
from app.schemas.task_templates import (
    TaskTemplateListResponse,
    TaskTemplateResponse,
    TemplateApp,
    TemplateTrigger,
)
from app.schemas.tasks import TaskCreateRequest, TriggerInput
from app.services.integrations.user_integrations import get_connected_integration_ids
from app.services.storage._vfs_common import folder_name
from app.services.tasks.errors import rule_broken, template_not_found
from app.services.tasks.making import make_task
from app.services.tasks.reading import require_task
from app.utils.general_utils import clip_text

_TRIGGER: TypeAdapter[TriggerInput] = TypeAdapter(TriggerInput)
_SUMMARY_MAX_CHARS = 200


async def list_templates(
    *, is_featured: bool | None, integration_id: str | None, limit: int, offset: int
) -> TaskTemplateListResponse:
    """Return a page of Explore, or of the templates that use one app."""
    templates = await task_template_repository.page(
        is_featured=is_featured, integration_id=integration_id, limit=limit, offset=offset
    )
    return TaskTemplateListResponse(
        templates=await shown(templates),
        total=await task_template_repository.count_wanted(
            is_featured=is_featured, integration_id=integration_id
        ),
    )


async def ideas_for(user_id: str) -> list[TaskTemplateResponse]:
    """Return a few of GAIA's own templates that work with the user's apps, each for another app.

    None for somebody who has given GAIA a task before: they know how it goes.
    """
    if await task_repository.count_made(user_id, TaskAssignee.GAIA) > 0:
        return []
    templates = await task_template_repository.page(
        is_featured=True, integration_id=None, limit=IDEAS_LOOKED_AT, offset=0
    )
    apps = await task_template_repository.apps([template.id for template in templates])
    connected = await get_connected_integration_ids(user_id)
    used = {each.id: [app_id for app_id, _ in apps.get(each.id, [])] for each in templates}
    works = [each for each in templates if connected.issuperset(used[each.id])]
    # One that uses their apps shows more of what GAIA can do for them than one that needs none.
    works.sort(key=lambda each: not used[each.id])
    seen: set[str] = set()
    others: list[TaskTemplateDocument] = []
    ideas: list[TaskTemplateDocument] = []
    for each in works:
        is_new = seen.isdisjoint(used[each.id])
        (ideas if is_new else others).append(each)
        seen.update(used[each.id])
    return await shown([*ideas, *others][:IDEAS_SHOWN])


async def get_template(reference: str) -> TaskTemplateResponse:
    """Return the template a page's address names."""
    [template] = await shown([await _require(reference)])
    return template


async def copy_template(user_id: str, reference: str, timezone: str) -> TaskDocument:
    """Give the user a task of their own made from a template."""
    template = await _require(reference)
    apps = (await task_template_repository.apps([template.id])).get(template.id, [])
    request = TaskCreateRequest(
        title=template.title,
        body=template.body,
        assignee=TaskAssignee.GAIA,
        triggers=[_TRIGGER.validate_python(template.trigger)] if template.trigger else [],
        app_ids=[app_id for app_id, _ in apps],
        delivery=template.delivery,
        icon=template.icon,
        icon_color=template.icon_color,
    )
    return await make_task(user_id, request, timezone, TaskExtras(origin=TaskOrigin.TEMPLATE))


@unit_of_work
async def publish(user_id: str, task_id: str) -> TaskTemplateResponse:
    """Put a copy of one of the user's GAIA tasks on Explore; publishing again brings it up to date."""
    task = await require_task(user_id, task_id)
    if task.assignee is not TaskAssignee.GAIA:
        raise rule_broken("Only a task GAIA does can be published")
    if not task.body:
        raise rule_broken("Say what GAIA should do before publishing it")
    triggers = (await task_trigger_repository.for_tasks(user_id, [task_id])).get(task_id, [])
    said = TaskTemplateUpdate(
        title=task.title,
        summary=clip_text(" ".join(task.body.split()), _SUMMARY_MAX_CHARS),
        body=task.body,
        icon=task.icon,
        icon_color=task.icon_color,
        trigger=_safe_to_share(triggers),
        delivery=task.delivery,
        published_at=datetime.now(UTC),
    )
    template = await task_template_repository.published_by(user_id, task_id)
    if template is None:
        template = await task_template_repository.create(
            TaskTemplateDocument.model_validate(
                {
                    "id": task_id,
                    "user_id": user_id,
                    "slug": folder_name(task_id, task.title),
                    **said.model_dump(),
                }
            )
        )
    else:
        await task_template_repository.update(task_id, said)
        template = template.model_copy(update=said.model_dump())
    # pragma: no mutate start — whose connections they are decides nothing of which apps it uses
    apps = (await task_repository.apps(user_id, [task_id], with_heard=True)).get(task_id, [])
    # pragma: no mutate end
    # One the user added themselves is theirs alone.
    await task_template_repository.replace_apps(
        task_id, [app.integration_id for app in apps if get_integration_by_id(app.integration_id)]
    )
    [published] = await shown([template])
    return published


async def unpublish(user_id: str, task_id: str) -> None:
    """Take the user's template off Explore."""
    if not await task_template_repository.unpublish(user_id, task_id):
        raise template_not_found(task_id)


async def shown(templates: Sequence[TaskTemplateDocument]) -> list[TaskTemplateResponse]:
    """Return templates as pages show them, with the apps they use and who made them."""
    apps = await task_template_repository.apps([template.id for template in templates])
    authors = await task_template_repository.authors(
        {template.user_id for template in templates if template.user_id is not None}
    )
    return [
        TaskTemplateResponse(
            **template.model_dump(
                include=set(TaskTemplateResponse.model_fields) - {"slug", "trigger"}
            ),
            slug=template.slug or template.id,
            trigger=TemplateTrigger.model_validate(template.trigger) if template.trigger else None,
            apps=[TemplateApp(id=app_id, name=name) for app_id, name in apps.get(template.id, [])],
            author=authors.get(template.user_id) if template.user_id is not None else None,
        )
        for template in templates
    ]


async def _require(reference: str) -> TaskTemplateDocument:
    template = await task_template_repository.by_reference(reference)
    if template is None:
        raise template_not_found(reference)
    return template


def _safe_to_share(triggers: Sequence[TaskTriggerDocument]) -> dict[str, JsonValue] | None:
    """Return the first start a stranger can have too: never whose channel, sheet or page it was."""
    for trigger in triggers:
        if trigger.set_by is not TriggerSetter.USER:
            continue
        if trigger.kind is TriggerKind.SCHEDULE:
            # Its weeks count from when the copy is made.
            return {
                "kind": trigger.kind.value,
                "cron": trigger.cron,
                "every_weeks": trigger.every_weeks,
            }
        if trigger.kind is TriggerKind.EVENT:
            return {"kind": trigger.kind.value, "trigger_name": trigger.trigger_name}
    return None
