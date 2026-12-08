"""What the schema does on its own: what a delete leaves behind, and what a column holds when no one says."""

from __future__ import annotations

from typing import ClassVar

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser

from app.constants.integrations import IntegrationStatus
from app.db.repositories.user_integrations import UserIntegrationsRepository
from app.models.integration_models import IntegrationAccount

USER = "6812f0b3c9a14e2b7d5a9f01"
PROJECT = "6812f0b3c9a14e2b7d5a9f02"
TODO = "6812f0b3c9a14e2b7d5a9f03"
INTEGRATION = "linear"


async def _execute(engine: AsyncEngine, sql: str, **params: object) -> None:
    async with engine.begin() as connection:
        await connection.execute(text(sql), params)


async def _scalar(engine: AsyncEngine, sql: str, **params: object) -> object:
    async with engine.connect() as connection:
        return (await connection.execute(text(sql), params)).scalar_one()


@pytest.fixture(autouse=True)
async def owner(make_user: MakeUser, make_integration: MakeIntegration) -> None:
    await make_user(USER)
    await make_integration(INTEGRATION)


async def test_deleting_a_project_leaves_its_todos_in_no_project(pg_engine: AsyncEngine) -> None:
    await _execute(
        pg_engine,
        "INSERT INTO projects (id, user_id, name) VALUES (:project, :user, 'Work')",
        project=PROJECT,
        user=USER,
    )
    await _execute(
        pg_engine,
        "INSERT INTO todos (id, user_id, title, project_id) VALUES (:todo, :user, 't', :project)",
        todo=TODO,
        user=USER,
        project=PROJECT,
    )

    await _execute(pg_engine, "DELETE FROM projects WHERE id = :project", project=PROJECT)

    kept = await _scalar(
        pg_engine,
        "SELECT project_id IS NULL AND user_id = :user FROM todos WHERE id = :todo",
        todo=TODO,
        user=USER,
    )
    assert kept is True


class TestPrimaryAccount:
    ACCOUNTS: ClassVar[list[IntegrationAccount]] = [
        IntegrationAccount(id="ca_1", connected_account_id="ca_1", label="work"),
        IntegrationAccount(id="ca_2", connected_account_id="ca_2", label="home"),
    ]

    async def _saved(self, primary: str) -> UserIntegrationsRepository:
        repo = UserIntegrationsRepository()
        await repo.save_accounts(
            USER,
            "gmail",
            accounts=self.ACCOUNTS,
            primary_account_id=primary,
            status=IntegrationStatus.CONNECTED,
        )
        return repo

    async def test_deleting_the_primary_account_leaves_the_record_with_no_primary(
        self, pg_engine: AsyncEngine
    ) -> None:
        await self._saved("ca_2")

        await _execute(pg_engine, "DELETE FROM user_integration_accounts WHERE id = 'ca_2'")

        async with pg_engine.connect() as connection:
            primary, status = (
                await connection.execute(
                    text("SELECT primary_account_id, status FROM user_integrations")
                )
            ).one()
        assert primary is None and status == "connected"

    async def test_replacing_the_accounts_keeps_the_primary_that_names_one_of_them(
        self,
    ) -> None:
        repo = await self._saved("ca_2")

        replaced = await repo.save_accounts(
            USER,
            "gmail",
            accounts=self.ACCOUNTS,
            primary_account_id="ca_2",
            status=IntegrationStatus.CONNECTED,
        )

        assert replaced.primary_account_id == "ca_2"
        stored = await repo.get_for_user(USER, "gmail")
        assert stored is not None and stored.primary_account_id == "ca_2"


class TestSubscriptionCancelFlag:
    async def test_a_subscription_not_told_it_is_cancelling_is_not(
        self, pg_engine: AsyncEngine
    ) -> None:
        await _execute(
            pg_engine,
            "INSERT INTO subscriptions (id, dodo_subscription_id, user_id)"
            " VALUES ('6812f0b3c9a14e2b7d5a9f04', 'sub_1', :user)",
            user=USER,
        )

        assert (
            await _scalar(pg_engine, "SELECT cancel_at_next_billing_date FROM subscriptions")
            is False
        )

    async def test_the_flag_cannot_be_unknown(self, pg_engine: AsyncEngine) -> None:
        with pytest.raises(IntegrityError, match="cancel_at_next_billing_date"):
            await _execute(
                pg_engine,
                "INSERT INTO subscriptions (id, dodo_subscription_id, user_id,"
                " cancel_at_next_billing_date)"
                " VALUES ('6812f0b3c9a14e2b7d5a9f04', 'sub_1', :user, NULL)",
                user=USER,
            )


class TestIdentityKeys:
    INSERT = (
        "INSERT INTO mcp_credentials (user_id, integration_id, auth_type, status)"
        " VALUES (:user, :integration, 'none', 'pending') RETURNING id"
    )

    async def test_the_database_numbers_the_rows(self, pg_engine: AsyncEngine) -> None:
        async with pg_engine.begin() as connection:
            first = (
                await connection.execute(
                    text(self.INSERT), {"user": USER, "integration": INTEGRATION}
                )
            ).scalar_one()
        assert isinstance(first, int)

    async def test_a_row_cannot_choose_its_own_number(self, pg_engine: AsyncEngine) -> None:
        with pytest.raises(DBAPIError, match="non-DEFAULT value"):
            await _execute(
                pg_engine,
                "INSERT INTO mcp_credentials (id, user_id, integration_id, auth_type, status)"
                " VALUES (7, :user, :integration, 'none', 'pending')",
                user=USER,
                integration=INTEGRATION,
            )


class TestMeasurements:
    async def test_a_workflow_run_keeps_its_sub_second_duration(
        self, pg_engine: AsyncEngine
    ) -> None:
        await _execute(
            pg_engine,
            "INSERT INTO workflows (id, user_id, title, trigger_type, delivery)"
            " VALUES ('6812f0b3c9a14e2b7d5a9f05', :user, 'w', 'manual', 'silent')",
            user=USER,
        )
        await _execute(
            pg_engine,
            "INSERT INTO workflow_executions (execution_id, workflow_id, user_id, status,"
            " started_at, completed_at) VALUES ('e1', '6812f0b3c9a14e2b7d5a9f05', :user,"
            " 'success', '2026-01-01T00:00:00Z', '2026-01-01T00:00:01.5Z')",
            user=USER,
        )

        assert await _scalar(pg_engine, "SELECT duration_seconds FROM workflow_executions") == 1.5
