"""A secret request lives until it expires, its link names it and dies with it, and only its owner reads it."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

from app.config.settings import settings
from app.constants.vault import SECRET_REQUEST_PATH, SECRET_REQUEST_TTL_SECONDS
from app.models.secret_request_models import SecretRequest
from app.models.vault_db_models import VaultItemKind
from app.schemas.vault import VaultItemTarget
from app.services.vault import request_links
from app.services.vault.request_links import (
    SecretRequestNotFoundError,
    link_for,
    open_request,
    owned_request,
    request_by_code,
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
        self.codes: dict[str, tuple[str, int]] = {}

    async def save(self, request: SecretRequest, ttl: int) -> bool:
        if self.accepts:
            self.requests[request.id] = (request, ttl)
        return self.accepts

    async def get(self, request_id: str) -> SecretRequest | None:
        stored = self.requests.get(request_id)
        return stored[0] if stored else None

    async def save_code(self, code: str, request_id: str, ttl: int) -> bool:
        if self.accepts:
            self.codes[code] = (request_id, ttl)
        return self.accepts

    async def request_id_for(self, code: str) -> str | None:
        stored = self.codes.get(code)
        return stored[0] if stored else None


@pytest.fixture
def redis() -> Iterator[_Redis]:
    store = _Redis()
    with patch.object(request_links, "secret_request_repository", store):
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


async def test_a_link_is_a_fresh_code_on_the_frontend_that_lives_as_long_as_the_request(
    redis: _Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://web.test/")

    first = await link_for(_request(timedelta(seconds=600)))
    second = await link_for(_request(timedelta(seconds=600)))

    prefix = f"https://web.test{SECRET_REQUEST_PATH}/"
    assert first.startswith(prefix)
    code = first.removeprefix(prefix)
    assert len(code) == 22
    assert first != second
    request_id, ttl = redis.codes[code]
    assert request_id == "req-1"
    assert 598 <= ttl <= 600


async def test_a_request_with_one_second_left_still_gets_a_one_second_link(redis: _Redis) -> None:
    await link_for(_request(timedelta(seconds=1.5)))

    [(_, ttl)] = redis.codes.values()
    assert ttl == 1


@pytest.mark.parametrize(
    "left", [timedelta(seconds=-5), timedelta(seconds=-0.5), timedelta(seconds=0.5)]
)
async def test_an_expired_request_gets_no_link(redis: _Redis, left: timedelta) -> None:
    with pytest.raises(SecretRequestNotFoundError, match="^the link could not be stored$"):
        await link_for(_request(left))

    assert redis.codes == {}


async def test_a_link_that_could_not_be_stored_is_refused() -> None:
    with (
        patch.object(request_links, "secret_request_repository", _Redis(accepts=False)),
        pytest.raises(SecretRequestNotFoundError, match="^the link could not be stored$"),
    ):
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


async def test_a_code_opens_its_request_for_the_owner_only(redis: _Redis) -> None:
    request = _request(timedelta(seconds=600))
    await redis.save(request, 600)
    await redis.save_code("code-1", "req-1", 600)

    assert await request_by_code(USER, "code-1") == request
    with pytest.raises(SecretRequestNotFoundError, match="^other-code$"):
        await request_by_code(USER, "other-code")
    with pytest.raises(SecretRequestNotFoundError, match="^req-1$"):
        await request_by_code(OTHER, "code-1")
