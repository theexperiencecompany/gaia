"""A connector's CLI sign-in routes: what each one returns, refuses, and leaves in the audit trail."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, call, patch

from httpx import AsyncClient
import pytest

from app.models.connector_login import CliLoginCancelled, CliLoginWaiting
from app.services.connectors.cli_login import LoginUnavailableError
from app.services.connectors.service import ConnectorNotFoundError

BASE = "/api/v1/integrations"
USER_ID = "507f1f77bcf86cd799439011"
CONNECTOR = "github-cli"
ROUTES = "app.api.v1.endpoints.integrations.connector_login"
_EXPIRES = datetime.now(UTC) + timedelta(minutes=5)
WAITING = CliLoginWaiting(
    session_id="s-1",
    expires_at=_EXPIRES,
    verification_url="https://github.com/login/device",
    user_code="ABCD-1234",
)


@pytest.fixture
def service() -> Iterator[MagicMock]:
    with (
        patch(f"{ROUTES}.start_login", AsyncMock(return_value=WAITING)) as start,
        patch(f"{ROUTES}.login_status", AsyncMock(return_value=WAITING)) as status,
        patch(f"{ROUTES}.submit_code", AsyncMock()) as submit,
        patch(f"{ROUTES}.cancel_login", AsyncMock()) as cancel,
        patch(f"{ROUTES}.log") as log,
    ):
        yield MagicMock(start=start, status=status, submit=submit, cancel=cancel, log=log)


async def test_starting_returns_the_sign_in_and_audits_its_session(
    client: AsyncClient, service: MagicMock
) -> None:
    resp = await client.post(f"{BASE}/{CONNECTOR}/cli-login")

    assert resp.status_code == 200
    assert resp.json()["phase"] == "waiting"
    assert resp.json()["userCode"] == "ABCD-1234"
    service.start.assert_awaited_once_with(USER_ID, CONNECTOR)
    service.log.audit.assert_called_once_with(
        "connector cli login started", actor=USER_ID, resource=CONNECTOR, session="s-1"
    )


@pytest.mark.parametrize(
    ("error", "status"),
    [(ConnectorNotFoundError(CONNECTOR), 404), (LoginUnavailableError("no CLI login"), 409)],
)
async def test_a_start_that_cannot_happen_is_refused_and_not_audited(
    client: AsyncClient, service: MagicMock, error: Exception, status: int
) -> None:
    service.start.side_effect = error

    resp = await client.post(f"{BASE}/{CONNECTOR}/cli-login")

    assert resp.status_code == status
    service.log.audit.assert_not_called()


async def test_reading_the_sign_in_is_audited(client: AsyncClient, service: MagicMock) -> None:
    resp = await client.get(f"{BASE}/{CONNECTOR}/cli-login")

    assert resp.json()["verificationUrl"] == "https://github.com/login/device"
    service.status.assert_awaited_once_with(USER_ID, CONNECTOR)
    service.log.audit.assert_called_once_with(
        "connector cli login read", actor=USER_ID, resource=CONNECTOR
    )


async def test_no_sign_in_reads_as_null(client: AsyncClient, service: MagicMock) -> None:
    service.status.return_value = None

    resp = await client.get(f"{BASE}/{CONNECTOR}/cli-login")

    assert resp.status_code == 200
    assert resp.json() is None


async def test_a_code_reaches_its_session_and_is_audited_without_its_value(
    client: AsyncClient, service: MagicMock
) -> None:
    resp = await client.post(
        f"{BASE}/{CONNECTOR}/cli-login/code", json={"sessionId": "s-1", "code": "XYZ-987"}
    )

    assert resp.status_code == 200
    service.submit.assert_awaited_once_with(USER_ID, CONNECTOR, "s-1", "XYZ-987")
    service.log.audit.assert_called_once_with(
        "connector cli login code submitted", actor=USER_ID, resource=CONNECTOR, session="s-1"
    )


async def test_a_code_for_a_sign_in_no_longer_waiting_is_refused(
    client: AsyncClient, service: MagicMock
) -> None:
    service.submit.side_effect = LoginUnavailableError("not waiting")

    resp = await client.post(
        f"{BASE}/{CONNECTOR}/cli-login/code", json={"sessionId": "s-1", "code": "XYZ-987"}
    )

    assert resp.status_code == 409
    service.log.audit.assert_not_called()


async def test_cancelling_ends_the_sign_in_and_is_audited(
    client: AsyncClient, service: MagicMock
) -> None:
    service.status.return_value = CliLoginCancelled(session_id="s-1", expires_at=_EXPIRES)

    resp = await client.delete(f"{BASE}/{CONNECTOR}/cli-login")

    assert resp.json()["phase"] == "cancelled"
    service.cancel.assert_awaited_once_with(USER_ID, CONNECTOR)
    assert service.log.audit.call_args_list == [
        call("connector cli login cancelled", actor=USER_ID, resource=CONNECTOR)
    ]
