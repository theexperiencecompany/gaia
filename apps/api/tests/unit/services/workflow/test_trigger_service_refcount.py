"""Reference counting before a Composio trigger is deleted.

Composio upserts identical configs onto one trigger instance, so two tasks routinely share an
id: deleting it for one would silently deafen the other.
"""

from unittest.mock import AsyncMock, patch

import pytest

from app.services.workflow.trigger_service import TriggerService

pytestmark = pytest.mark.unit

_COUNT = "app.services.workflow.trigger_service.task_trigger_repository.count_provider_references"


async def test_only_the_ids_no_task_listens_through_come_back() -> None:
    with patch(_COUNT, AsyncMock(side_effect=[0, 2, 0])) as count:
        safe = await TriggerService.get_triggers_safe_to_delete(["ti_1", "ti_2", "ti_3"])

    assert safe == ["ti_1", "ti_3"]
    assert [call.args for call in count.await_args_list] == [("ti_1",), ("ti_2",), ("ti_3",)]


async def test_a_count_failure_keeps_the_trigger_rather_than_deleting_blind() -> None:
    with patch(_COUNT, AsyncMock(side_effect=[RuntimeError("db down"), 0])):
        assert await TriggerService.get_triggers_safe_to_delete(["ti_1", "ti_2"]) == ["ti_2"]
