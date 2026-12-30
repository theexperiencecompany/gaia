"""A per-tool approval setting saved through the settings API wins over the approval mode, in every mode."""

from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
import pytest
from redis.asyncio import Redis

from app.db.repositories.users import user_repository
from app.models.hil_models import HILMode
from app.models.user_models import UserDocument
from app.services.hil.policy import CallPolicy, PolicyAllow, resolve_policy
from app.services.hil.utils import WhyAsked
from shared.py.approvals import HilAskReason, HilGuardSource
from tests.conftest import FAKE_USER
from tests.factories import make_tool
from tests.helpers import present
from tests.unit.services.hil.conftest import make_request

pytestmark = [pytest.mark.integration, pytest.mark.service]

TOOL = "create_todo"


@pytest.fixture
async def owner(real_redis: Redis) -> AsyncIterator[str]:
    """Seed the signed-in user as a real users row, and remove it after."""
    await user_repository.delete(FAKE_USER.user_id)
    await user_repository.create(UserDocument(id=FAKE_USER.user_id, email=present(FAKE_USER.email)))
    yield FAKE_USER.user_id
    await user_repository.delete(FAKE_USER.user_id)


async def _save(client: AsyncClient, mode: HILMode, ask: bool) -> None:
    saved = await client.put("/api/v1/approvals/preferences", json={"mode": mode})
    assert saved.status_code == 200, saved.text
    flipped = await client.put(f"/api/v1/approvals/tools/{TOOL}", json={"ask": ask})
    assert flipped.status_code == 200, flipped.text


async def _policy(user_id: str, *, destructive: bool) -> CallPolicy:
    # The classifier is the boundary: its opinion is the opposite of the user's setting.
    with patch(
        "app.services.hil.classification.destructive_source",
        new=AsyncMock(return_value=HilGuardSource.CLASSIFIED if destructive else None),
    ):
        request = make_request(name=TOOL, tool=make_tool(name=TOOL))
        return await resolve_policy(request, user_id, TOOL, None)


@pytest.mark.parametrize("mode", ["always_allow", "always_ask", "auto"])
async def test_a_tool_set_to_always_ask_asks_whatever_the_mode(
    client: AsyncClient, owner: str, mode: HILMode
) -> None:
    await _save(client, mode, ask=True)
    assert await _policy(owner, destructive=False) == WhyAsked(
        HilAskReason.OVERRIDE, HilGuardSource.OVERRIDE
    )


@pytest.mark.parametrize("mode", ["always_allow", "always_ask", "auto"])
async def test_a_tool_set_to_never_ask_runs_whatever_the_mode(
    client: AsyncClient, owner: str, mode: HILMode
) -> None:
    await _save(client, mode, ask=False)
    assert await _policy(owner, destructive=True) == PolicyAllow()
