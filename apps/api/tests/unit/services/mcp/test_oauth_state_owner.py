"""The MCP OAuth state token names the user it was minted for, until it is spent."""

import fakeredis.aioredis
import pytest

from app.constants.cache import OAUTH_DISCOVERY_PREFIX
from app.services.mcp.mcp_oauth import oauth_state_token
from app.services.mcp.mcp_token_store import (
    MCPTokenStore,
    OAuthStateStoreError,
    bind_oauth_state_to_browser,
    delete_oauth_discovery,
    oauth_browser_cookie,
    oauth_state_bound_to_browser,
    resolve_oauth_state_owner,
)

pytestmark = pytest.mark.unit

USER_ID = "507f1f77bcf86cd799439011"


@pytest.mark.usefixtures("fake_redis")
class TestOAuthStateOwner:
    async def test_create_stores_the_owner_and_resolve_returns_it(self) -> None:
        state = await MCPTokenStore(USER_ID).create_oauth_state("resend", "verifier")

        assert await resolve_oauth_state_owner(state, "resend") == USER_ID

    async def test_a_state_minted_for_another_integration_resolves_to_none(self) -> None:
        state = await MCPTokenStore(USER_ID).create_oauth_state("resend", "verifier")

        assert await resolve_oauth_state_owner(state, "dodo") is None

    async def test_unknown_state_resolves_to_none(self) -> None:
        assert await resolve_oauth_state_owner("never-minted", "resend") is None

    async def test_owner_is_gone_once_the_state_is_verified(self) -> None:
        store = MCPTokenStore(USER_ID)
        state = await store.create_oauth_state("resend", "verifier")

        assert await store.verify_oauth_state("resend", state) == (True, "verifier")

        assert await resolve_oauth_state_owner(state, "resend") is None

    async def test_the_state_and_its_owner_expire_together(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        state = await MCPTokenStore(USER_ID).create_oauth_state("resend", "verifier")

        owner_ttl = await fake_redis.ttl(f"mcp_oauth_state:owner:{state}")
        pending_ttl = await fake_redis.ttl(f"mcp_oauth_state:{USER_ID}:resend")

        assert 0 < owner_ttl <= 600
        assert 0 < pending_ttl <= 600

    async def test_a_dropped_sign_in_leaves_nothing_a_callback_could_use(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        store = MCPTokenStore(USER_ID)
        state = await store.create_oauth_state("resend", "verifier")
        await bind_oauth_state_to_browser(state)

        await store.delete_oauth_state("resend")

        assert await fake_redis.keys("*") == []
        assert await store.verify_oauth_state("resend", state) == (False, None)

    async def test_dropping_a_sign_in_nobody_started_touches_no_other(self) -> None:
        state = await MCPTokenStore(USER_ID).create_oauth_state("dodo", "verifier")

        await MCPTokenStore(USER_ID).delete_oauth_state("resend")

        assert await resolve_oauth_state_owner(state, "dodo") == USER_ID

    async def test_forgetting_discovery_drops_only_that_integrations_endpoints(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        await fake_redis.set(f"{OAUTH_DISCOVERY_PREFIX}:resend", "{}")
        await fake_redis.set(f"{OAUTH_DISCOVERY_PREFIX}:dodo", "{}")

        await delete_oauth_discovery("resend")

        assert await fake_redis.exists(f"{OAUTH_DISCOVERY_PREFIX}:resend") == 0
        assert await fake_redis.exists(f"{OAUTH_DISCOVERY_PREFIX}:dodo") == 1


async def test_a_state_whose_owner_cannot_be_stored_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A state handed out without its owner record would only ever fail at the callback."""
    writes = iter([True, False])

    async def set_cache(*_args: object, **_kwargs: object) -> bool:
        return next(writes)

    monkeypatch.setattr("app.services.mcp.mcp_token_store.set_cache", set_cache)

    with pytest.raises(OAuthStateStoreError, match="github"):
        await MCPTokenStore("user-1").create_oauth_state("github", "verifier")


@pytest.mark.usefixtures("fake_redis")
class TestOAuthStateBrowserBinding:
    async def test_only_the_bound_nonce_matches(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        state = await MCPTokenStore(USER_ID).create_oauth_state("resend", "verifier")
        nonce = await bind_oauth_state_to_browser(state)

        assert len(nonce) == 43  # 32 random bytes
        assert 0 < await fake_redis.ttl(f"mcp_oauth_state:browser:{state}") <= 600

        assert await oauth_state_bound_to_browser(state, nonce)
        assert not await oauth_state_bound_to_browser(state, nonce + "x")
        assert not await oauth_state_bound_to_browser(state, None)

    async def test_a_replaced_state_stops_resolving_and_loses_its_browser(self) -> None:
        """Review on #1960: a stale callback must not reach the newer pending state."""
        store = MCPTokenStore(USER_ID)
        first = await store.create_oauth_state("resend", "v1")
        nonce = await bind_oauth_state_to_browser(first)

        await store.create_oauth_state("resend", "v2")

        assert await resolve_oauth_state_owner(first, "resend") is None
        assert not await oauth_state_bound_to_browser(first, nonce)


async def test_a_browser_binding_that_cannot_be_stored_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def set_cache(*_args: object, **_kwargs: object) -> bool:
        return False

    monkeypatch.setattr("app.services.mcp.mcp_token_store.set_cache", set_cache)

    with pytest.raises(
        OAuthStateStoreError,
        match=r"^could not store the OAuth state \(browser binding\) in Redis$",
    ):
        await bind_oauth_state_to_browser("state")


@pytest.mark.parametrize(
    ("url", "token"),
    [
        ("https://auth.example/authorize?client_id=x&state=abc%3Aresend%3A%2Fintegrations", "abc"),
        ("https://auth.example/authorize?state=only", "only"),
    ],
)
def test_the_state_token_is_read_from_the_authorization_url(url: str, token: str) -> None:
    assert oauth_state_token(url) == token


def test_an_authorization_url_without_a_state_fails_loud() -> None:
    with pytest.raises(ValueError, match="^an MCP authorization URL carries no state$"):
        oauth_state_token("https://auth.example/authorize?client_id=x")


def test_each_integration_gets_its_own_cookie_name() -> None:
    names = {oauth_browser_cookie(i) for i in ("resend", "dodo", "df614419-d489-4b32")}

    assert len(names) == 3
    assert all(
        n.startswith("gaia_mcp_oauth_") and len(n) == len("gaia_mcp_oauth_") + 16 for n in names
    )
