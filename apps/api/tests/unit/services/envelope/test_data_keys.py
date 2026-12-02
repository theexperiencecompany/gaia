"""A user's data key is made once, stored only wrapped by the KEK, cached briefly, and re-wrapped without touching a sealed value."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
import secrets
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.sql import Delete, Insert, Select

from app.models.vault_db_models import UserDataKey
from app.services.envelope import data_keys
from app.services.envelope.cipher import INSTANCE_OWNER
from app.services.envelope.data_keys import (
    DATA_KEY_VERSION,
    RewrapReport,
    data_key,
    delete_data_key,
    forget_cached,
    rewrap_all,
)
from app.services.envelope.kek import DataKeyOwner, KekError
from tests.fake_db import FakeSession, session_in, sql_params, sql_text

MODULE = "app.services.envelope.data_keys"
SECRET = bytes(range(32))


class _Kek:
    """A KEK that wraps by writing the key in hex under its own name and key id."""

    def __init__(self, name: str = "env", key_id: str = "1") -> None:
        self.name = name
        self.key_id = key_id
        self.wrapped: list[tuple[DataKeyOwner, bytes]] = []
        self.unwrapped: list[tuple[DataKeyOwner, str]] = []

    async def new_data_key(self, owner: DataKeyOwner) -> tuple[bytes, str]:
        fresh = secrets.token_bytes(32)
        return fresh, await self.wrap(owner, fresh)

    async def wrap(self, owner: DataKeyOwner, data_key: bytes) -> str:
        self.wrapped.append((owner, data_key))
        return f"{self.name}.{self.key_id}.{data_key.hex()}"

    async def unwrap(self, owner: DataKeyOwner, wrapped: str) -> bytes:
        self.unwrapped.append((owner, wrapped))
        return bytes.fromhex(wrapped.rsplit(".", 1)[1])


def _row(user_id: str = "u1", wrapped: str | None = None, kek: str = "env") -> UserDataKey:
    return UserDataKey(
        user_id=user_id,
        version=DATA_KEY_VERSION,
        wrapped=wrapped or f"{kek}.1.{SECRET.hex()}",
        kek=kek,
    )


@pytest.fixture(autouse=True)
def _empty_cache() -> Iterator[None]:
    forget_cached()
    yield
    forget_cached()


async def test_an_existing_data_key_is_unwrapped_for_its_owner_and_then_served_from_cache() -> None:
    kek = _Kek()
    row = _row()
    session = FakeSession(objects=[(UserDataKey, "u1", row)])

    with patch(f"{MODULE}.current_kek", return_value=kek), session_in(MODULE, session):
        first = await data_key("u1")
        second = await data_key("u1")

    assert (first.user_id, first.version, first.secret) == ("u1", DATA_KEY_VERSION, SECRET)
    assert second is first
    assert kek.unwrapped == [(DataKeyOwner("u1", DATA_KEY_VERSION), row.wrapped)]
    assert session.gets == [(UserDataKey, "u1", False)]


async def test_a_data_key_wrapped_by_another_kek_is_refused_naming_both() -> None:
    session = FakeSession(objects=[(UserDataKey, "u1", _row(kek="aws"))])

    with (
        patch(f"{MODULE}.current_kek", return_value=_Kek()),
        session_in(MODULE, session),
        pytest.raises(KekError) as refused,
    ):
        await data_key("u1")

    assert str(refused.value) == (
        "u1's data key is wrapped by the aws KEK, but this deployment wraps with env: "
        "re-wrap it (scripts/vault_rewrap.py) before using it"
    )


class _ReadBackSession(FakeSession):
    """Holds no key until the insert, then reads back the row the KEK wrapped."""

    def __init__(self, kek: _Kek, stored: UserDataKey) -> None:
        super().__init__()
        self._kek, self._stored = kek, stored

    async def get(
        self, model: type, key: str, populate_existing: bool = False
    ) -> UserDataKey | None:
        self.gets.append((model, key, populate_existing))
        if not populate_existing:
            return None
        self._stored.wrapped = f"env.1.{self._kek.wrapped[0][1].hex()}"
        return self._stored


async def test_the_first_need_makes_a_fresh_key_and_stores_it_wrapped_never_plain() -> None:
    kek = _Kek()
    session = _ReadBackSession(kek, _row(wrapped="placeholder"))
    with patch(f"{MODULE}.current_kek", return_value=kek), session_in(MODULE, session):
        key = await data_key("u1")

    [(owner, fresh)] = kek.wrapped
    assert owner == DataKeyOwner("u1", DATA_KEY_VERSION)
    assert len(fresh) == 32
    assert key.secret == fresh
    [insert] = session.executed
    assert isinstance(insert, Insert)
    params = sql_params(insert)
    assert (params["user_id"], params["version"], params["kek"]) == ("u1", 1, "env")
    assert params["wrapped"] == f"env.1.{fresh.hex()}"
    assert fresh.hex() not in str(params["user_id"])
    assert "ON CONFLICT (user_id) DO NOTHING" in sql_text(insert)
    assert session.commits == 1
    assert session.gets == [(UserDataKey, "u1", False), (UserDataKey, "u1", True)]


async def test_a_key_that_is_not_there_after_the_insert_is_a_loud_failure() -> None:
    session = FakeSession()

    with (
        patch(f"{MODULE}.current_kek", return_value=_Kek()),
        session_in(MODULE, session),
        pytest.raises(KekError) as lost,
    ):
        await data_key("u1")

    assert str(lost.value) == "u1's data key was not stored"


async def test_deleting_a_data_key_removes_the_row_and_the_cached_key() -> None:
    session = FakeSession(objects=[(UserDataKey, "u1", _row()), (UserDataKey, "u2", _row("u2"))])
    with patch(f"{MODULE}.current_kek", return_value=_Kek()), session_in(MODULE, session):
        await data_key("u1")
        await data_key("u2")

    delete_session = FakeSession()
    with session_in(MODULE, delete_session):
        await delete_data_key("u1")

    [statement] = delete_session.executed
    assert isinstance(statement, Delete)
    assert "user_data_keys" in sql_text(statement)
    assert sql_params(statement) == {"user_id_1": "u1"}
    assert "WHERE user_data_keys.user_id = %(user_id_1)s" in sql_text(statement)
    assert delete_session.commits == 1
    assert "u1" not in data_keys._cache
    assert "u2" in data_keys._cache


async def test_the_instance_data_key_is_never_deleted_with_an_account() -> None:
    session = FakeSession()
    with (
        session_in(MODULE, session),
        pytest.raises(
            ValueError, match="^the instance data key is not a user's: it is never deleted"
        ),
    ):
        await delete_data_key(INSTANCE_OWNER)

    assert session.executed == []


async def test_rewrapping_moves_only_the_stale_keys_and_leaves_every_sealed_value_alone() -> None:
    target = _Kek(name="infisical", key_id="kms-2")
    old = _Kek(name="env")
    current = _row("u-current", wrapped=f"infisical.kms-2.{SECRET.hex()}", kek="infisical")
    stale = _row("u-stale", wrapped=f"env.1.{SECRET.hex()}")
    session = FakeSession(results=[[current, stale]])
    wrapped_by: list[str] = []

    def kek_for(wrapped: str) -> _Kek:
        wrapped_by.append(wrapped)
        return old

    before = stale.wrapped_at
    with patch(f"{MODULE}.kek_for_wrapped", kek_for), session_in(MODULE, session):
        moved = await rewrap_all(target, apply=True)

    assert moved == RewrapReport(moved=1, unreadable=())
    assert wrapped_by == [f"env.1.{SECRET.hex()}"]
    assert old.unwrapped == [(DataKeyOwner("u-stale", DATA_KEY_VERSION), f"env.1.{SECRET.hex()}")]
    assert target.wrapped == [(DataKeyOwner("u-stale", DATA_KEY_VERSION), SECRET)]
    assert stale.wrapped == f"infisical.kms-2.{SECRET.hex()}"
    assert stale.kek == "infisical"
    assert stale.wrapped_at is not before
    assert current.wrapped == f"infisical.kms-2.{SECRET.hex()}"
    assert session.commits == 1
    [select] = session.executed
    assert isinstance(select, Select)
    assert "FROM user_data_keys" in sql_text(select)
    assert stale.wrapped_at.tzinfo is not None
    assert datetime.now(UTC) - stale.wrapped_at < timedelta(minutes=1)


async def test_a_dry_run_counts_the_stale_keys_and_changes_nothing() -> None:
    target = _Kek(name="infisical", key_id="kms-2")
    stale = _row("u-stale")
    original = stale.wrapped
    session = FakeSession(results=[[stale]])
    forgotten = MagicMock()

    with (
        patch(f"{MODULE}.kek_for_wrapped", return_value=_Kek()),
        patch(f"{MODULE}.forget_cached", forgotten),
        session_in(MODULE, session),
    ):
        moved = await rewrap_all(target, apply=False)

    assert moved == RewrapReport(moved=1, unreadable=())
    assert stale.wrapped == original
    assert (stale.kek, target.wrapped, session.commits) == ("env", [], 0)
    forgotten.assert_called_once_with()


async def test_a_key_already_under_the_targets_current_key_is_never_unwrapped() -> None:
    target = _Kek(name="env", key_id="2")
    fresh = _row("u1", wrapped=f"env.2.{SECRET.hex()}")
    session = FakeSession(results=[[fresh]])

    with (
        patch(f"{MODULE}.kek_for_wrapped", side_effect=AssertionError("unwrapped")),
        session_in(MODULE, session),
    ):
        assert await rewrap_all(target, apply=True) == RewrapReport(moved=0, unreadable=())


def test_forgetting_a_user_who_was_never_cached_is_harmless() -> None:
    forget_cached("never-cached")


class _CorruptFor(_Kek):
    """A KEK whose wrap for one owner no longer opens."""

    def __init__(self, corrupt: str) -> None:
        super().__init__()
        self.corrupt = corrupt

    async def unwrap(self, owner: DataKeyOwner, wrapped: str) -> bytes:
        if owner.user_id == self.corrupt:
            raise KekError("did not open")
        return await super().unwrap(owner, wrapped)


async def test_a_key_that_does_not_open_is_named_and_every_other_key_still_moves() -> None:
    # The bad key comes first: the keys after it still move.
    bad, good, other = _row("u2"), _row("u1"), _row("u3")
    session = FakeSession(results=[[bad, good, other]])
    target = _Kek(key_id="2")

    with (
        patch(f"{MODULE}.kek_for_wrapped", return_value=_CorruptFor("u2")),
        session_in(MODULE, session),
    ):
        report = await rewrap_all(target, apply=True)

    assert report == RewrapReport(moved=2, unreadable=("u2",))
    assert good.wrapped == other.wrapped == f"env.2.{SECRET.hex()}"
    assert bad.wrapped == f"env.1.{SECRET.hex()}"
    assert session.commits == 1
