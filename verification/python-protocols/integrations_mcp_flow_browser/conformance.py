"""Replay the MCP-flow model on the real mcp_oauth_callback endpoint.

Real: mcp_oauth_callback, resolve_oauth_state_owner, bind_oauth_state_to_browser,
oauth_state_bound_to_browser and their cache commands (fakeredis). Stubbed at seams: the MCP client
and complete_oauth (it records that the flow completed), the integration name lookup, the frontend URL.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis
from harness.interleave import ConformanceError, follow
from harness.traces import Behaviour, Step

from app.api.v1.endpoints import mcp as endpoint
from app.db.redis import redis_cache
from app.models.user_models import AuthenticatedUser
from app.services.mcp import mcp_token_store as store

STARTER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91dd"
INTEGRATION = "notion_mcp"
STATE = "state-token-1"


def _request(cookies: dict[str, str]) -> MagicMock:
    request = MagicMock()
    request.cookies = cookies
    return request


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    nonces: dict[str, str] = {}
    complete = AsyncMock()
    cookie = store.oauth_browser_cookie(INTEGRATION)

    async def take(step: Step) -> None:
        if step.action == "open_flow":
            nonces[str(step.arguments[0])] = await store.bind_oauth_state_to_browser(STATE)
            return
        who = str(step.arguments[0])
        signed_in = {"owner": STARTER, "other": OTHER, "other_b1": OTHER}.get(who)
        user = AuthenticatedUser(user_id=signed_in) if signed_in else None
        browser = {"b1": "b1", "b2": "b2", "other_b1": "b1"}.get(who)
        cookies = {cookie: nonces.get(browser, "no-such-nonce")} if browser else {}
        await endpoint.mcp_oauth_callback(
            _request(cookies),
            state=f"{STATE}:{INTEGRATION}",
            code="c",
            error=None,
            error_description=None,
            user=user,
        )

    async def check(model: dict[str, object]) -> None:
        _expect("completed", model["completed"], complete.await_count > 0)

    with (
        patch.object(redis_cache, "redis", client),
        patch.object(endpoint, "get_frontend_url", lambda: "https://app.test"),
        patch.object(endpoint, "get_mcp_client", AsyncMock(return_value=MagicMock())),
        patch.object(endpoint, "complete_oauth", complete),
        patch.object(
            endpoint.IntegrationResolver,
            "resolve",
            AsyncMock(return_value=SimpleNamespace(name="Notion")),
        ),
    ):
        from app.db.redis import set_cache  # noqa: PLC0415 -- after the redis patch

        await set_cache(
            store._oauth_owner_key(STATE),
            store.OAuthStateOwner(user_id=STARTER, integration_id=INTEGRATION),
            ttl=600,
            model=store.OAuthStateOwner,
        )
        await follow(behaviour, take, check)
    await client.aclose()


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
