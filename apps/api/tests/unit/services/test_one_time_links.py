"""A one-time link: a fresh code per mint, spent once, read without spending, and never across kinds."""

import fakeredis.aioredis
from pydantic import BaseModel
import pytest

from app.config.settings import settings
from app.constants.one_time_links import ONE_TIME_LINK_PATHS, OneTimeLinkKind
from app.db.repositories.one_time_links import one_time_link_repository
from app.services.one_time_links import mint_link


class _Binding(BaseModel):
    user_id: str


def _code(url: str | None) -> str:
    assert url is not None
    return url.rsplit("/", 1)[1]


@pytest.mark.usefixtures("fake_redis")
async def test_a_code_is_read_without_spending_then_spent_once() -> None:
    url = await mint_link(OneTimeLinkKind.SECRET_REQUEST, _Binding(user_id="u1"), 600)
    code = _code(url)

    assert url == (
        f"{settings.FRONTEND_URL.rstrip('/')}"
        f"{ONE_TIME_LINK_PATHS[OneTimeLinkKind.SECRET_REQUEST]}/{code}"
    )
    assert len(code) == 22
    assert await one_time_link_repository.peek(
        OneTimeLinkKind.SECRET_REQUEST, code, _Binding
    ) == _Binding(user_id="u1")
    assert await one_time_link_repository.spend(
        OneTimeLinkKind.SECRET_REQUEST, code, _Binding
    ) == _Binding(user_id="u1")
    assert (
        await one_time_link_repository.spend(OneTimeLinkKind.SECRET_REQUEST, code, _Binding) is None
    )
    assert (
        await one_time_link_repository.peek(OneTimeLinkKind.SECRET_REQUEST, code, _Binding) is None
    )


@pytest.mark.usefixtures("fake_redis")
async def test_a_code_of_one_kind_opens_nothing_of_another() -> None:
    code = _code(await mint_link(OneTimeLinkKind.CONNECT, _Binding(user_id="u1"), 600))

    assert (
        await one_time_link_repository.spend(OneTimeLinkKind.SECRET_REQUEST, code, _Binding) is None
    )
    assert await one_time_link_repository.spend(OneTimeLinkKind.CONNECT, code, _Binding) is not None


async def test_a_code_lives_for_its_ttl_and_a_dead_lifetime_mints_nothing(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    code = _code(await mint_link(OneTimeLinkKind.CONNECT, _Binding(user_id="u1"), 600))
    last_second = _code(await mint_link(OneTimeLinkKind.CONNECT, _Binding(user_id="u1"), 1))

    assert 598 <= await fake_redis.ttl(f"{OneTimeLinkKind.CONNECT.value}:{code}") <= 600
    assert await fake_redis.exists(f"{OneTimeLinkKind.CONNECT.value}:{last_second}") == 1
    assert await mint_link(OneTimeLinkKind.CONNECT, _Binding(user_id="u1"), 0) is None


@pytest.mark.usefixtures("fake_redis")
async def test_a_link_is_on_the_frontend_whatever_slash_its_url_ends_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://web.test/")

    url = await mint_link(OneTimeLinkKind.CONNECT, _Binding(user_id="u1"), 600)

    assert url == f"https://web.test/connect/{_code(url)}"
