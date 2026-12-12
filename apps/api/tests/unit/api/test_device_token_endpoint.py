"""POST /device/token tells a daemon to retry a transient failure and to re-pair only a rejected token."""

from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
import pytest

from app.services.device.device_service import PairingError
from app.services.refresh_credential import RetryRecordNotStored

pytestmark = pytest.mark.unit

_TOKEN_URL = "/api/v1/device/token"
_ROTATE = "app.api.v1.endpoints.device.rotate_refresh_token"


class TestDeviceTokenExchangeFailures:
    async def test_a_rotation_whose_retry_record_was_not_stored_is_a_retryable_503(
        self, client: AsyncClient
    ) -> None:
        with patch(_ROTATE, AsyncMock(side_effect=RetryRecordNotStored)):
            response = await client.post(_TOKEN_URL, json={"refresh_token": "t"})

        assert response.status_code == 503
        assert response.json()["message"] == "Token exchange is temporarily unavailable, retry"

    async def test_a_rejected_token_is_a_401_that_tells_the_daemon_to_re_pair(
        self, client: AsyncClient
    ) -> None:
        with patch(_ROTATE, AsyncMock(side_effect=PairingError("Refresh token is invalid"))):
            response = await client.post(_TOKEN_URL, json={"refresh_token": "t"})

        assert response.status_code == 401
