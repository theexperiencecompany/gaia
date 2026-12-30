"""Pin integration constants against upstream SDK enums without importing the SDK at boot."""

from composio.core.models.webhook_events import ConnectionStatusEnum
import pytest

from app.constants.integrations import DEAD_CONNECTION_STATUSES


@pytest.mark.unit
def test_dead_connection_statuses_match_composio_sdk_enum() -> None:
    """Fails loudly if Composio renames any terminal connection status."""
    assert (
        frozenset(
            {
                ConnectionStatusEnum.EXPIRED.value,
                ConnectionStatusEnum.REVOKED.value,
                ConnectionStatusEnum.FAILED.value,
            }
        )
        == DEAD_CONNECTION_STATUSES
    )
