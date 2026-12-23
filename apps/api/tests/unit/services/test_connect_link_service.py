"""Security-critical tests for the login-free connect-link code.

The code authenticates a logged-out bot user straight into an OAuth connect, so
resolution is the security boundary. These tests probe minting, atomic
single-use consumption, and rejection of unknown/malformed codes.
"""

from collections.abc import Generator
from contextlib import contextmanager
import json
import re
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError
import pytest

from app.config.settings import settings
from app.constants.auth import CONNECT_LINK_TTL_MINUTES, CONNECT_PLACEHOLDER_TTL_DAYS
from app.db.redis import deserialize_any, serialize_any
from app.db.repositories.users import user_repository
from app.models.user_models import UserDocument
from app.schemas.integrations.responses import ConnectLinkPreviewResponse
import app.services.connect_link_service as svc
from app.services.connect_link_service import (
    ConnectLinkBinding,
    build_connect_link_url,
    connect_placeholder_id,
    preview_connect_code,
    resolve_and_consume_connect_code,
    resolve_connect_placeholders,
)
from app.services.integrations.integration_resolver import (
    IntegrationResolver,
    ResolvedIntegration,
)
from tests.helpers import captured_wide_event


@pytest.fixture
def ttls() -> dict[str, int | None]:
    """Record the TTL each key was last written with."""
    return {}


@pytest.fixture
def fake_store(ttls: dict[str, int | None]) -> Generator[dict[str, object], None, None]:
    """In-memory stand-in for Redis that stores JSON as the real cache does, so a value read without its model is a plain dict."""
    store: dict[str, object] = {}

    async def _set(
        key: str, value: object, ttl: int | None = None, model: type[object] | None = None
    ) -> bool:
        assert isinstance(key, str)
        store[key] = serialize_any(value, model)
        ttls[key] = ttl
        return True

    def _read(raw: object, model: type[object] | None) -> object | None:
        if raw is None:
            return None
        try:
            return deserialize_any(raw if isinstance(raw, str) else json.dumps(raw), model)
        except ValidationError:
            # Like the real cache: a value that fails its model reads as nothing.
            return None

    async def _getdel(key: str, model: type[object] | None = None) -> object | None:
        assert isinstance(key, str)
        return _read(store.pop(key, None), model)

    async def _get(key: str, model: type[object] | None = None) -> object | None:
        assert isinstance(key, str)
        return _read(store.get(key), model)

    with (
        patch.object(svc, "set_cache", AsyncMock(side_effect=_set)),
        patch.object(svc, "get_cache", AsyncMock(side_effect=_get)),
        patch.object(svc, "get_and_delete_cache", AsyncMock(side_effect=_getdel)),
    ):
        yield store


def _code_from_url(url: str | None) -> str:
    assert url is not None
    return url.rsplit("/", 1)[1]


class TestConnectLinkCode:
    async def test_mint_then_resolve_returns_user_and_integration(
        self, fake_store: dict[str, object]
    ) -> None:
        url = await build_connect_link_url("user1", "notion")
        assert url is not None
        assert url.startswith(f"{settings.FRONTEND_URL.rstrip('/')}/connect/")
        code = _code_from_url(url)
        assert await resolve_and_consume_connect_code(code) == ConnectLinkBinding(
            user_id="user1", integration_id="notion", account_id=None
        )

    async def test_a_link_lives_for_its_ttl_and_its_redemption_names_who_and_what(self) -> None:
        stored: dict[str, object] = {}

        async def _set(key: str, value: object, ttl: int, model: object) -> bool:
            stored.update(value=value, ttl=ttl)
            return True

        with (
            patch.object(svc, "set_cache", AsyncMock(side_effect=_set)),
            patch.object(
                svc, "get_and_delete_cache", AsyncMock(side_effect=lambda *_: stored["value"])
            ),
        ):
            code = _code_from_url(await build_connect_link_url("user1", "gmail"))
            async with captured_wide_event() as event:
                await resolve_and_consume_connect_code(code)

        assert stored["ttl"] == CONNECT_LINK_TTL_MINUTES * 60 == 3600
        assert event["auth"] == {"user_id": "user1", "provider": "gmail"}

    async def test_a_reconnect_link_carries_the_account_to_sign_back_in(
        self, fake_store: dict[str, object]
    ) -> None:
        code = _code_from_url(await build_connect_link_url("user1", "gmail", "ca_work"))
        assert await resolve_and_consume_connect_code(code) == ConnectLinkBinding(
            user_id="user1", integration_id="gmail", account_id="ca_work"
        )

    async def test_single_use_second_resolve_is_none(self, fake_store: dict[str, object]) -> None:
        """Second open of the same link must fail — the heart of single-use."""
        code = _code_from_url(await build_connect_link_url("user1", "notion"))
        first = await resolve_and_consume_connect_code(code)
        second = await resolve_and_consume_connect_code(code)
        assert first == ConnectLinkBinding(
            user_id="user1", integration_id="notion", account_id=None
        )
        assert second is None

    async def test_unknown_code_rejected(self, fake_store: dict[str, object]) -> None:
        assert await resolve_and_consume_connect_code("does-not-exist") is None

    async def test_malformed_binding_rejected(self, fake_store: dict[str, object]) -> None:
        """A stored value missing integration_id must not resolve to a partial."""
        fake_store[svc._code_key("partial")] = {"user_id": "u"}
        assert await resolve_and_consume_connect_code("partial") is None

    async def test_two_mints_have_distinct_codes(self, fake_store: dict[str, object]) -> None:
        a = _code_from_url(await build_connect_link_url("u", "notion"))
        b = _code_from_url(await build_connect_link_url("u", "notion"))
        assert a != b

    async def test_code_has_high_entropy_length(self, fake_store: dict[str, object]) -> None:
        # token_urlsafe(12) → 16 url-safe chars / 96 bits of entropy.
        code = _code_from_url(await build_connect_link_url("u", "notion"))
        assert len(code) >= 16

    async def test_failed_store_returns_none(self) -> None:
        """A failed write (Redis unavailable) means no link minted; callers degrade to a generic connect prompt."""
        with patch.object(svc, "set_cache", AsyncMock(return_value=False)):
            assert await build_connect_link_url("user1", "notion") is None


_OWNER = "owner-id"


def _resolved(icon_url: str | None) -> ResolvedIntegration:
    return ResolvedIntegration(
        integration_id="dodo",
        name="Dodo Payments",
        description="",
        category="finance",
        managed_by="mcp",
        source="custom",
        requires_auth=True,
        auth_type="oauth",
        mcp_config=None,
        platform_integration=None,
        custom_doc=None,
        icon_url=icon_url,
    )


@contextmanager
def _lookups(resolved: ResolvedIntegration | None, owner: UserDocument | None) -> Generator[None]:
    """Resolve the integration, and find a user only under the link owner's id."""

    async def _user(user_id: str) -> UserDocument | None:
        return owner if user_id == _OWNER else None

    with (
        patch.object(IntegrationResolver, "resolve", AsyncMock(return_value=resolved)),
        patch.object(user_repository, "get", AsyncMock(side_effect=_user)),
    ):
        yield


class TestConnectLinkPreview:
    async def test_names_the_integration_and_masks_the_owners_email_without_spending(
        self, fake_store: dict[str, object]
    ) -> None:
        code = _code_from_url(await build_connect_link_url(_OWNER, "dodo"))
        owner = UserDocument(email="aryan@heygaia.io", name="Aryan")
        with _lookups(_resolved("https://dodo.example/icon.png"), owner):
            preview = await preview_connect_code(code)

        assert preview == ConnectLinkPreviewResponse(
            integration_id="dodo",
            integration_name="Dodo Payments",
            icon_url="https://dodo.example/icon.png",
            account_email="ar***@heygaia.io",
        )
        assert await resolve_and_consume_connect_code(code) is not None

    async def test_an_integration_that_no_longer_resolves_has_no_preview(
        self, fake_store: dict[str, object]
    ) -> None:
        code = _code_from_url(await build_connect_link_url(_OWNER, "dodo"))
        with _lookups(None, UserDocument(email="a@b.co")):
            assert await preview_connect_code(code) is None

    async def test_a_deleted_owner_has_no_preview(self, fake_store: dict[str, object]) -> None:
        code = _code_from_url(await build_connect_link_url(_OWNER, "dodo"))
        with _lookups(_resolved(None), None):
            assert await preview_connect_code(code) is None

    async def test_an_unknown_code_has_no_preview(self, fake_store: dict[str, object]) -> None:
        assert await preview_connect_code("nope") is None


class TestConnectPlaceholder:
    """A reply carries a placeholder id; the live single-use link is minted only where it is delivered."""

    async def test_the_same_binding_always_gets_the_same_short_id(
        self, fake_store: dict[str, object]
    ) -> None:
        first = await connect_placeholder_id("user1", "firecrawl")
        again = await connect_placeholder_id("user1", "firecrawl")
        other = await connect_placeholder_id("user1", "notion")

        assert first == again
        assert first is not None and re.fullmatch(r"[a-z2-7]{10}", first)
        assert other != first

    async def test_every_render_shows_one_link_while_its_code_is_unspent(
        self, fake_store: dict[str, object]
    ) -> None:
        placeholder_id = await connect_placeholder_id("user1", "firecrawl", "acct_1")
        assert placeholder_id is not None

        first = (await resolve_connect_placeholders("user1", [placeholder_id]))[placeholder_id]
        again = (await resolve_connect_placeholders("user1", [placeholder_id]))[placeholder_id]

        assert first is not None and first == again
        binding = await resolve_and_consume_connect_code(_code_from_url(first))
        assert binding == ConnectLinkBinding(
            user_id="user1", integration_id="firecrawl", account_id="acct_1"
        )

    async def test_a_spent_code_is_replaced_by_a_fresh_link(
        self, fake_store: dict[str, object]
    ) -> None:
        placeholder_id = await connect_placeholder_id("user1", "firecrawl")
        assert placeholder_id is not None
        first = (await resolve_connect_placeholders("user1", [placeholder_id]))[placeholder_id]
        await resolve_and_consume_connect_code(_code_from_url(first))

        fresh = (await resolve_connect_placeholders("user1", [placeholder_id]))[placeholder_id]

        assert fresh is not None and fresh != first

    async def test_another_users_placeholder_names_no_link(
        self, fake_store: dict[str, object]
    ) -> None:
        placeholder_id = await connect_placeholder_id("user1", "firecrawl")
        assert placeholder_id is not None

        assert await resolve_connect_placeholders("user2", [placeholder_id]) == {
            placeholder_id: None
        }

    async def test_a_placeholder_lives_thirty_days_and_its_link_one_hour(
        self, fake_store: dict[str, object], ttls: dict[str, int | None]
    ) -> None:
        placeholder_id = await connect_placeholder_id("user1", "firecrawl")
        assert placeholder_id is not None
        link = (await resolve_connect_placeholders("user1", [placeholder_id]))[placeholder_id]

        placeholder_ttls = {ttl for key, ttl in ttls.items() if placeholder_id in key}
        code_ttl = ttls[svc._code_key(_code_from_url(link))]
        assert placeholder_ttls == {CONNECT_PLACEHOLDER_TTL_DAYS * 86_400}
        assert code_ttl == CONNECT_LINK_TTL_MINUTES * 60 == 3600

    async def test_the_link_is_under_the_frontend_without_a_doubled_slash(
        self, fake_store: dict[str, object], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "FRONTEND_URL", "https://heygaia.io/appX/")
        placeholder_id = await connect_placeholder_id("user1", "firecrawl")
        assert placeholder_id is not None

        link = (await resolve_connect_placeholders("user1", [placeholder_id]))[placeholder_id]

        assert link is not None
        # 12 random bytes read as 16 URL-safe characters.
        assert re.fullmatch(r"https://heygaia\.io/appX/connect/[A-Za-z0-9_-]{16}", link)
