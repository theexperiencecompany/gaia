"""A connect placeholder over REAL Redis and Postgres: the reply's token becomes a live connect link where it is delivered.

The model only ever carries gaia-link:connect-<id>; this proves the real resolver turns it
into a link the real /connect-link preview route accepts, keeps it stable across renders,
and replaces it once opened. Only the integration catalogue lookup is stubbed.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
import re
from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.services.connect_link_service import (
    connect_placeholder_id,
    resolve_and_consume_connect_code,
)
from app.services.integrations.integration_resolver import (
    IntegrationResolver,
    ResolvedIntegration,
)
from app.services.links.placeholders import (
    UNAVAILABLE_LINK,
    connect_placeholder,
    resolve_link_placeholders,
)
from tests.helpers import drop_postgres_user, ensure_postgres_user

pytestmark = pytest.mark.service

OWNER = "507f1f77bcf86cd799439051"
OTHER = "507f1f77bcf86cd799439052"
FIRECRAWL = ResolvedIntegration(
    integration_id="firecrawl-mcp",
    name="Firecrawl",
    description="Web scraping",
    category="custom",
    managed_by="mcp",
    source="custom",
    requires_auth=True,
    auth_type="oauth",
    mcp_config=None,
    platform_integration=None,
    custom_doc=None,
)
_LINK = re.compile(r"\((https?://[^)]+/connect/([A-Za-z0-9_-]+))\)")


@pytest.fixture(autouse=True)
async def _users(real_redis, pg_engine: AsyncEngine) -> AsyncIterator[None]:
    for user in (OWNER, OTHER):
        await drop_postgres_user(pg_engine, user)
        await ensure_postgres_user(pg_engine, user)
    yield
    for user in (OWNER, OTHER):
        await drop_postgres_user(pg_engine, user)


@pytest.fixture(autouse=True)
def _catalogue() -> Iterator[None]:
    with patch.object(IntegrationResolver, "resolve", AsyncMock(return_value=FIRECRAWL)):
        yield


async def _rendered(user_id: str, placeholder_id: str) -> tuple[str, str]:
    """Render a reply carrying the placeholder; return its link and code."""
    text = await resolve_link_placeholders(
        user_id, f"[connect firecrawl]({connect_placeholder(placeholder_id)})"
    )
    match = _LINK.search(text)
    assert match is not None, text
    return match[1], match[2]


async def test_a_reply_placeholder_becomes_a_connect_link_the_real_route_accepts(
    client: AsyncClient,
) -> None:
    placeholder_id = await connect_placeholder_id(OWNER, FIRECRAWL.integration_id)
    assert placeholder_id is not None

    url, code = await _rendered(OWNER, placeholder_id)
    preview = await client.post("/api/v1/integrations/connect-link/preview", json={"code": code})

    assert preview.status_code == 200, preview.text
    assert preview.json()["integration_name"] == "Firecrawl"
    assert url.endswith(f"/connect/{code}")


async def test_every_render_shows_one_link_until_it_is_opened() -> None:
    placeholder_id = await connect_placeholder_id(OWNER, FIRECRAWL.integration_id)
    assert placeholder_id is not None

    first, code = await _rendered(OWNER, placeholder_id)
    again, _ = await _rendered(OWNER, placeholder_id)
    assert again == first

    binding = await resolve_and_consume_connect_code(code)
    assert binding is not None and binding.user_id == OWNER

    fresh, _ = await _rendered(OWNER, placeholder_id)
    assert fresh != first


async def test_another_users_reply_cannot_resolve_it() -> None:
    placeholder_id = await connect_placeholder_id(OWNER, FIRECRAWL.integration_id)
    assert placeholder_id is not None

    text = await resolve_link_placeholders(OTHER, connect_placeholder(placeholder_id))

    assert text == UNAVAILABLE_LINK
