"""Stored credentials against real Postgres: sealed to their cell, audited on every open, rotated by key id.

Only a real row proves what a database dump or a hand-edited row holds: each test writes
through the store, reads or rewrites the raw column with SQL, and reads back through the store.
"""

from collections.abc import AsyncIterator
import json
from typing import Any
from uuid import uuid4

from cryptography.fernet import Fernet
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config.settings import settings
from app.db.postgresql import bootstrap_schema
from app.models.connector_credentials import (
    CliLoginCredential,
    KeyCredential,
)
from app.models.db_oauth import MCPAuthType, MCPCredential, MCPCredentialStatus
from app.services.envelope.cipher import (
    INSTANCE_OWNER,
    CredentialColumn,
    CredentialPurpose,
    CredentialUnreadableError,
    ProviderCredentialCell,
    UnreadableReason,
)
from app.services.envelope.data_keys import (
    RewrapReport,
    delete_data_key,
    forget_cached,
    rewrap_all,
)
from app.services.envelope.kek import KekError, current_kek
from app.services.envelope.sealing import CREDENTIAL_OPENED_AUDIT, audited_open, seal
from app.services.mcp.connector_credential_store import ConnectorCredentialStore
from app.services.mcp.credential_vault import UNREADABLE_CREDENTIAL_MESSAGE
from app.services.mcp.dcr_registration import DCRRegistrationStore
from app.services.mcp.mcp_token_store import MCPTokenStore
from tests.helpers import TEST_CREDENTIAL_KEY, captured_wide_event, emitted_log_records

KEY_2 = Fernet.generate_key().decode()
TOKEN = "ghp_real-postgres-token-0123456789"
REFRESH = "rt_real-postgres-refresh-9876543210"
RUN = CredentialPurpose.RUN
AUTHORIZE = CredentialPurpose.AUTHORIZE
CLIENT_SECRET = "dcr-real-postgres-client-secret-4242"

pytestmark = pytest.mark.usefixtures("pg_engine", "credential_key")


@pytest.fixture
async def user_id(pg_engine: AsyncEngine) -> AsyncIterator[str]:
    uid = f"cred-{uuid4()}"
    yield uid
    async with pg_engine.begin() as conn:
        await conn.execute(text("DELETE FROM mcp_credentials WHERE user_id = :u"), {"u": uid})


async def _raw(engine: AsyncEngine, user_id: str, integration_id: str) -> dict[str, Any]:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT auth_type, status, access_token, refresh_token, credential, "
                    "client_registration, error_message FROM mcp_credentials "
                    "WHERE user_id = :u AND integration_id = :i"
                ),
                {"u": user_id, "i": integration_id},
            )
        ).one()
    return dict(row._mapping)


async def _set(
    engine: AsyncEngine, user_id: str, integration_id: str, column: CredentialColumn, value: str
) -> None:
    table = MCPCredential.__table__
    async with engine.begin() as conn:
        await conn.execute(
            table.update()
            .where(table.c.user_id == user_id, table.c.integration_id == integration_id)
            .values({column.value: value})
        )


def _audits(event: dict[str, Any]) -> list[dict[str, Any]]:
    return [a for a in event.get("audit", []) if a["msg"] == CREDENTIAL_OPENED_AUDIT]


async def test_a_bearer_token_is_sealed_at_rest_and_each_open_is_audited(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    store = MCPTokenStore(user_id)
    with emitted_log_records() as records:
        await store.store_bearer_token("github", TOKEN)
        async with captured_wide_event() as event:
            assert await store.get_bearer_token("github", RUN) == TOKEN

    stored = (await _raw(pg_engine, user_id, "github"))["access_token"]
    assert stored.startswith("v3.1.")
    assert TOKEN not in stored
    [audit] = _audits(event)
    assert audit == {
        "msg": CREDENTIAL_OPENED_AUDIT,
        "actor": user_id,
        "integration_id": "github",
        "column": CredentialColumn.ACCESS_TOKEN,
        "purpose": RUN,
        "outcome": "ok",
        "format": "v3",
        "key_id": 1,
    }
    assert all(TOKEN not in str(record) for record in records)


async def test_a_tampered_value_raises_is_audited_and_leaves_the_row_in_use(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    store = MCPTokenStore(user_id)
    await store.store_bearer_token("github", TOKEN)
    stored = (await _raw(pg_engine, user_id, "github"))["access_token"]
    await _set(
        pg_engine, user_id, "github", CredentialColumn.ACCESS_TOKEN, stored[:-8] + "AAAAAAA="
    )

    async with captured_wide_event() as event:
        with pytest.raises(CredentialUnreadableError) as caught:
            await store.get_bearer_token("github", RUN)

    assert caught.value.reason is UnreadableReason.REJECTED
    assert [a["outcome"] for a in _audits(event)] == [UnreadableReason.REJECTED]
    assert event["errors"][0]["reason"] == UnreadableReason.REJECTED
    row = await _raw(pg_engine, user_id, "github")
    assert (row["status"], row["error_message"]) == ("connected", None)
    assert await store.is_connected("github")


async def test_a_malformed_value_raises_and_takes_the_row_out_of_use(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    store = MCPTokenStore(user_id)
    await store.store_bearer_token("github", TOKEN)
    await _set(pg_engine, user_id, "github", CredentialColumn.ACCESS_TOKEN, "v3.1.c2hvcnQ=")

    with pytest.raises(CredentialUnreadableError) as caught:
        await store.get_bearer_token("github", RUN)

    assert caught.value.reason is UnreadableReason.MALFORMED
    row = await _raw(pg_engine, user_id, "github")
    assert (row["status"], row["error_message"]) == ("error", UNREADABLE_CREDENTIAL_MESSAGE)
    assert await store.get_bearer_token("github", RUN) is None
    assert not await store.is_connected("github")


async def test_a_value_copied_into_another_users_row_does_not_open(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    other = f"{user_id}-other"
    await MCPTokenStore(user_id).store_bearer_token("github", TOKEN)
    await MCPTokenStore(other).store_bearer_token("github", "ghp_the-other-users-own-token")
    victim = (await _raw(pg_engine, user_id, "github"))["access_token"]
    try:
        await _set(pg_engine, other, "github", CredentialColumn.ACCESS_TOKEN, victim)

        with pytest.raises(CredentialUnreadableError):
            await MCPTokenStore(other).get_bearer_token("github", RUN)
        assert await MCPTokenStore(user_id).get_bearer_token("github", RUN) == TOKEN
    finally:
        async with pg_engine.begin() as conn:
            await conn.execute(text("DELETE FROM mcp_credentials WHERE user_id = :u"), {"u": other})


async def test_an_access_token_copied_into_the_refresh_column_does_not_open(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    store = MCPTokenStore(user_id)
    await MCPTokenStore(user_id).store_oauth_tokens("notion", TOKEN, REFRESH)
    access = (await _raw(pg_engine, user_id, "notion"))["access_token"]
    await _set(pg_engine, user_id, "notion", CredentialColumn.REFRESH_TOKEN, access)

    with pytest.raises(CredentialUnreadableError):
        await store.get_refresh_token("notion", CredentialPurpose.REFRESH)


async def test_after_a_kek_rotation_a_rewrap_keeps_every_sealed_value_readable(
    isolated_pg_engine: AsyncEngine, user_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = MCPTokenStore(user_id)
    await store.store_bearer_token("github", TOKEN)
    sealed = (await _raw(isolated_pg_engine, user_id, "github"))["access_token"]
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEYS", {2: KEY_2})
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY_ID", 2)
    forget_cached()

    async with captured_wide_event() as event:
        assert await store.get_bearer_token("github", RUN) == TOKEN
    assert await rewrap_all(current_kek(), apply=True) == RewrapReport(moved=1, unreadable=())
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", None)
    forget_cached()

    assert [a["key_id"] for a in _audits(event)] == [1]
    assert await store.get_bearer_token("github", RUN) == TOKEN
    assert (await _raw(isolated_pg_engine, user_id, "github"))["access_token"] == sealed


async def test_a_rewrap_moves_every_readable_key_and_names_the_one_it_cannot_open(
    isolated_pg_engine: AsyncEngine, user_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    await MCPTokenStore(user_id).store_bearer_token("github", TOKEN)
    async with isolated_pg_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO user_data_keys (user_id, version, wrapped, kek, created_at, wrapped_at) "
                "VALUES ('corrupt-user', 1, 'env.1.bm90LWEtd3JhcA', 'env', now(), now())"
            )
        )
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEYS", {2: KEY_2})
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY_ID", 2)
    forget_cached()

    report = await rewrap_all(current_kek(), apply=True)

    assert report == RewrapReport(moved=1, unreadable=("corrupt-user",))
    async with isolated_pg_engine.connect() as conn:
        rows = (await conn.execute(text("SELECT user_id, wrapped FROM user_data_keys"))).all()
    wraps = {row.user_id: row.wrapped for row in rows}
    assert wraps[user_id].startswith("env.2.")
    assert wraps["corrupt-user"] == "env.1.bm90LWEtd3JhcA"


async def test_a_dropped_kek_key_before_a_rewrap_leaves_the_data_key_unopenable(
    user_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = MCPTokenStore(user_id)
    await store.store_bearer_token("github", TOKEN)
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", None)
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEYS", {2: KEY_2})
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY_ID", 2)
    forget_cached()

    with pytest.raises(KekError, match="no longer has"):
        await store.get_bearer_token("github", RUN)


async def test_a_legacy_fernet_row_reads_and_its_next_save_upgrades_it(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    fernet = Fernet(TEST_CREDENTIAL_KEY.encode())
    async with pg_engine.begin() as conn:
        await conn.execute(
            MCPCredential.__table__.insert().values(
                user_id=user_id,
                integration_id="notion",
                auth_type=MCPAuthType.OAUTH,
                status=MCPCredentialStatus.CONNECTED,
                access_token=fernet.encrypt(TOKEN.encode()).decode(),
                refresh_token=fernet.encrypt(REFRESH.encode()).decode(),
            )
        )
    store = MCPTokenStore(user_id)

    async with captured_wide_event() as event:
        assert await store.get_oauth_token("notion", RUN) == TOKEN
        assert await store.get_refresh_token("notion", CredentialPurpose.REFRESH) == REFRESH
    await store.store_oauth_tokens("notion", "fresh-access", REFRESH)

    assert [a["format"] for a in _audits(event)] == ["fernet", "fernet"]
    row = await _raw(pg_engine, user_id, "notion")
    assert row["access_token"].startswith("v3.1.")
    assert row["refresh_token"].startswith("v3.1.")
    assert await store.get_refresh_token("notion", CredentialPurpose.REFRESH) == REFRESH


async def test_a_connector_login_is_sealed_in_its_own_column_and_reads_back_whole(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    store = MCPTokenStore(user_id)
    credentials = ConnectorCredentialStore(user_id)
    login = CliLoginCredential(
        files={"~/.config/gh/hosts.yml": b"oauth_token: gho_abc", "~/.db": b"SQLite\x00\xff"}
    )
    await store.store_bearer_token("gh-cli", "a draft-era bundle in the bearer column")

    await credentials.store("gh-cli", login)

    row = await _raw(pg_engine, user_id, "gh-cli")
    assert (row["auth_type"], row["access_token"]) == ("connector", None)
    assert row["credential"].startswith("v3.1.")
    assert "gho_abc" not in row["credential"]
    assert await credentials.get("gh-cli", RUN) == login
    assert await store.is_connected("gh-cli")


async def test_a_connector_key_copied_to_another_connector_does_not_open_and_leaves_its_row(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    store = ConnectorCredentialStore(user_id)
    await store.store("fly", KeyCredential(values={"token": "fo1_fly"}))
    await store.store("vercel", KeyCredential(values={"token": "vc_own"}))
    fly = (await _raw(pg_engine, user_id, "fly"))["credential"]
    await _set(pg_engine, user_id, "vercel", CredentialColumn.CREDENTIAL, fly)

    with pytest.raises(CredentialUnreadableError):
        await store.get("vercel", RUN)
    assert (await _raw(pg_engine, user_id, "vercel"))["status"] == "connected"
    assert await store.get("fly", RUN) == KeyCredential(values={"token": "fo1_fly"})


async def test_a_dcr_client_secret_is_sealed_at_rest_and_opens_only_in_its_own_row(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    store = DCRRegistrationStore(user_id)
    await store.store("notion", {"client_id": "cid", "client_secret": CLIENT_SECRET})
    await store.store("linear", {"client_id": "linear-own"})

    notion = (await _raw(pg_engine, user_id, "notion"))["client_registration"]
    assert notion.startswith("v3.1.")
    assert CLIENT_SECRET not in notion
    registration = await store.get("notion", AUTHORIZE)
    assert registration is not None
    assert (registration.client_id, registration.client_secret) == ("cid", CLIENT_SECRET)

    await _set(pg_engine, user_id, "linear", CredentialColumn.CLIENT_REGISTRATION, notion)
    async with captured_wide_event() as event:
        with pytest.raises(CredentialUnreadableError):
            await store.get("linear", AUTHORIZE)
    assert [a["outcome"] for a in _audits(event)] == [UnreadableReason.REJECTED]
    linear = await _raw(pg_engine, user_id, "linear")
    assert (linear["status"], linear["client_registration"]) == ("pending", notion)


async def test_a_plaintext_registration_from_before_reads_and_the_next_token_save_seals_it(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    store = DCRRegistrationStore(user_id)
    await store.store("notion", {"client_id": "placeholder"})
    plaintext = json.dumps({"client_id": "cid", "client_secret": CLIENT_SECRET})
    await _set(pg_engine, user_id, "notion", CredentialColumn.CLIENT_REGISTRATION, plaintext)

    legacy = await store.get("notion", AUTHORIZE)
    assert legacy is not None
    assert legacy.client_secret == CLIENT_SECRET
    await MCPTokenStore(user_id).store_oauth_tokens("notion", TOKEN, REFRESH)

    sealed = (await _raw(pg_engine, user_id, "notion"))["client_registration"]
    assert sealed.startswith("v3.1.")
    assert CLIENT_SECRET not in sealed
    assert await store.get("notion", AUTHORIZE) == legacy


async def test_the_schema_bootstrap_adds_the_credential_column_and_auth_type_idempotently(
    pg_engine: AsyncEngine,
) -> None:
    async with pg_engine.begin() as conn:
        await bootstrap_schema(conn)
    async with pg_engine.connect() as conn:
        column = (
            await conn.execute(
                text(
                    "SELECT data_type FROM information_schema.columns "
                    "WHERE table_name = 'mcp_credentials' AND column_name = 'credential'"
                )
            )
        ).scalar_one()
        labels = (
            await conn.execute(text("SELECT unnest(enum_range(NULL::mcpauthtype))::text"))
        ).scalars()

        assert column == "text"
        assert "connector" in set(labels)


@pytest.fixture
async def instance_key_row(pg_engine: AsyncEngine) -> AsyncIterator[None]:
    yield
    async with pg_engine.begin() as conn:
        await conn.execute(
            text("DELETE FROM user_data_keys WHERE user_id = :u"), {"u": INSTANCE_OWNER}
        )


@pytest.mark.usefixtures("instance_key_row")
async def test_the_instance_data_key_is_its_own_row_and_outlives_an_account_deletion(
    pg_engine: AsyncEngine,
) -> None:
    cell = ProviderCredentialCell("openai")
    sealed = await seal(cell, '{"api_key": "sk-instance"}')

    with pytest.raises(ValueError, match="instance data key"):
        await delete_data_key(INSTANCE_OWNER)
    forget_cached()

    async with pg_engine.connect() as conn:
        rows = (
            await conn.execute(
                text("SELECT count(*) FROM user_data_keys WHERE user_id = :u"),
                {"u": INSTANCE_OWNER},
            )
        ).scalar_one()
    assert rows == 1
    async with captured_wide_event() as event:
        assert await audited_open(cell, sealed, RUN) == '{"api_key": "sk-instance"}'
    assert [a["actor"] for a in _audits(event)] == ["instance"]
