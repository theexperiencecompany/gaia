"""DeployStepsRepository on real Postgres: a step is recorded once, and only once it has run."""

from __future__ import annotations

import pytest

from app.db.repositories.deploy_steps import DeployStepsRepository

pytestmark = pytest.mark.usefixtures("pg_engine")

repo = DeployStepsRepository()


async def test_no_step_has_run_on_an_empty_database() -> None:
    assert await repo.applied_names() == set()


async def test_a_marked_step_is_applied_and_marking_it_again_is_a_no_op() -> None:
    await repo.mark_applied("backfill_a")
    await repo.mark_applied("backfill_a")
    await repo.mark_applied("backfill_b")

    assert await repo.applied_names() == {"backfill_a", "backfill_b"}
