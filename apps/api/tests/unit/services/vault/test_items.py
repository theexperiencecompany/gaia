"""Vault items: each value sealed into its own cell, one user's items never another's, and a rule broken says so."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from pydantic import SecretStr
import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql import Delete

from app.constants.vault import SANDBOX_PLACE, SANDBOX_SCOPE, VAULT_MAX_ITEMS_PER_USER
from app.models.vault_db_models import VaultGrant, VaultItem, VaultItemKind
from app.schemas.vault import CreateVaultItemRequest, UpdateVaultItemRequest
from app.services.mcp.credential_cipher import VaultCell, VaultField
from app.services.vault.items import (
    VaultItemInvalidError,
    VaultItemNotFoundError,
    check_shape,
    create_item,
    delete_item,
    find_item,
    list_items,
    to_response,
    touch_used,
    update_item,
)
from tests.fake_db import FakeSession, session_in, sql_params, sql_text

MODULE = "app.services.vault.items"
USER = "u1"
NOW = datetime(2026, 12, 1, tzinfo=UTC)
LATER = NOW + timedelta(days=1)


class _Session(FakeSession):
    """A session whose refresh fills the columns Postgres defaults."""

    async def refresh(self, row: object) -> None:
        await super().refresh(row)
        if isinstance(row, VaultItem):
            row.created_at = row.created_at or NOW
            row.secret_updated_at = row.secret_updated_at or NOW


@contextmanager
def _sealing() -> Iterator[list[tuple[VaultCell, str]]]:
    """Seal as 'sealed:<field>:<plaintext>', recording the cell each value went into."""
    sealed: list[tuple[VaultCell, str]] = []

    async def seal(cell: VaultCell, plaintext: str) -> str:
        sealed.append((cell, plaintext))
        return f"sealed:{cell.field.value}:{plaintext}"

    with patch(f"{MODULE}.seal", seal):
        yield sealed


def _item(
    kind: VaultItemKind = VaultItemKind.LOGIN,
    hosts: list[str] | None = None,
    user_id: str = USER,
    **columns: object,
) -> VaultItem:
    item = VaultItem(
        id="item-1",
        user_id=user_id,
        name="GitHub",
        kind=kind,
        hosts=["github.com"] if hosts is None else hosts,
        secret="sealed:secret:pw",
        created_at=NOW,
        secret_updated_at=NOW,
    )
    for column, value in columns.items():
        setattr(item, column, value)
    return item


def _grant(grant_id: int, scope: str, expires_at: datetime | None = None) -> VaultGrant:
    return VaultGrant(
        id=grant_id,
        user_id=USER,
        item_id="item-1",
        scope=scope,
        granted_at=NOW,
        expires_at=expires_at,
    )


@pytest.mark.parametrize(
    ("kind", "hosts", "username", "totp", "says"),
    [
        (VaultItemKind.LOGIN, [], True, True, "A login needs the site it signs in to."),
        (VaultItemKind.API_KEY, [], True, False, "An API key has no username or 2FA code."),
        (VaultItemKind.API_KEY, [], False, True, "An API key has no username or 2FA code."),
        (VaultItemKind.NOTE, ["a.com"], False, False, "A note has no site, username or 2FA code."),
        (VaultItemKind.NOTE, [], True, False, "A note has no site, username or 2FA code."),
        (VaultItemKind.NOTE, [], False, True, "A note has no site, username or 2FA code."),
    ],
)
def test_an_item_whose_parts_break_its_kinds_rules_is_refused(
    kind: VaultItemKind, hosts: list[str], username: bool, totp: bool, says: str
) -> None:
    with pytest.raises(VaultItemInvalidError) as refused:
        check_shape(kind, hosts, username, totp)

    assert str(refused.value) == says


@pytest.mark.parametrize(
    ("kind", "hosts", "username", "totp"),
    [
        (VaultItemKind.LOGIN, ["a.com"], True, True),
        (VaultItemKind.LOGIN, ["a.com"], False, False),
        (VaultItemKind.API_KEY, [], False, False),
        (VaultItemKind.API_KEY, ["api.a.com"], False, False),
        (VaultItemKind.NOTE, [], False, False),
    ],
)
def test_an_item_whose_parts_fit_its_kind_passes(
    kind: VaultItemKind, hosts: list[str], username: bool, totp: bool
) -> None:
    check_shape(kind, hosts, username, totp)


def test_a_response_shows_what_an_item_has_and_only_its_standing_grants() -> None:
    item = _item(
        username="sealed",
        totp_seed="sealed",
        notes=None,
        last_used_at=LATER,
        hosts=["a.com", "b.com"],
    )
    grants = [
        _grant(1, "a.com"),
        _grant(2, SANDBOX_SCOPE),
        _grant(3, "once:abc", expires_at=LATER),
    ]

    response = to_response(item, grants)

    assert (response.id, response.name, response.kind) == ("item-1", "GitHub", VaultItemKind.LOGIN)
    assert response.hosts == ["a.com", "b.com"]
    assert (response.has_username, response.has_totp, response.has_notes) == (True, True, False)
    assert (response.created_at, response.secret_updated_at) == (NOW, NOW)
    assert response.last_used_at == LATER
    assert [(g.id, g.scope, g.place, g.granted_at) for g in response.grants] == [
        (1, "a.com", "a.com", NOW),
        (2, SANDBOX_SCOPE, SANDBOX_PLACE, NOW),
    ]


def test_a_response_marks_a_note_as_having_notes_and_no_other_value() -> None:
    response = to_response(_item(VaultItemKind.NOTE, [], notes="sealed"), [])

    assert (response.has_username, response.has_totp, response.has_notes) == (False, False, True)
    assert response.last_used_at is None


async def test_a_new_item_seals_each_value_into_its_own_cell_and_is_saved_for_its_user() -> None:
    session = _Session(scalars=[0])
    request = CreateVaultItemRequest(
        name="  GitHub  ",
        kind=VaultItemKind.LOGIN,
        hosts=["b.com", "a.com", "b.com"],
        username="octocat",
        secret=SecretStr("pw"),
        totp_seed=SecretStr("jbsw y3dp"),
        notes=SecretStr("recovery codes"),
    )

    with _sealing() as sealed, session_in(MODULE, session):
        response = await create_item(USER, request)

    [item] = session.added
    assert isinstance(item, VaultItem)
    assert (item.user_id, item.name, item.kind, item.hosts) == (
        USER,
        "GitHub",
        VaultItemKind.LOGIN,
        ["a.com", "b.com"],
    )
    assert len(item.id) == 32
    assert (item.username, item.secret) == ("sealed:username:octocat", "sealed:secret:pw")
    assert (item.totp_seed, item.notes) == (
        "sealed:totp_seed:JBSWY3DP",
        "sealed:notes:recovery codes",
    )
    assert [(c.user_id, c.item_id, c.field, text) for c, text in sealed] == [
        (USER, item.id, VaultField.USERNAME, "octocat"),
        (USER, item.id, VaultField.SECRET, "pw"),
        (USER, item.id, VaultField.TOTP_SEED, "JBSWY3DP"),
        (USER, item.id, VaultField.NOTES, "recovery codes"),
    ]
    assert datetime.now(UTC) - item.secret_updated_at < timedelta(minutes=1)
    assert session.commits == 1
    assert session.refreshed == [item]
    assert sql_params(session.executed[0]) == {"user_id_1": USER}
    counted = sql_text(session.executed[0])
    assert "count(*)" in counted
    assert "FROM vault_items WHERE vault_items.user_id = %(user_id_1)s" in counted
    assert (response.id, response.grants, response.has_notes) == (item.id, [], True)


async def test_a_blank_username_or_notes_is_stored_as_nothing() -> None:
    session = _Session(scalars=[None])
    request = CreateVaultItemRequest(
        name="Key",
        kind=VaultItemKind.API_KEY,
        secret=SecretStr("sk"),
        notes=SecretStr(""),
        username="",
    )

    with _sealing(), session_in(MODULE, session):
        await create_item(USER, request)

    [item] = session.added
    assert isinstance(item, VaultItem)
    assert (item.username, item.notes, item.totp_seed) == (None, None, None)


async def test_an_item_that_breaks_its_kinds_rules_is_refused_before_anything_is_stored() -> None:
    session = _Session()
    request = CreateVaultItemRequest(
        name="Key",
        kind=VaultItemKind.API_KEY,
        secret=SecretStr("sk"),
        totp_seed=SecretStr("JBSWY3DP"),
    )

    with _sealing() as sealed, session_in(MODULE, session):
        with pytest.raises(VaultItemInvalidError, match="no username or 2FA code"):
            await create_item(USER, request)

    assert (session.added, sealed) == ([], [])


@pytest.mark.parametrize("written", ["not a key!", "   ", "JBSW-Y3DP", "0189"])
async def test_a_2fa_key_that_is_not_base32_is_refused(written: str) -> None:
    request = CreateVaultItemRequest(
        name="GitHub",
        kind=VaultItemKind.LOGIN,
        hosts=["github.com"],
        secret=SecretStr("pw"),
        totp_seed=SecretStr(written),
    )

    with _sealing(), session_in(MODULE, _Session()):
        with pytest.raises(VaultItemInvalidError) as refused:
            await create_item(USER, request)

    assert (
        str(refused.value) == "The 2FA setup key should be the letters and digits the site shows."
    )


async def test_a_2fa_key_may_carry_base32_padding() -> None:
    session = _Session(scalars=[0])
    request = CreateVaultItemRequest(
        name="GitHub",
        kind=VaultItemKind.LOGIN,
        hosts=["github.com"],
        secret=SecretStr("pw"),
        totp_seed=SecretStr("AB2367=="),
    )

    with _sealing() as sealed, session_in(MODULE, session):
        await create_item(USER, request)

    assert ("AB2367==") in [text for _, text in sealed]


async def test_the_vault_holds_a_bounded_number_of_items_per_user() -> None:
    request = CreateVaultItemRequest(name="Key", kind=VaultItemKind.API_KEY, secret=SecretStr("sk"))

    with _sealing(), session_in(MODULE, _Session(scalars=[VAULT_MAX_ITEMS_PER_USER - 1])):
        await create_item(USER, request)
    session = _Session(scalars=[VAULT_MAX_ITEMS_PER_USER])
    with _sealing(), session_in(MODULE, session):
        with pytest.raises(VaultItemInvalidError) as full:
            await create_item(USER, request)

    assert str(full.value) == f"The vault holds at most {VAULT_MAX_ITEMS_PER_USER} items."
    assert session.added == []


async def test_a_name_the_user_already_has_is_refused_by_name() -> None:
    session = _Session(scalars=[0])
    session.commit_error = IntegrityError("insert", {}, Exception("duplicate"))
    request = CreateVaultItemRequest(
        name=" Key ", kind=VaultItemKind.API_KEY, secret=SecretStr("sk")
    )

    with _sealing(), session_in(MODULE, session):
        with pytest.raises(VaultItemInvalidError) as taken:
            await create_item(USER, request)

    assert str(taken.value) == "You already have an item named Key."


async def test_an_update_seals_only_the_values_it_carries_and_keeps_the_rest() -> None:
    item = _item(username="sealed:username:old", totp_seed="sealed:totp_seed:OLD", notes="n")
    session = _Session(objects=[(VaultItem, "item-1", item)], results=[[]])
    request = UpdateVaultItemRequest(name=" Renamed ", secret=SecretStr("new-pw"))

    with _sealing() as sealed, session_in(MODULE, session):
        response = await update_item(USER, "item-1", request)

    assert [(c.item_id, c.field, text) for c, text in sealed] == [
        ("item-1", VaultField.SECRET, "new-pw")
    ]
    assert (item.name, item.secret) == ("Renamed", "sealed:secret:new-pw")
    assert (item.username, item.totp_seed, item.notes) == (
        "sealed:username:old",
        "sealed:totp_seed:OLD",
        "n",
    )
    assert item.secret_updated_at > NOW
    assert item.hosts == ["github.com"]
    assert (session.commits, session.refreshed) == (1, [item])
    assert response.name == "Renamed"


async def test_an_update_that_leaves_the_secret_alone_does_not_move_its_date() -> None:
    item = _item()
    session = _Session(objects=[(VaultItem, "item-1", item)], results=[[]])

    with _sealing() as sealed, session_in(MODULE, session):
        await update_item(USER, "item-1", UpdateVaultItemRequest(name="Renamed"))

    assert sealed == []
    assert (item.secret, item.secret_updated_at) == ("sealed:secret:pw", NOW)


async def test_clearing_a_username_or_notes_removes_them() -> None:
    item = _item(username="sealed", notes="sealed")
    session = _Session(objects=[(VaultItem, "item-1", item)], results=[[]])

    with _sealing(), session_in(MODULE, session):
        await update_item(USER, "item-1", UpdateVaultItemRequest(username="", notes=SecretStr("")))

    assert (item.username, item.notes) == (None, None)


async def test_taking_a_host_off_an_item_takes_its_grant_with_it() -> None:
    item = _item(hosts=["a.com", "b.com"])
    session = _Session(objects=[(VaultItem, "item-1", item)], results=[[], [_grant(1, "a.com")]])

    with _sealing(), session_in(MODULE, session):
        response = await update_item(
            USER, "item-1", UpdateVaultItemRequest(hosts=["a.com", "a.com"])
        )

    assert item.hosts == ["a.com"]
    [removal, reads] = session.executed
    assert isinstance(removal, Delete)
    assert "vault_grants" in sql_text(removal)
    assert "vault_grants.item_id = %(item_id_1)s" in sql_text(removal)
    assert "vault_grants.scope IN" in sql_text(removal)
    assert sql_params(removal)["item_id_1"] == "item-1"
    assert sql_params(removal)["scope_1"] == ["b.com"]
    assert [grant.scope for grant in response.grants] == ["a.com"]
    assert sql_params(reads)["item_id_1"] == ["item-1"]


async def test_an_update_that_keeps_every_host_removes_no_grant() -> None:
    item = _item(hosts=["a.com"])
    session = _Session(objects=[(VaultItem, "item-1", item)], results=[[]])

    with _sealing(), session_in(MODULE, session):
        await update_item(USER, "item-1", UpdateVaultItemRequest(hosts=["a.com"]))

    assert not any(isinstance(statement, Delete) for statement in session.executed)


async def test_an_update_is_checked_against_what_the_item_will_be() -> None:
    login = _item(username="sealed")
    with (
        _sealing(),
        session_in(MODULE, _Session(objects=[(VaultItem, "item-1", login)], results=[[]])),
    ):
        with pytest.raises(VaultItemInvalidError, match="needs the site"):
            await update_item(USER, "item-1", UpdateVaultItemRequest(hosts=[]))

    key = _item(VaultItemKind.API_KEY, [], totp_seed="sealed")
    with (
        _sealing(),
        session_in(MODULE, _Session(objects=[(VaultItem, "item-1", key)], results=[[]])),
    ):
        with pytest.raises(VaultItemInvalidError, match="no username or 2FA"):
            await update_item(USER, "item-1", UpdateVaultItemRequest(name="Key"))

    plain_key = _item(VaultItemKind.API_KEY, [], username="sealed")
    with (
        _sealing(),
        session_in(MODULE, _Session(objects=[(VaultItem, "item-1", plain_key)], results=[[]])),
    ):
        with pytest.raises(VaultItemInvalidError, match="no username or 2FA"):
            await update_item(USER, "item-1", UpdateVaultItemRequest(name="Key"))


async def test_clearing_a_username_lets_an_api_key_pass() -> None:
    item = _item(VaultItemKind.API_KEY, [], username="sealed")
    session = _Session(objects=[(VaultItem, "item-1", item)], results=[[]])

    with _sealing(), session_in(MODULE, session):
        await update_item(USER, "item-1", UpdateVaultItemRequest(username=""))

    assert item.username is None


async def test_an_update_to_a_name_taken_says_so() -> None:
    item = _item()
    session = _Session(objects=[(VaultItem, "item-1", item)], results=[[]])
    session.commit_error = IntegrityError("update", {}, Exception("duplicate"))

    with _sealing(), session_in(MODULE, session):
        with pytest.raises(VaultItemInvalidError) as taken:
            await update_item(USER, "item-1", UpdateVaultItemRequest(name="Other"))

    assert str(taken.value) == "You already have an item named Other."


@pytest.mark.parametrize("owner", ["someone-else", None], ids=["another user's", "missing"])
async def test_an_item_that_is_not_the_users_is_not_found(owner: str | None) -> None:
    objects = [(VaultItem, "item-1", _item(user_id=owner))] if owner else []
    session = _Session(objects=objects)

    with _sealing(), session_in(MODULE, session):
        with pytest.raises(VaultItemNotFoundError, match="^item-1$"):
            await update_item(USER, "item-1", UpdateVaultItemRequest(name="Renamed"))
        with pytest.raises(VaultItemNotFoundError, match="^item-1$"):
            await delete_item(USER, "item-1")

    assert (session.commits, session.deleted) == (0, [])


async def test_deleting_an_item_removes_it_and_returns_its_kind() -> None:
    item = _item(VaultItemKind.NOTE, [])
    session = _Session(objects=[(VaultItem, "item-1", item)])

    with session_in(MODULE, session):
        kind = await delete_item(USER, "item-1")

    assert kind is VaultItemKind.NOTE
    assert (session.deleted, session.commits) == ([item], 1)


async def test_the_list_is_the_users_items_by_name_each_with_its_own_grants() -> None:
    first = _item()
    second = _item(id="item-2", name="OpenAI")
    own = _grant(1, "github.com")
    other = VaultGrant(id=2, user_id=USER, item_id="item-2", scope=SANDBOX_SCOPE, granted_at=NOW)
    session = _Session(results=[[first, second], [own, other]])

    with session_in(MODULE, session):
        listed = await list_items(USER)

    assert [(i.id, [g.scope for g in i.grants]) for i in listed] == [
        ("item-1", ["github.com"]),
        ("item-2", [SANDBOX_SCOPE]),
    ]
    items_query, grants_query = session.executed
    assert sql_params(items_query) == {"user_id_1": USER}
    assert "ORDER BY vault_items.name" in sql_text(items_query)
    assert sql_params(grants_query)["item_id_1"] == ["item-1", "item-2"]
    assert sql_text(grants_query).startswith("SELECT vault_grants.id")
    assert sql_text(items_query).startswith("SELECT vault_items.id")
    assert "vault_items.user_id = %(user_id_1)s" in sql_text(items_query)


async def test_an_empty_vault_lists_nothing() -> None:
    with session_in(MODULE, _Session(results=[[], []])):
        assert await list_items(USER) == []


async def test_an_item_is_found_by_its_id_when_it_is_the_users() -> None:
    item = _item()
    session = _Session(objects=[(VaultItem, "item-1", item)])

    with session_in(MODULE, session):
        assert await find_item(USER, "item-1") is item

    assert session.executed == []


async def test_another_users_id_falls_through_to_the_users_own_item_by_name() -> None:
    theirs = _item(user_id="someone-else")
    mine = _item(id="item-9")
    session = _Session(objects=[(VaultItem, "item-1", theirs)], results=[[mine]])

    with session_in(MODULE, session):
        found = await find_item(USER, "  GITHUB ")

    assert found is mine
    [query] = session.executed
    assert sql_params(query) == {"user_id_1": USER, "lower_1": "github"}
    assert "vault_items.user_id = %(user_id_1)s" in sql_text(query)
    assert "lower(vault_items.name) = %(lower_1)s" in sql_text(query)
    assert sql_text(query).startswith("SELECT vault_items.id")


async def test_an_unknown_reference_finds_nothing() -> None:
    with session_in(MODULE, _Session(results=[[]])):
        assert await find_item(USER, "nope") is None


async def test_using_an_item_stamps_when_it_was_last_used() -> None:
    item = _item()
    session = _Session(objects=[(VaultItem, "item-1", item)])

    with session_in(MODULE, session):
        await touch_used("item-1")

    assert item.last_used_at is not None
    assert datetime.now(UTC) - item.last_used_at < timedelta(minutes=1)
    assert session.commits == 1


async def test_using_an_item_that_is_gone_changes_nothing() -> None:
    session = _Session()

    with session_in(MODULE, session):
        await touch_used("item-1")

    assert session.commits == 0


async def test_a_username_cannot_be_added_to_or_saved_with_an_api_key() -> None:
    created = CreateVaultItemRequest(
        name="Key", kind=VaultItemKind.API_KEY, secret=SecretStr("sk"), username="me"
    )
    with _sealing(), session_in(MODULE, _Session(scalars=[0])):
        with pytest.raises(VaultItemInvalidError, match="no username or 2FA"):
            await create_item(USER, created)

    key = _item(VaultItemKind.API_KEY, [])
    with _sealing(), session_in(MODULE, _Session(objects=[(VaultItem, "item-1", key)])):
        with pytest.raises(VaultItemInvalidError, match="no username or 2FA"):
            await update_item(USER, "item-1", UpdateVaultItemRequest(username="me"))
