"""Adding one integration twice at once succeeds once and gets the clean already-added answer the second time."""

from __future__ import annotations

import asyncio

import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.user_integrations import user_integration_repository
from app.services.integrations.user_integrations import add_user_integration
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.mark.regression
async def test_double_add_succeeds_once_and_reports_already_added(make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())

    outcomes = await asyncio.gather(
        add_user_integration(user_id, "gmail"),
        add_user_integration(user_id, "gmail"),
        return_exceptions=True,
    )

    failures = [outcome for outcome in outcomes if isinstance(outcome, BaseException)]
    assert len(failures) == 1
    assert isinstance(failures[0], ValueError)
    assert "already added" in str(failures[0])
    assert await user_integration_repository.exists(user_id, "gmail")
