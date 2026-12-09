"""A workflow's schedule lives in trigger_config alone, and the due scan reads it from there.

Regression: the cron and the next run were stored twice (repeat/scheduled_at beside
trigger_config), the scan read only the first copy, and an edit that moved the second left a
workflow firing on its old schedule or, as one user's email workflow did, never again.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from pydantic import ValidationError
import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.constants.workflows import WorkflowDelivery
from app.db.repositories.errors import RepositoryError
from app.db.repositories.workflows import WorkflowsRepository
from app.models.workflow_models import (
    ExploreTemplate,
    TriggerConfig,
    TriggerType,
    WorkflowDocument,
    WorkflowStep,
    WorkflowUpdate,
)

OWNER = "6812f0b3c9a14e2b7d5a9c01"
NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
_STEP = WorkflowStep(id="s1", title="step", category="gmail", description="d")

pytestmark = pytest.mark.usefixtures("pg_engine")


def _schedule(cron: str, next_run: datetime) -> TriggerConfig:
    return TriggerConfig(
        type=TriggerType.SCHEDULE, cron_expression=cron, timezone="UTC", next_run=next_run
    )


def _workflow(**overrides: object) -> WorkflowDocument:
    data: dict[str, object] = {
        "user_id": OWNER,
        "title": "Scheduled",
        "prompt": "do the thing",
        "steps": [_STEP],
        "trigger_config": _schedule("0 9 * * *", NOW - timedelta(minutes=5)),
        "delivery": WorkflowDelivery.NOW,
    }
    data.update(overrides)
    return WorkflowDocument.model_validate(data)


@pytest.fixture
async def repo(make_user: MakeUser) -> WorkflowsRepository:
    await make_user(OWNER)
    return WorkflowsRepository()


async def _due_ids(repo: WorkflowsRepository, at: datetime) -> list[str]:
    return [workflow.id for workflow in await repo.find_pending_before(at)]


class TestTheScanReadsTheTrigger:
    async def test_a_workflow_whose_next_run_has_come_is_due(self, repo):
        created = await repo.create(_workflow())

        assert await _due_ids(repo, NOW) == [created.id]

    async def test_editing_the_cron_moves_the_next_run_to_the_new_cron(self, repo):
        created = await repo.create(_workflow())
        evening = NOW + timedelta(hours=9)

        await repo.update_for_user(
            created.id, OWNER, WorkflowUpdate(trigger_config=_schedule("0 18 * * *", evening))
        )

        assert await _due_ids(repo, NOW) == []
        assert await _due_ids(repo, evening) == [created.id]

    async def test_a_workflow_with_a_cron_and_no_other_copy_is_still_scheduled(self, repo):
        """The prod row: a cron and a next run in trigger_config, nothing anywhere else."""
        created = await repo.create(_workflow(system_workflow_key="gmail:email_intelligence"))

        assert await _due_ids(repo, NOW) == [created.id]

    async def test_a_trigger_with_no_cron_is_never_due(self, repo):
        await repo.create(
            _workflow(trigger_config=TriggerConfig(type=TriggerType.MANUAL, next_run=NOW))
        )

        assert await _due_ids(repo, NOW) == []


class TestExploreTemplatesNeverFire:
    async def test_an_explore_template_cannot_be_activated(self, repo):
        with pytest.raises(ValidationError, match="never activated"):
            _workflow(user_id=None, is_explore=True, activated=True)
        unchecked = _workflow(user_id=None, is_explore=True, activated=False).model_copy(
            update={"activated": True}
        )
        with pytest.raises(RepositoryError, match="explore_never_activated"):
            await repo.create(unchecked)

    async def test_a_seeded_explore_template_is_never_due(self, repo):
        template = _workflow(user_id=None, is_explore=True, activated=False, slug="digest")

        await repo.replace_explore_templates(
            [ExploreTemplate(workflow=template, categories=["featured"])], prune=False
        )

        assert await _due_ids(repo, NOW) == []

    async def test_a_workflow_with_no_owner_must_be_an_explore_template(self, repo):
        with pytest.raises(ValidationError, match="explore"):
            _workflow(user_id=None, is_explore=False, activated=False)
        unchecked = _workflow(user_id=None, is_explore=True, activated=False).model_copy(
            update={"is_explore": False}
        )
        with pytest.raises(RepositoryError, match="owner_unless_explore"):
            await repo.create(unchecked)
