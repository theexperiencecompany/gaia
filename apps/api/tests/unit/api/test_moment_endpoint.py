"""GET /user/moment: the one thing a new chat opens on, or null."""

from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
import pytest

from app.models.moment_models import MailMoment
from tests.conftest import FAKE_USER

URL = "/api/v1/user/moment"
MODULE = "app.api.v1.endpoints.moment"


@pytest.mark.unit
class TestReadMoment:
    async def test_returns_the_moment_in_the_users_own_time(self, client: AsyncClient) -> None:
        with patch(
            f"{MODULE}.current_moment",
            new_callable=AsyncMock,
            return_value=MailMoment(count=2, sender="Sam"),
        ) as read:
            resp = await client.get(URL)

        assert resp.status_code == 200
        assert resp.json() == {"moment": {"kind": "mail", "count": 2, "sender": "Sam"}}
        read.assert_awaited_once_with(FAKE_USER.user_id, FAKE_USER.timezone)

    async def test_nothing_known_is_null(self, client: AsyncClient) -> None:
        with patch(f"{MODULE}.current_moment", new_callable=AsyncMock, return_value=None):
            resp = await client.get(URL)

        assert resp.json() == {"moment": None}
