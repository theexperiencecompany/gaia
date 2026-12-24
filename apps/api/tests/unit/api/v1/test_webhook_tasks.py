"""The link another service calls to start a task, as that service sees it."""

from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
import time_machine

from app.api.v1.endpoints import webhook_tasks
from app.constants.tasks import WEBHOOK_BODY_MAX_BYTES
from app.utils.errors import AppError
from tests.helpers import last_await

pytestmark = pytest.mark.unit

NOW = datetime(2026, 11, 3, 9, 30, tzinfo=UTC)


@pytest.fixture
def service() -> TestClient:
    app = FastAPI()
    app.include_router(webhook_tasks.router)
    return TestClient(app)


@pytest.fixture
def heard() -> Iterator[AsyncMock]:
    with patch.object(webhook_tasks, "call_link", AsyncMock(return_value=True)) as heard:
        yield heard


@pytest.mark.parametrize("is_new", [True, False])
def test_a_call_is_answered_at_once_saying_whether_it_is_news(
    service: TestClient, heard: AsyncMock, is_new: bool
) -> None:
    heard.return_value = is_new
    with time_machine.travel(NOW, tick=False), patch.object(webhook_tasks, "log") as log:
        answer = service.post(
            "/webhook/task/a-secret-link", content=b'{"id": 7}', headers={"x-request-id": "d-1"}
        )

    assert (answer.status_code, answer.json()) == (202, {"accepted": is_new})
    token, headers, body, at = last_await(heard).args
    assert (token, body, at) == ("a-secret-link", b'{"id": 7}', NOW)
    assert isinstance(headers, Mapping) and headers["x-request-id"] == "d-1"
    log.set.assert_called_once_with(
        user_task={"operation": "webhook", "is_new": is_new, "body_bytes": 9}
    )


def test_a_request_as_large_as_allowed_is_heard(service: TestClient, heard: AsyncMock) -> None:
    body = b"x" * WEBHOOK_BODY_MAX_BYTES

    assert service.post("/webhook/task/a-secret-link", content=body).status_code == 202
    assert last_await(heard).args[2] == body


def test_a_larger_one_is_refused_and_never_reaches_the_task(
    service: TestClient, heard: AsyncMock
) -> None:
    with pytest.raises(AppError, match="^That request is too large$") as refused:
        service.post("/webhook/task/a-secret-link", content=b"x" * (WEBHOOK_BODY_MAX_BYTES + 1))

    assert refused.value.status_code == 413
    heard.assert_not_awaited()
