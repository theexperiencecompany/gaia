"""A bot check the user passed once is not asked of their next browser, and nothing else is carried over."""

from __future__ import annotations

import time

from cryptography.fernet import Fernet
from fakeredis import FakeAsyncRedis
from playwright.sync_api import StorageState, StorageStateCookie
import pytest

from app.config.settings import settings
from app.constants.browser import BROWSER_CLEARANCE_KEY_PREFIX, BROWSER_CLEARANCE_TTL_SECONDS
from app.db.redis import redis_cache
from app.services.browser import storage_persistence as sp
from app.services.browser.clearance import forget_clearance, remember_clearance, with_clearance

pytestmark = pytest.mark.unit

_HOUR = 3600


@pytest.fixture(autouse=True)
def redis(monkeypatch: pytest.MonkeyPatch) -> FakeAsyncRedis:
    fake = FakeAsyncRedis(decode_responses=True)
    monkeypatch.setattr(redis_cache, "redis", fake)
    _use_key(monkeypatch, Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "BROWSER_PERSIST_LOGINS", True)
    return fake


def _use_key(monkeypatch: pytest.MonkeyPatch, key: str | None) -> None:
    monkeypatch.setattr(settings, "BROWSER_STATE_ENCRYPTION_KEY", key)
    monkeypatch.setattr(sp, "_cipher", None)


def _cookie(
    name: str, domain: str, value: str = "v", *, lasts: float = _HOUR
) -> StorageStateCookie:
    return {
        "name": name,
        "value": value,
        "domain": domain,
        "path": "/",
        "expires": time.time() + lasts if lasts else -1,
        "httpOnly": True,
        "secure": True,
    }


def _state(*cookies: StorageStateCookie) -> StorageState:
    return {"cookies": list(cookies), "origins": []}


async def _seeded(user_id: str = "u1") -> set[tuple[str | None, str | None]]:
    state = await with_clearance(user_id, None)
    return set() if state is None else {(c.get("domain"), c.get("value")) for c in state["cookies"]}


async def test_only_the_proof_of_a_passed_check_is_carried_to_the_next_browser() -> None:
    await remember_clearance(
        "u1",
        _state(
            _cookie("cf_clearance", ".jobs.example", "passed"),
            _cookie("lang", ".jobs.example", "de"),
            _cookie("sid", ".jobs.example", "signed-in"),
            _cookie("datadome", ".shop.example", "refused"),
        ),
    )

    assert await _seeded() == {(".jobs.example", "passed")}
    assert await _seeded("someone-else") == set()


async def test_each_site_keeps_its_latest_and_another_sites_is_not_lost() -> None:
    await remember_clearance("u1", _state(_cookie("cf_clearance", ".a.example", "old")))
    await remember_clearance("u1", _state(_cookie("aws-waf-token", ".b.example", "b")))
    await remember_clearance("u1", _state(_cookie("cf_clearance", ".a.example", "new")))

    assert await _seeded() == {(".a.example", "new"), (".b.example", "b")}


@pytest.mark.parametrize("lasts", [-1.0, 0.0], ids=["expired", "ends with the browser"])
async def test_one_that_no_longer_counts_is_not_kept(redis: FakeAsyncRedis, lasts: float) -> None:
    await remember_clearance("u1", _state(_cookie("cf_clearance", ".a.example", lasts=lasts)))

    assert await redis.keys() == []


async def test_a_run_that_passed_nothing_keeps_what_was_there() -> None:
    await remember_clearance("u1", _state(_cookie("cf_clearance", ".a.example", "a")))
    await remember_clearance("u1", _state(_cookie("lang", ".a.example")))

    assert await _seeded() == {(".a.example", "a")}


async def test_a_saved_login_is_kept_whole_and_its_own_clearance_wins() -> None:
    await remember_clearance(
        "u1",
        _state(
            _cookie("cf_clearance", ".a.example", "jar"), _cookie("cf_clearance", ".b.example", "b")
        ),
    )
    login = _state(
        _cookie("sid", ".a.example", "me"), _cookie("cf_clearance", ".a.example", "login")
    )
    login["origins"] = [{"origin": "https://a.example", "localStorage": []}]

    state = await with_clearance("u1", login)

    assert state is not None
    assert [c.get("value") for c in state["cookies"]] == ["me", "login", "b"]
    assert state["origins"] == login["origins"]


async def test_a_user_with_nothing_kept_starts_exactly_as_before() -> None:
    login = _state(_cookie("sid", ".a.example"))

    assert await with_clearance("u1", None) is None
    assert await with_clearance("u1", login) is login


async def test_it_is_encrypted_at_rest_and_expires(redis: FakeAsyncRedis) -> None:
    await remember_clearance("u1", _state(_cookie("cf_clearance", ".a.example", "s3cret-proof")))

    key = f"{BROWSER_CLEARANCE_KEY_PREFIX}u1"
    stored = await redis.get(key)
    assert stored
    assert "s3cret-proof" not in stored
    assert "a.example" not in stored
    assert 0 < await redis.ttl(key) <= BROWSER_CLEARANCE_TTL_SECONDS


@pytest.mark.parametrize("off", ["no key", "opted out"])
async def test_a_deployment_that_keeps_no_logins_keeps_no_checks(
    redis: FakeAsyncRedis, monkeypatch: pytest.MonkeyPatch, off: str
) -> None:
    if off == "no key":
        _use_key(monkeypatch, None)
    else:
        monkeypatch.setattr(settings, "BROWSER_PERSIST_LOGINS", False)

    await remember_clearance("u1", _state(_cookie("cf_clearance", ".a.example")))

    assert await redis.keys() == []
    assert await _seeded() == set()


async def test_after_the_key_changes_the_old_jar_is_ignored_and_replaced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await remember_clearance("u1", _state(_cookie("cf_clearance", ".a.example", "old")))
    _use_key(monkeypatch, Fernet.generate_key().decode())

    assert await _seeded() == set()
    await remember_clearance("u1", _state(_cookie("cf_clearance", ".b.example", "new")))
    assert await _seeded() == {(".b.example", "new")}


async def test_forgetting_a_site_drops_its_checks_and_forgetting_all_drops_every_one(
    redis: FakeAsyncRedis,
) -> None:
    await remember_clearance(
        "u1",
        _state(
            _cookie("cf_clearance", ".a.example", "a"),
            _cookie("cf_clearance", "www.a.example", "sub"),
            _cookie("cf_clearance", ".b.example", "b"),
        ),
    )

    await forget_clearance("u1", "a.example")
    assert await _seeded() == {(".b.example", "b")}

    await forget_clearance("u1")
    assert await redis.keys() == []
