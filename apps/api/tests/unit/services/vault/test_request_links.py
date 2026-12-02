"""A secret request lives until it expires; its one-time link opens it once, for its owner, and dies with it."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import BaseModel
import pytest

from app.constants.one_time_links import OneTimeLinkKind
from app.constants.vault import SECRET_REQUEST_TTL_SECONDS, VaultItemKind
from app.db.repositories.one_time_links import one_time_link_repository
from app.models.secret_request_models import SecretLinkBinding, SecretRequest
from app.schemas.vault import ConnectorKeyTarget, VaultItemTarget
from app.services.vault import request_links
from app.services.vault.request_links import (
    SecretRequestNotFoundError,
    link_for,
    open_link,
    open_request,
    owned_request,
    send_connect_secret_link,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.vault import VaultSecretRequested

USER = "507f1f77bcf86cd799439011"
OTHER = "507f1f77bcf86cd799439012"
TARGET = VaultItemTarget(item_kind=VaultItemKind.LOGIN, name="GitHub", hosts=["github.com"])


class _Redis:
    """The secret-request repository's own contract, kept in a dict."""

    def __init__(self, accepts: bool = True) -> None:
        self.accepts = accepts
        self.requests: dict[str, tuple[SecretRequest, int]] = {}

    async def save(self, request: SecretRequest, ttl: int) -> bool:
        if self.accepts:
            self.requests[request.id] = (request, ttl)
        return self.accepts

    async def get(self, request_id: str) -> SecretRequest | None:
        stored = self.requests.get(request_id)
        return stored[0] if stored else None


class _Links:
    """The one-time link service's contract, kept in a dict: mint, read without spending, spend once."""

    def __init__(self, accepts: bool = True) -> None:
        self.accepts = accepts
        self.codes: dict[str, tuple[BaseModel, int]] = {}

    async def mint(self, kind: OneTimeLinkKind, binding: BaseModel, ttl: int) -> str | None:
        assert kind is OneTimeLinkKind.SECRET_REQUEST
        if not self.accepts or ttl <= 0:
            return None
        code = f"code-{len(self.codes) + 1}"
        self.codes[code] = (binding, ttl)
        return f"https://web.test/secret/{code}"

    async def peek(
        self, kind: OneTimeLinkKind, code: str, model: type[SecretLinkBinding]
    ) -> SecretLinkBinding | None:
        assert kind is OneTimeLinkKind.SECRET_REQUEST
        stored = self.codes.get(code)
        return model.model_validate(stored[0].model_dump()) if stored else None

    async def spend(
        self, kind: OneTimeLinkKind, code: str, model: type[SecretLinkBinding]
    ) -> SecretLinkBinding | None:
        assert kind is OneTimeLinkKind.SECRET_REQUEST
        stored = self.codes.pop(code, None)
        return model.model_validate(stored[0].model_dump()) if stored else None


@pytest.fixture
def redis() -> Iterator[_Redis]:
    store = _Redis()
    with patch.object(request_links, "secret_request_repository", store):
        yield store


@pytest.fixture
def links() -> Iterator[_Links]:
    store = _Links()
    with (
        patch.object(request_links, "mint_link", store.mint),
        patch.object(one_time_link_repository, "peek", store.peek),
        patch.object(one_time_link_repository, "spend", store.spend),
    ):
        yield store


def _request(expires_in: timedelta, user_id: str = USER) -> SecretRequest:
    return SecretRequest(
        id="req-1",
        user_id=user_id,
        target=TARGET,
        reason="to sign in",
        expires_at=datetime.now(UTC) + expires_in,
    )


async def test_an_opened_request_is_stored_for_its_ttl_and_counted_once(redis: _Redis) -> None:
    before = datetime.now(UTC)
    with patch.object(request_links, "capture", MagicMock()) as captured:
        request = await open_request(USER, TARGET, "to sign in", "conv-1", by_link=True)

    stored, ttl = redis.requests[request.id]
    assert stored == request
    assert ttl == SECRET_REQUEST_TTL_SECONDS
    assert (request.user_id, request.target, request.reason) == (USER, TARGET, "to sign in")
    assert (request.conversation_id, request.by_link) == ("conv-1", True)
    assert len(request.id) == 32
    assert request.expires_at - before >= timedelta(seconds=SECRET_REQUEST_TTL_SECONDS)
    assert request.expires_at - datetime.now(UTC) <= timedelta(seconds=SECRET_REQUEST_TTL_SECONDS)
    captured.assert_called_once_with(
        UserId(USER), VaultSecretRequested(kind="vault_item", by_link=True)
    )


async def test_a_request_that_could_not_be_stored_is_refused_and_not_counted() -> None:
    with (
        patch.object(request_links, "secret_request_repository", _Redis(accepts=False)),
        patch.object(request_links, "capture", MagicMock()) as captured,
        pytest.raises(SecretRequestNotFoundError, match="^the request could not be stored$"),
    ):
        await open_request(USER, TARGET, "to sign in", None, by_link=False)

    captured.assert_not_called()


async def test_a_link_binds_its_owner_and_request_and_lives_as_long_as_the_request(
    links: _Links,
) -> None:
    url = await link_for(_request(timedelta(seconds=600)))

    binding, ttl = links.codes[url.rsplit("/", 1)[1]]
    assert binding == SecretLinkBinding(user_id=USER, request_id="req-1")
    assert 598 <= ttl <= 600


async def test_a_request_with_one_second_left_still_gets_a_one_second_link(links: _Links) -> None:
    await link_for(_request(timedelta(seconds=1.5)))

    [(_, ttl)] = links.codes.values()
    assert ttl == 1


@pytest.mark.parametrize(
    "left", [timedelta(seconds=-5), timedelta(seconds=-0.5), timedelta(seconds=0.5)]
)
async def test_an_expired_request_gets_no_link(links: _Links, left: timedelta) -> None:
    with pytest.raises(SecretRequestNotFoundError, match="^the link could not be stored$"):
        await link_for(_request(left))

    assert links.codes == {}


async def test_a_link_that_could_not_be_stored_is_refused(links: _Links) -> None:
    links.accepts = False

    with pytest.raises(SecretRequestNotFoundError, match="^the link could not be stored$"):
        await link_for(_request(timedelta(seconds=600)))


async def test_only_the_owner_reads_a_request_and_another_user_sees_it_missing(
    redis: _Redis,
) -> None:
    request = _request(timedelta(seconds=600))
    await redis.save(request, 600)

    assert await owned_request(USER, "req-1") == request
    with pytest.raises(SecretRequestNotFoundError, match="^req-1$"):
        await owned_request(OTHER, "req-1")
    with pytest.raises(SecretRequestNotFoundError, match="^nope$"):
        await owned_request(USER, "nope")


async def test_a_link_opens_its_request_once_for_its_owner(redis: _Redis, links: _Links) -> None:
    request = _request(timedelta(seconds=600))
    await redis.save(request, 600)
    code = (await link_for(request)).rsplit("/", 1)[1]

    assert await open_link(USER, code) == request
    with pytest.raises(SecretRequestNotFoundError, match=f"^{code}$"):
        await open_link(USER, code)


async def test_someone_else_opening_the_link_neither_reads_it_nor_spends_it(
    redis: _Redis, links: _Links
) -> None:
    request = _request(timedelta(seconds=600))
    await redis.save(request, 600)
    code = (await link_for(request)).rsplit("/", 1)[1]

    with pytest.raises(SecretRequestNotFoundError, match=f"^{code}$"):
        await open_link(OTHER, code)
    assert await open_link(USER, code) == request


async def test_a_link_another_tab_spent_first_opens_nothing(redis: _Redis, links: _Links) -> None:
    request = _request(timedelta(seconds=600))
    await redis.save(request, 600)
    code = (await link_for(request)).rsplit("/", 1)[1]

    async def spent_meanwhile(
        kind: OneTimeLinkKind, code: str, model: type[SecretLinkBinding]
    ) -> SecretLinkBinding | None:
        return None

    with (
        patch.object(one_time_link_repository, "spend", spent_meanwhile),
        pytest.raises(SecretRequestNotFoundError, match=f"^{code}$"),
    ):
        await open_link(USER, code)


async def test_a_link_to_a_request_already_saved_opens_nothing_and_stays_unspent(
    redis: _Redis, links: _Links
) -> None:
    code = (await link_for(_request(timedelta(seconds=600)))).rsplit("/", 1)[1]

    with pytest.raises(SecretRequestNotFoundError, match="^req-1$"):
        await open_link(USER, code)
    assert code in links.codes


async def test_a_chat_user_is_sent_the_link_to_the_request_opened_for_their_integration(
    redis: _Redis, links: _Links
) -> None:
    target = ConnectorKeyTarget(integration_id="github")
    with (
        patch.object(request_links, "capture", MagicMock()),
        patch.object(request_links, "tell_secret_link", AsyncMock()) as told,
    ):
        await send_connect_secret_link(
            target,
            user_id=USER,
            conversation_id="conv-1",
            integration_name="GitHub",
            ask_id="ask-1",
        )

    [(request, _)] = redis.requests.values()
    assert (request.target, request.user_id, request.by_link) == (target, USER, True)
    assert (request.reason, request.conversation_id) == ("to connect GitHub to GAIA", "conv-1")
    [code] = links.codes
    told.assert_awaited_once_with(
        "conv-1", USER, "Connect GitHub", "ask-1", f"https://web.test/secret/{code}"
    )
