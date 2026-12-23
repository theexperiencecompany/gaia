#!/usr/bin/env python3
"""Put GAIA's own task templates (scripts/data/task_templates.json) on Explore; a dry run unless --apply.

A template is known by its slug, so running it again rewrites the same ones. Templates people
published are never touched, nor one of GAIA's that is no longer in the file.

    cd apps/api && uv run python -m scripts.seed_task_templates [--apply]
"""

import asyncio
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from pydantic import TypeAdapter

from app.db.postgresql import run_with_postgres
from app.db.repositories.task_templates import task_template_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_template_models import TaskTemplateDocument, TaskTemplateUpdate
from scripts._cli import apply_requested
from shared.py.utils.slugify import slugify

TEMPLATES = Path(__file__).parent / "data" / "task_templates.json"


class SeedTemplate(TaskTemplateUpdate):
    """One template of the file."""

    categories: list[str]
    app_ids: list[str]


@unit_of_work
async def put(seed: SeedTemplate) -> bool:
    """Write one template; True when it is new."""
    if seed.title is None or seed.body is None:
        raise ValueError("a template needs a title and a body")
    slug = slugify(seed.title)
    told = seed.model_dump(exclude={"app_ids", "categories"}, exclude_none=True)
    stored = await task_template_repository.by_reference(slug)
    if stored is None:
        stored = await task_template_repository.create(
            TaskTemplateDocument(
                id=uuid5(NAMESPACE_URL, f"gaia-task-template:{slug}").hex,
                slug=slug,
                is_featured=True,
                categories=seed.categories,
                **told,
            )
        )
        is_new = True
    elif stored.user_id is not None:
        raise ValueError(f"{slug} is a template a user published")
    else:
        await task_template_repository.update(stored.id, TaskTemplateUpdate.model_validate(told))
        is_new = False
    await task_template_repository.replace_apps(stored.id, seed.app_ids)
    return is_new


async def seed_all(apply: bool) -> None:
    """Write every template of the file, or only name them on a dry run."""
    seeds = TypeAdapter(list[SeedTemplate]).validate_json(TEMPLATES.read_text())
    for seed in seeds:
        made = "" if not apply else "added " if await put(seed) else "updated "
        print(f"{made}{seed.title}")


if __name__ == "__main__":
    asyncio.run(run_with_postgres(seed_all(apply_requested(__doc__))))
