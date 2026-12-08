"""A todo watch limited to one connected account is a foreign key on that account's row."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.integrations import IntegrationStatus
from app.db.repositories.errors import RepositoryError
from app.db.repositories.todos import TodosRepository
from app.db.repositories.user_integrations import UserIntegrationsRepository
from app.db.tables.productivity import TodoTriggerSubscriptionRow
from app.models.integration_models import IntegrationAccount
from app.models.todo_models import TodoDocument
from app.models.trigger_subscription_models import (
    SubscriptionAction,
    SubscriptionResolution,
    TriggerSubscription,
)
from app.services.workflow.integration_pause import end_watches_for_removed_account

OWNER = "6812f0b3c9a14e2b7d5a9201"
INTEGRATION = "gmail"

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def owner(make_user: MakeUser) -> str:
    return await make_user(OWNER)


def _account(account_id: str) -> IntegrationAccount:
    return IntegrationAccount.model_validate(
        {
            "id": account_id,
            "connected_account_id": f"composio_{account_id}",
            "label": f"{account_id}@acme.com",
        }
    )


async def _connect(*account_ids: str) -> None:
    await UserIntegrationsRepository().save_accounts(
        OWNER,
        INTEGRATION,
        accounts=[_account(account_id) for account_id in account_ids],
        primary_account_id=account_ids[0],
        status=IntegrationStatus.CONNECTED,
    )


def _watch(account_id: str | None) -> TriggerSubscription:
    return TriggerSubscription(
        trigger_name="gmail_new_message",
        account_id=account_id,
        action=SubscriptionAction.EXECUTE,
        resolution=SubscriptionResolution.ACCOUNT,
    )


async def _todo_watching(*account_ids: str | None) -> TodoDocument:
    return await TodosRepository().create(
        TodoDocument(
            user_id=OWNER,
            title="Watch mail",
            trigger_subscriptions=[_watch(account_id) for account_id in account_ids],
        )
    )


async def _watched_accounts(engine: AsyncEngine) -> list[str | None]:
    async with engine.connect() as connection:
        rows = await connection.execute(
            select(TodoTriggerSubscriptionRow.account_id).order_by(
                TodoTriggerSubscriptionRow.account_id.nulls_last()
            )
        )
    return [row[0] for row in rows]


async def test_a_watch_naming_an_account_that_was_never_connected_is_refused(owner: str) -> None:
    await _connect("acct_work")

    with pytest.raises(RepositoryError):
        await _todo_watching("acct_nobody")


async def test_removing_an_account_ends_the_watches_limited_to_it(
    owner: str, pg_engine: AsyncEngine
) -> None:
    await _connect("acct_work", "acct_home")
    await _todo_watching("acct_work", "acct_home", None)

    await _connect("acct_home")

    assert await _watched_accounts(pg_engine) == ["acct_home", None]


async def test_saving_the_account_list_keeps_the_watches_on_the_accounts_it_keeps(
    owner: str, pg_engine: AsyncEngine
) -> None:
    await _connect("acct_work")
    await _todo_watching("acct_work")

    await _connect("acct_work", "acct_home")

    assert await _watched_accounts(pg_engine) == ["acct_work"]


async def test_ending_the_watches_of_a_removed_account_leaves_the_others_and_lets_the_account_go(
    owner: str, pg_engine: AsyncEngine
) -> None:
    await _connect("acct_work", "acct_home")
    await _todo_watching("acct_work", "acct_home", None)

    ended = await end_watches_for_removed_account(OWNER, INTEGRATION, "acct_work")
    await _connect("acct_home")

    assert ended == 1
    assert await _watched_accounts(pg_engine) == ["acct_home", None]
