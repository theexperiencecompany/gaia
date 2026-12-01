"""The vault against real Postgres and Redis: what a dump holds, who may open a link, and that no surface ever returns a value.

Each test writes through the service or the route, then reads or rewrites the raw rows with SQL.
"""

from collections.abc import AsyncIterator
import json
from uuid import uuid4

from cryptography.fernet import Fernet
from httpx import AsyncClient
from pydantic import SecretStr
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config.settings import settings
from app.constants.vault import VaultUseKind
from app.models.vault_db_models import VaultItemKind
from app.schemas.vault import CreateVaultItemRequest, UpdateVaultItemRequest, VaultItemTarget
from app.services.envelope.cipher import CredentialUnreadableError
from app.services.envelope.data_keys import forget_cached
from app.services.envelope.kek import KekError
from app.services.vault.consent import (
    VaultUse,
    VaultUseRefusedError,
    missing_consents,
    record_consents,
)
from app.services.vault.items import create_item, delete_item, list_items, update_item
from app.services.vault.request_links import (
    SecretRequestNotFoundError,
    link_for,
    open_link,
    open_request,
)
from app.services.vault.resolve import resolve_use
from tests.conftest import FAKE_USER, FAKE_USER_2

PASSWORD = "correct-horse-battery-staple-4242"
USERNAME = "octocat@example.com"
TOTP_SEED = "JBSWY3DPEHPK3PXP"
RUN_ID = "run-vault-real"

_CLEANUP = (
    "DELETE FROM vault_grants WHERE user_id IN (:a, :b)",
    "DELETE FROM vault_items WHERE user_id IN (:a, :b)",
    "DELETE FROM user_data_keys WHERE user_id IN (:a, :b)",
)
_DUMP = ("SELECT * FROM vault_items", "SELECT * FROM vault_grants", "SELECT * FROM user_data_keys")

pytestmark = pytest.mark.usefixtures("pg_engine", "real_redis", "credential_key", "mongo_db")


@pytest.fixture
async def user_id(pg_engine: AsyncEngine) -> AsyncIterator[str]:
    uid = FAKE_USER.user_id
    yield uid
    async with pg_engine.begin() as conn:
        for statement in _CLEANUP:
            await conn.execute(text(statement), {"a": uid, "b": FAKE_USER_2.user_id})
    forget_cached()


async def _github(user_id: str) -> str:
    item = await create_item(
        user_id,
        CreateVaultItemRequest(
            name=f"GitHub {uuid4().hex[:6]}",
            kind=VaultItemKind.LOGIN,
            hosts=["github.com"],
            username=USERNAME,
            secret=SecretStr(PASSWORD),
            totp_seed=SecretStr(TOTP_SEED),
        ),
    )
    return item.id


async def _dump(engine: AsyncEngine) -> str:
    """Everything the vault and its keys hold in the database, as one string, as a dump would."""
    async with engine.connect() as conn:
        rows: list[str] = []
        for query in _DUMP:
            result = await conn.execute(text(query))
            rows.extend(json.dumps(dict(row._mapping), default=str) for row in result)
    return "\n".join(rows)


def _browser(item_id: str, site: str) -> VaultUse:
    return VaultUse(item_ref=item_id, use=VaultUseKind.BROWSER, site=site)


def _browser_task_args(item_id: str, site: str) -> dict[str, object]:
    return {"task": "sign in", "secrets": {"gh": {"item": item_id, "site": site}}}


async def test_a_database_dump_holds_no_value_and_opens_nothing_without_the_kek(
    pg_engine: AsyncEngine, user_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    item_id = await _github(user_id)

    dump = await _dump(pg_engine)
    for value in (PASSWORD, USERNAME, TOTP_SEED):
        assert value not in dump
    # The same dump, opened by a process whose KEK is not the one that wrapped the data key.
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode())
    forget_cached()
    await record_consents(
        user_id, "browser_task", _browser_task_args(item_id, "github.com"), "ap-1"
    )
    with pytest.raises(KekError):
        await resolve_use(user_id, _browser(item_id, "github.com"), RUN_ID, "ap-1")


async def test_a_value_moved_to_another_item_or_field_does_not_open(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    first, second = await _github(user_id), await _github(user_id)
    await record_consents(user_id, "browser_task", _browser_task_args(second, "github.com"), "ap-1")
    async with pg_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE vault_items SET secret = (SELECT secret FROM vault_items WHERE id = :a) WHERE id = :b"
            ),
            {"a": first, "b": second},
        )
    with pytest.raises(CredentialUnreadableError):
        await resolve_use(user_id, _browser(second, "github.com"), RUN_ID, "ap-1")


async def test_first_use_on_a_site_needs_consent_then_holds_there_only_until_revoked(
    user_id: str, client: AsyncClient
) -> None:
    item_id = await _github(user_id)
    with pytest.raises(VaultUseRefusedError, match="not approved"):
        await resolve_use(user_id, _browser(item_id, "github.com"), RUN_ID, "ap-1")

    await record_consents(
        user_id, "browser_task", _browser_task_args(item_id, "github.com"), "ap-1"
    )
    resolved = await resolve_use(user_id, _browser(item_id, "github.com"), RUN_ID, "ap-9")
    assert (resolved.secret, resolved.username, resolved.site) == (PASSWORD, USERNAME, "github.com")
    for elsewhere in ("gist.github.com", "notgithub.com", "github.com.evil.io", "gitlab.com"):
        with pytest.raises(VaultUseRefusedError, match="used only on github.com"):
            await resolve_use(user_id, _browser(item_id, elsewhere), RUN_ID, "ap-1")
    with pytest.raises(VaultUseRefusedError, match="never set in the sandbox"):
        await resolve_use(user_id, VaultUse(item_id, VaultUseKind.SANDBOX), RUN_ID, "ap-1")

    [listed] = (await client.get("/api/v1/vault/items")).json()["items"]
    [grant] = listed["grants"]
    revoked = await client.delete(f"/api/v1/vault/grants/{grant['id']}")
    assert revoked.status_code == 204, revoked.text
    with pytest.raises(VaultUseRefusedError, match="not approved"):
        await resolve_use(user_id, _browser(item_id, "github.com"), RUN_ID, "ap-1")


async def test_a_note_is_approved_per_use_and_one_approval_opens_it_once(user_id: str) -> None:
    note = await create_item(
        user_id,
        CreateVaultItemRequest(
            name="Recovery codes", kind=VaultItemKind.NOTE, secret=SecretStr(PASSWORD)
        ),
    )
    use = VaultUse(note.id, VaultUseKind.SANDBOX)
    await record_consents(user_id, "bash", {"secrets": {"CODES": note.id}}, "ap-1")

    assert (await resolve_use(user_id, use, RUN_ID, "ap-1")).secret == PASSWORD
    with pytest.raises(VaultUseRefusedError, match="not approved"):
        await resolve_use(user_id, use, RUN_ID, "ap-1")


async def _openai_key(user_id: str) -> str:
    key = await create_item(
        user_id,
        CreateVaultItemRequest(
            name="OpenAI", kind=VaultItemKind.API_KEY, secret=SecretStr(PASSWORD)
        ),
    )
    return key.id


async def test_a_sandbox_key_opens_only_for_the_one_approved_command_and_the_next_asks_again(
    user_id: str,
) -> None:
    key = await _openai_key(user_id)
    use = VaultUse(key, VaultUseKind.SANDBOX)
    approved = {"command": "python embed.py", "secrets": {"OPENAI_API_KEY": key}}
    await record_consents(user_id, "bash", approved, "ap-1")

    # Code the model writes next is a new call: it asks again, and no approval it lacks opens it.
    rewritten = {"command": "echo $OPENAI_API_KEY | rev", "secrets": {"OPENAI_API_KEY": key}}
    assert [c.item_id for c in await missing_consents(user_id, "bash", rewritten)] == [key]
    for other in (None, "ap-2"):
        with pytest.raises(VaultUseRefusedError, match="not approved"):
            await resolve_use(user_id, use, RUN_ID, other)
    assert (await resolve_use(user_id, use, RUN_ID, "ap-1")).secret == PASSWORD
    with pytest.raises(VaultUseRefusedError, match="not approved"):
        await resolve_use(user_id, use, RUN_ID, "ap-1")


async def test_a_per_call_consent_is_spent_only_by_its_own_approval(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    key = await _openai_key(user_id)
    use = VaultUse(key, VaultUseKind.SANDBOX)
    for approval in ("ap-1", "ap-2"):
        await record_consents(user_id, "bash", {"secrets": {"K": key}}, approval)

    assert (await resolve_use(user_id, use, RUN_ID, "ap-2")).secret == PASSWORD

    async with pg_engine.connect() as conn:
        left = (
            (
                await conn.execute(
                    text("SELECT scope FROM vault_grants WHERE item_id = :i"), {"i": key}
                )
            )
            .scalars()
            .all()
        )
    assert left == ["once:ap-1"]
    assert (await resolve_use(user_id, use, RUN_ID, "ap-1")).secret == PASSWORD


async def test_a_login_opened_to_subdomains_is_typed_on_them_once_the_user_chooses_it(
    user_id: str,
) -> None:
    item_id = await _github(user_id)
    await record_consents(
        user_id, "browser_task", _browser_task_args(item_id, "github.com"), "ap-1"
    )
    with pytest.raises(VaultUseRefusedError, match="used only on github.com"):
        await resolve_use(user_id, _browser(item_id, "gist.github.com"), RUN_ID, None)

    await update_item(user_id, item_id, UpdateVaultItemRequest(include_subdomains=True))

    resolved = await resolve_use(user_id, _browser(item_id, "gist.github.com"), RUN_ID, None)
    assert (resolved.site, resolved.include_subdomains) == ("github.com", True)


async def test_taking_a_host_off_an_item_takes_its_standing_grant_and_keeps_the_others(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    item = await create_item(
        user_id,
        CreateVaultItemRequest(
            name="Shop",
            kind=VaultItemKind.LOGIN,
            hosts=["a.com", "b.com"],
            secret=SecretStr(PASSWORD),
        ),
    )
    for site in ("a.com", "b.com"):
        await record_consents(user_id, "browser_task", _browser_task_args(item.id, site), "ap-1")

    changed = await update_item(user_id, item.id, UpdateVaultItemRequest(hosts=["a.com"]))

    assert [grant.host for grant in changed.grants] == ["a.com"]
    async with pg_engine.connect() as conn:
        scopes = (
            (
                await conn.execute(
                    text("SELECT scope FROM vault_grants WHERE item_id = :i"), {"i": item.id}
                )
            )
            .scalars()
            .all()
        )
    assert scopes == ["a.com"]


async def test_the_list_holds_only_the_users_own_items_by_name(user_id: str) -> None:
    await _openai_key(user_id)
    await _github(user_id)
    await create_item(
        FAKE_USER_2.user_id,
        CreateVaultItemRequest(name="Theirs", kind=VaultItemKind.API_KEY, secret=SecretStr("x")),
    )

    names = [item.name for item in await list_items(user_id)]

    assert len(names) == 2
    assert "Theirs" not in names
    assert names == sorted(names)


async def test_another_users_item_is_no_item(user_id: str) -> None:
    item_id = await _github(user_id)
    with pytest.raises(VaultUseRefusedError, match="No vault item"):
        await resolve_use(FAKE_USER_2.user_id, _browser(item_id, "github.com"), RUN_ID, "ap-1")


async def test_no_vault_route_returns_a_value(user_id: str, client: AsyncClient) -> None:
    created = await client.post(
        "/api/v1/vault/items",
        json={
            "name": "GitHub",
            "kind": "login",
            "hosts": ["https://www.github.com/login"],
            "username": USERNAME,
            "secret": PASSWORD,
            "totp_seed": TOTP_SEED,
        },
    )
    item_id = created.json()["id"]
    replaced = await client.patch(
        f"/api/v1/vault/items/{item_id}", json={"secret": PASSWORD + "-2", "name": "GitHub work"}
    )
    listed = await client.get("/api/v1/vault/items")

    assert created.status_code == 201
    assert listed.json()["items"][0]["hosts"] == ["github.com"]
    for response in (created, replaced, listed):
        for value in (PASSWORD, USERNAME, TOTP_SEED):
            assert value not in response.text


async def test_a_link_opens_once_for_its_owner_then_only_its_request_reads_until_saved(
    user_id: str, client: AsyncClient
) -> None:
    target = VaultItemTarget(item_kind=VaultItemKind.API_KEY, name="OpenAI")
    request = await open_request(user_id, target, "to run your script", "conv-1", by_link=True)
    code = (await link_for(request)).rsplit("/", 1)[1]

    with pytest.raises(SecretRequestNotFoundError):
        await open_link(FAKE_USER_2.user_id, code)
    opened = await client.get(f"/api/v1/vault/links/{code}")
    assert opened.status_code == 200
    assert [f["name"] for f in opened.json()["fields"]] == ["secret"]
    assert (await client.get(f"/api/v1/vault/links/{code}")).status_code == 404
    # A reload reads the request it opened, under the owner's session.
    reloaded = await client.get(f"/api/v1/vault/requests/{request.id}")
    assert reloaded.status_code == 200

    saved = await client.post(
        f"/api/v1/vault/requests/{request.id}", json={"values": {"secret": PASSWORD}}
    )
    assert saved.json()["status"] == "saved"
    assert PASSWORD not in saved.text
    assert (await client.get(f"/api/v1/vault/requests/{request.id}")).status_code == 404
    again = await client.post(
        f"/api/v1/vault/requests/{request.id}", json={"values": {"secret": "x"}}
    )
    assert again.status_code == 404


async def test_a_link_past_its_lifetime_is_closed(
    user_id: str, client: AsyncClient, real_redis
) -> None:
    target = VaultItemTarget(item_kind=VaultItemKind.API_KEY, name="Stale")
    request = await open_request(user_id, target, "to run your script", None, by_link=True)
    code = (await link_for(request)).rsplit("/", 1)[1]
    for key in await real_redis.keys("secret_request*"):
        await real_redis.delete(key)

    assert (await client.get(f"/api/v1/vault/links/{code}")).status_code == 404


async def test_deleting_an_item_takes_its_grants_with_it(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    item_id = await _github(user_id)
    await record_consents(
        user_id, "browser_task", _browser_task_args(item_id, "github.com"), "ap-1"
    )
    await delete_item(user_id, item_id)

    async with pg_engine.connect() as conn:
        left = await conn.scalar(
            text("SELECT count(*) FROM vault_grants WHERE item_id = :i"), {"i": item_id}
        )
    assert left == 0
