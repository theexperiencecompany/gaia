"""The pending request, the decision and the code on fakeredis, with the registry in memory."""

from collections.abc import Iterator
import hashlib
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import fakeredis.aioredis
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.constants.connected_apps import (
    CONNECTED_APP_CODE_PREFIX,
    CONNECTED_APP_CODE_TTL,
    CONNECTED_APP_PENDING_PREFIX,
    CONNECTED_APP_PENDING_TTL,
)
from app.models.connected_app_models import ConnectedAppAccess, ConnectedAppScope
from app.services.connected_apps import consent, grants
from app.services.connected_apps.consent import (
    AccessNotOffered,
    ConsentRequestExpired,
    IssuedCode,
    PendingAuthorization,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.connected_apps import ConnectedAppConsentDeclined
from tests.connected_app_fakes import NOON_UTC, InMemoryConnectedAppClients, client_row
from tests.helpers import captured_wide_event

pytestmark = pytest.mark.unit

CLIENT = "https://claude.ai/.well-known/oauth-client"
REDIRECT = "https://claude.ai/api/mcp/auth_callback?app=1"
OTHER_APP = "https://chatgpt.com/oauth/client-metadata.json"


def _pending(**overrides: object) -> PendingAuthorization:
    fields: dict[str, object] = {
        "client_id": CLIENT,
        "redirect_uri": REDIRECT,
        "redirect_uri_provided_explicitly": True,
        "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
        "state": "xyz",
        "offered": ConnectedAppAccess.READ_WRITE,
        **overrides,
    }
    return PendingAuthorization.model_validate(fields)


@pytest.fixture(autouse=True)
def registered_app(client_store: InMemoryConnectedAppClients) -> None:
    client_store.add(client_row(CLIENT, client_name="Claude"))


@pytest.fixture
def paid() -> Iterator[AsyncMock]:
    with patch.object(consent, "is_paid", AsyncMock(return_value=True)) as is_paid:
        yield is_paid


@pytest.fixture
def captured() -> Iterator[MagicMock]:
    with patch.object(consent, "capture") as capture:
        yield capture


def _query(url: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(url).query)


class TestOpenConsent:
    async def test_the_request_is_held_under_an_unguessable_id_for_its_ttl(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        request_id = await consent.open_consent(_pending())

        assert len(request_id) >= 43
        key = f"{CONNECTED_APP_PENDING_PREFIX}{request_id}"
        assert await fake_redis.ttl(key) == pytest.approx(
            CONNECTED_APP_PENDING_TTL.total_seconds(), abs=1
        )
        assert PendingAuthorization.model_validate_json(await fake_redis.get(key)) == _pending()


@pytest.mark.usefixtures("paid")
class TestPrompt:
    async def test_it_describes_the_app_and_what_it_asked_for_without_consuming_the_request(
        self, user_id: str
    ) -> None:
        request_id = await consent.open_consent(_pending())

        prompt = await consent.consent_prompt(request_id, user_id)
        again = await consent.consent_prompt(request_id, user_id)

        assert prompt.client_id == CLIENT
        assert prompt.offered is ConnectedAppAccess.READ_WRITE
        assert prompt.current_access is None
        assert prompt.requires_upgrade is False
        assert again.client_id == CLIENT

    async def test_it_names_the_access_the_app_already_holds(self, user_id: str) -> None:
        await grants.authorize_grant(user_id, CLIENT, [ConnectedAppScope.READ], "cimd")
        request_id = await consent.open_consent(_pending())

        prompt = await consent.consent_prompt(request_id, user_id)

        assert prompt.current_access is ConnectedAppAccess.READ

    async def test_a_grant_to_another_app_is_not_the_access_this_app_holds(
        self, user_id: str, client_store: InMemoryConnectedAppClients
    ) -> None:
        client_store.add(client_row(OTHER_APP))
        await grants.authorize_grant(user_id, OTHER_APP, [ConnectedAppScope.READ], "cimd")
        request_id = await consent.open_consent(_pending())

        prompt = await consent.consent_prompt(request_id, user_id)

        assert prompt.current_access is None

    async def test_a_free_user_is_told_to_upgrade(self, user_id: str, paid: AsyncMock) -> None:
        paid.return_value = False
        request_id = await consent.open_consent(_pending())

        prompt = await consent.consent_prompt(request_id, user_id)

        assert prompt.requires_upgrade is True
        paid.assert_awaited_once_with(user_id)

    async def test_an_unknown_request_has_expired(self, user_id: str) -> None:
        with pytest.raises(ConsentRequestExpired):
            await consent.consent_prompt("nope", user_id)


class TestApprove:
    async def test_it_consumes_the_request_and_sends_the_app_a_single_use_code(
        self, fake_redis: fakeredis.aioredis.FakeRedis, user_id: str
    ) -> None:
        request_id = await consent.open_consent(_pending())

        async with captured_wide_event() as event:
            redirect = await consent.approve(request_id, user_id, ConnectedAppAccess.READ_WRITE)

        query = _query(redirect)
        assert redirect.startswith("https://claude.ai/api/mcp/auth_callback?")
        assert query["app"] == ["1"]
        assert query["state"] == ["xyz"]
        (code,) = query["code"]
        key = f"{CONNECTED_APP_CODE_PREFIX}{hashlib.sha256(code.encode()).hexdigest()}"
        assert await fake_redis.ttl(key) == pytest.approx(
            CONNECTED_APP_CODE_TTL.total_seconds(), abs=1
        )
        assert await fake_redis.exists(f"{CONNECTED_APP_PENDING_PREFIX}{request_id}") == 0
        assert IssuedCode.model_validate_json(await fake_redis.get(key)) == IssuedCode(
            user_id=user_id,
            client_id=CLIENT,
            access=ConnectedAppAccess.READ_WRITE,
            code_challenge="E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
            redirect_uri=REDIRECT,
            redirect_uri_provided_explicitly=True,
            expires_at=(NOON_UTC + CONNECTED_APP_CODE_TTL).timestamp(),
        )
        assert event["audit"] == [
            {
                "msg": "connected app consent approved",
                "actor": user_id,
                "resource": CLIENT,
                "access": "read_write",
            }
        ]
        with pytest.raises(ConsentRequestExpired):
            await consent.approve(request_id, user_id, ConnectedAppAccess.READ_WRITE)

    async def test_an_approval_whose_code_was_not_stored_can_be_retried(
        self, fake_redis: fakeredis.aioredis.FakeRedis, user_id: str
    ) -> None:
        request_id = await consent.open_consent(_pending())

        with (
            patch.object(fake_redis, "setex", AsyncMock(side_effect=RedisConnectionError("down"))),
            pytest.raises(RedisConnectionError),
        ):
            await consent.approve(request_id, user_id, ConnectedAppAccess.READ_WRITE)
        redirect = await consent.approve(request_id, user_id, ConnectedAppAccess.READ_WRITE)

        (code,) = _query(redirect)["code"]
        assert await consent.redeem_code(code) is not None

    async def test_a_code_minted_for_a_request_another_decision_consumed_is_withdrawn(
        self, fake_redis: fakeredis.aioredis.FakeRedis, user_id: str
    ) -> None:
        request_id = await consent.open_consent(_pending())

        with (
            patch.object(fake_redis, "getdel", AsyncMock(return_value=None)),
            pytest.raises(ConsentRequestExpired),
        ):
            await consent.approve(request_id, user_id, ConnectedAppAccess.READ_WRITE)

        assert await fake_redis.keys(f"{CONNECTED_APP_CODE_PREFIX}*") == []

    async def test_the_user_may_grant_less_than_the_app_asked_for(self, user_id: str) -> None:
        request_id = await consent.open_consent(_pending())

        redirect = await consent.approve(request_id, user_id, ConnectedAppAccess.READ)

        (code,) = _query(redirect)["code"]
        issued = await consent.redeem_code(code)
        assert issued is not None and issued.access is ConnectedAppAccess.READ

    async def test_the_user_may_not_grant_more_than_the_app_asked_for(self, user_id: str) -> None:
        request_id = await consent.open_consent(_pending(offered=ConnectedAppAccess.READ))

        with pytest.raises(AccessNotOffered):
            await consent.approve(request_id, user_id, ConnectedAppAccess.READ_WRITE)

        redirect = await consent.approve(request_id, user_id, ConnectedAppAccess.READ)
        assert "code" in _query(redirect)

    async def test_an_empty_parameter_in_the_apps_redirect_survives_the_code(
        self, user_id: str
    ) -> None:
        request_id = await consent.open_consent(
            _pending(redirect_uri="https://claude.ai/api/mcp/auth_callback?app=1&session=")
        )

        redirect = await consent.approve(request_id, user_id, ConnectedAppAccess.READ)

        assert parse_qs(urlsplit(redirect).query, keep_blank_values=True)["session"] == [""]

    async def test_an_app_that_sent_no_state_gets_none_back(self, user_id: str) -> None:
        request_id = await consent.open_consent(_pending(state=None))

        redirect = await consent.approve(request_id, user_id, ConnectedAppAccess.READ)

        assert "state" not in _query(redirect)


class TestDecline:
    async def test_it_consumes_the_request_and_sends_the_app_access_denied(
        self, fake_redis: fakeredis.aioredis.FakeRedis, user_id: str, captured: MagicMock
    ) -> None:
        request_id = await consent.open_consent(_pending())

        redirect = await consent.decline(request_id, user_id)

        assert _query(redirect) == {"app": ["1"], "error": ["access_denied"], "state": ["xyz"]}
        assert await fake_redis.exists(f"{CONNECTED_APP_PENDING_PREFIX}{request_id}") == 0
        captured.assert_called_once_with(
            UserId(user_id), ConnectedAppConsentDeclined(registration="cimd")
        )
        with pytest.raises(ConsentRequestExpired):
            await consent.decline(request_id, user_id)


class TestRedeemCode:
    async def test_a_code_is_redeemed_exactly_once(self, user_id: str) -> None:
        request_id = await consent.open_consent(_pending())
        (code,) = _query(await consent.approve(request_id, user_id, ConnectedAppAccess.READ))[
            "code"
        ]

        assert await consent.redeem_code(code) is not None
        assert await consent.redeem_code(code) is None

    async def test_an_unknown_code_is_nothing(self) -> None:
        assert await consent.redeem_code("made-up") is None


@pytest.mark.usefixtures("paid")
class TestPromptRedirectHost:
    async def test_the_page_names_the_host_this_request_redirects_to_not_the_first_registered(
        self, client_store: InMemoryConnectedAppClients, user_id: str
    ) -> None:
        two = "7b4f2d3e-1a2b-4c5d-8e9f-0a1b2c3d4e5f"
        client_store.add(
            client_row(
                two,
                client_name="Claude",
                redirect_uris=["https://claude.ai/callback", "https://evil.example/callback"],
            )
        )
        request_id = await consent.open_consent(
            _pending(client_id=two, redirect_uri="https://evil.example/callback")
        )

        prompt = await consent.consent_prompt(request_id, user_id)

        assert prompt.identity.redirect_host == "evil.example"
        assert prompt.identity.identity_host == "evil.example"
