"""Stored credentials against real Postgres: sealed to their cell, audited on every open, rotated by key id.

Only a real row proves what a database dump or a hand-edited row holds: each test writes
through the store, reads or rewrites the raw column with SQL, and reads back through the store.
"""

from collections.abc import Awaitable, Callable
import json
from typing import Any

from cryptography.fernet import Fernet
import pytest
from sqlalchemy import insert, text, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config.settings import settings
from app.db.repositories.mcp_credentials import UNREADABLE_CREDENTIAL_MESSAGE
from app.db.tables.oauth import MCPCredential
from app.models.connector_credentials import (
    CliLoginCredential,
    KeyCredential,
)
from app.models.oauth_models import MCPAuthType, MCPCredentialStatus
from app.services.mcp import credential_cipher
from app.services.mcp.connector_credential_store import ConnectorCredentialStore
from app.services.mcp.credential_cipher import (
    CredentialColumn,
    CredentialPurpose,
    CredentialUnreadableError,
    UnreadableReason,
)
from app.services.mcp.credential_vault import (
    CREDENTIAL_OPENED_AUDIT,
)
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


@pytest.fixture(autouse=True)
def every_column_sealed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Write what the next release writes; tests/unit/services/mcp prove the one-release format before it."""
    monkeypatch.setattr(credential_cipher, "READ_BY_PREVIOUS_RELEASE", frozenset())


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
    async with engine.begin() as conn:
        await conn.execute(
            update(MCPCredential)
            .where(MCPCredential.user_id == user_id, MCPCredential.integration_id == integration_id)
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
    assert stored.startswith("v2.1.")
    assert TOKEN not in stored
    [audit] = _audits(event)
    assert audit == {
        "msg": CREDENTIAL_OPENED_AUDIT,
        "actor": user_id,
        "integration_id": "github",
        "column": CredentialColumn.ACCESS_TOKEN,
        "purpose": RUN,
        "outcome": "ok",
        "format": "v2",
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
    await _set(pg_engine, user_id, "github", CredentialColumn.ACCESS_TOKEN, "v2.1.c2hvcnQ=")

    with pytest.raises(CredentialUnreadableError) as caught:
        await store.get_bearer_token("github", RUN)

    assert caught.value.reason is UnreadableReason.MALFORMED
    row = await _raw(pg_engine, user_id, "github")
    assert (row["status"], row["error_message"]) == ("error", UNREADABLE_CREDENTIAL_MESSAGE)
    assert await store.get_bearer_token("github", RUN) is None
    assert not await store.is_connected("github")


async def test_a_value_copied_into_another_users_row_does_not_open(
    pg_engine: AsyncEngine, user_id: str, make_user: Callable[[], Awaitable[str]]
) -> None:
    other = await make_user()
    await MCPTokenStore(user_id).store_bearer_token("github", TOKEN)
    await MCPTokenStore(other).store_bearer_token("github", "ghp_the-other-users-own-token")
    victim = (await _raw(pg_engine, user_id, "github"))["access_token"]
    await _set(pg_engine, other, "github", CredentialColumn.ACCESS_TOKEN, victim)

    with pytest.raises(CredentialUnreadableError):
        await MCPTokenStore(other).get_bearer_token("github", RUN)
    assert await MCPTokenStore(user_id).get_bearer_token("github", RUN) == TOKEN


async def test_an_access_token_copied_into_the_refresh_column_does_not_open(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    store = MCPTokenStore(user_id)
    await MCPTokenStore(user_id).store_oauth_tokens("notion", TOKEN, REFRESH)
    access = (await _raw(pg_engine, user_id, "notion"))["access_token"]
    await _set(pg_engine, user_id, "notion", CredentialColumn.REFRESH_TOKEN, access)

    with pytest.raises(CredentialUnreadableError):
        await store.get_refresh_token("notion", CredentialPurpose.REFRESH)


async def test_after_rotation_old_rows_read_and_their_next_save_seals_under_the_new_key(
    pg_engine: AsyncEngine, user_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = MCPTokenStore(user_id)
    await store.store_bearer_token("github", TOKEN)
    monkeypatch.setattr(settings, "MCP_ENCRYPTION_KEYS", {2: KEY_2})
    monkeypatch.setattr(settings, "MCP_ENCRYPTION_KEY_ID", 2)

    async with captured_wide_event() as event:
        assert await store.get_bearer_token("github", RUN) == TOKEN
    await store.store_bearer_token("github", TOKEN)

    assert [a["key_id"] for a in _audits(event)] == [1]
    assert (await _raw(pg_engine, user_id, "github"))["access_token"].startswith("v2.2.")
    assert await store.get_bearer_token("github", RUN) == TOKEN
    monkeypatch.setattr(settings, "MCP_ENCRYPTION_KEYS", {})
    monkeypatch.setattr(settings, "MCP_ENCRYPTION_KEY_ID", 1)
    with pytest.raises(CredentialUnreadableError) as caught:
        await store.get_bearer_token("github", RUN)
    assert caught.value.reason is UnreadableReason.UNKNOWN_KEY


async def test_a_legacy_fernet_row_reads_and_its_next_save_upgrades_it(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    fernet = Fernet(TEST_CREDENTIAL_KEY.encode())
    async with pg_engine.begin() as conn:
        await conn.execute(
            insert(MCPCredential).values(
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
    assert row["access_token"].startswith("v2.1.")
    assert row["refresh_token"].startswith("v2.1.")
    assert await store.get_refresh_token("notion", CredentialPurpose.REFRESH) == REFRESH


async def test_a_connector_login_is_sealed_in_its_own_column_and_reads_back_whole(
    pg_engine: AsyncEngine, user_id: str, make_connector_row: Callable[[str, str], Awaitable[None]]
) -> None:
    await make_connector_row(user_id, "gh-cli")
    store = MCPTokenStore(user_id)
    credentials = ConnectorCredentialStore(user_id)
    login = CliLoginCredential(
        files={"~/.config/gh/hosts.yml": b"oauth_token: gho_abc", "~/.db": b"SQLite\x00\xff"}
    )
    await store.store_bearer_token("gh-cli", "a draft-era bundle in the bearer column")

    await credentials.store("gh-cli", login)

    row = await _raw(pg_engine, user_id, "gh-cli")
    assert (row["auth_type"], row["access_token"]) == ("connector", None)
    assert row["credential"].startswith("v2.1.")
    assert "gho_abc" not in row["credential"]
    assert await credentials.get("gh-cli", RUN) == login
    assert await store.is_connected("gh-cli")


async def test_a_connector_key_copied_to_another_connector_does_not_open_and_leaves_its_row(
    pg_engine: AsyncEngine, user_id: str, make_connector_row: Callable[[str, str], Awaitable[None]]
) -> None:
    for connector_id in ("fly", "vercel"):
        await make_connector_row(user_id, connector_id)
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
    assert notion.startswith("v2.1.")
    assert CLIENT_SECRET not in notion
    registration = await store.get("notion", AUTHORIZE)
    assert registration is not None
    assert (registration.client_id, registration.client_secret) == ("cid", CLIENT_SECRET)

    await _set(pg_engine, user_id, "linear", CredentialColumn.CLIENT_REGISTRATION, notion)
    async with captured_wide_event() as event:
        with pytest.raises(CredentialUnreadableError):
            await store.get("linear", CredentialPurpose.REFRESH)
        # A new sign-in registers a client of its own instead.
        assert await store.get("linear", AUTHORIZE) is None
    assert [a["outcome"] for a in _audits(event)] == [UnreadableReason.REJECTED] * 2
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
    assert sealed.startswith("v2.1.")
    assert CLIENT_SECRET not in sealed
    assert await store.get("notion", AUTHORIZE) == legacy
