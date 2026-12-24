"""The worker job that provisions a user's app learner from the connect that queued it."""

from unittest.mock import AsyncMock, patch

import pytest

from app.workers.tasks.app_learner_tasks import provision_app_learner_task
from tests.helpers import last_await

_MOD = "app.workers.tasks.app_learner_tasks"
USER_ID = "507f1f77bcf86cd799439011"
CONNECTED: dict[str, object] = {
    "integration_id": "splitwise",
    "integration_name": "Splitwise",
    "gaia_account_id": "ca_1",
    "account_label": "ada@example.com",
    "reconnected": False,
}


@pytest.mark.unit
class TestProvisionAppLearnerTask:
    async def test_it_provisions_the_learner_from_the_connect_it_was_given(self) -> None:
        with patch(f"{_MOD}.provision_app_learner", AsyncMock()) as provision:
            result = await provision_app_learner_task({}, USER_ID, CONNECTED)

        provision.assert_awaited_once()
        user_id, connected = last_await(provision).args
        assert user_id == USER_ID
        # The queue carries the payload as a plain dict; the task rebuilds the typed event.
        assert (connected.integration_id, connected.gaia_account_id) == ("splitwise", "ca_1")
        assert result == f"provision_app_learner {USER_ID}"

    async def test_a_failure_raises_so_the_job_records_it(self) -> None:
        """No retry wrapper: a second attempt would only re-read the same connect."""
        with patch(
            f"{_MOD}.provision_app_learner", AsyncMock(side_effect=ConnectionError("mongo down"))
        ):
            with pytest.raises(ConnectionError):
                await provision_app_learner_task({}, USER_ID, CONNECTED)
