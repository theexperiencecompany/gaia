"""The explore seed on real Postgres: GAIA's own templates, listed under the GAIA Team card."""

from __future__ import annotations

import pytest
from scripts.seed_explore_workflows import get_all_workflows, seed_explore_workflows

from app.constants.vfs import SYSTEM_USER_ID
from app.db.repositories.workflows import workflow_repository
from app.utils.creator import SYSTEM_CREATOR_NAME, format_creator
from shared.py.utils.slugify import slugify

pytestmark = pytest.mark.usefixtures("pg_engine")


async def test_every_template_is_seeded_system_owned_and_reads_as_gaias() -> None:
    curated = get_all_workflows()

    await seed_explore_workflows(force=True, backup=False)

    rows = await workflow_repository.find_explore(limit=0, offset=0)
    assert sorted(row.slug or "" for row in rows) == sorted(
        slugify(config["title"]) for config in curated
    )
    assert {(row.user_id, row.created_by, row.is_explore, row.is_public) for row in rows} == {
        (SYSTEM_USER_ID, None, True, True)
    }
    assert {format_creator(row)["name"] for row in rows} == {SYSTEM_CREATOR_NAME}
    assert all(row.steps for row in rows)


async def test_a_second_seed_replaces_rather_than_duplicates() -> None:
    await seed_explore_workflows(force=True, backup=False)
    first = await workflow_repository.count_explore()

    await seed_explore_workflows(force=True, backup=False, prune=True)

    assert await workflow_repository.count_explore() == first == len(get_all_workflows())


async def test_a_dry_run_writes_nothing() -> None:
    await seed_explore_workflows(dry_run=True)

    assert await workflow_repository.count_explore() == 0
