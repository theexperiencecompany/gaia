"""Shared fixtures for the scheduled-task suites."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest


@pytest.fixture(autouse=True)
def _subscription_active_by_default():
    """Default every reminder fire to a paid user so the paid-only choke point stays out of the way.

    test_reminder_tasks_paid_only_gate.py overrides this to FREE; mirrors tests/unit/workers/conftest.py.
    """
    with patch(
        "app.tasks.reminder_tasks.is_paid",
        AsyncMock(return_value=True),
    ):
        yield


@pytest.fixture(autouse=True)
def write_notice() -> Iterator[AsyncMock]:
    """Stand in for the model that writes a reminder's message; no suite here reaches a provider."""
    with patch(
        "app.tasks.reminder_tasks.write_notice",
        AsyncMock(return_value="Time to water the plants, now."),
    ) as written:
        yield written
