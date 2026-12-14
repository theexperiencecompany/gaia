"""Each table whose row has an identity of its own is keyed by it, with no surrogate id beside it."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import ensure_postgres_conversation

from app.db.repositories.approval_ledger import approval_ledger_repository, new_approval_id
from app.db.repositories.calendar import calendar_repository
from app.db.repositories.e2b_sandboxes import e2b_sandbox_repository
from app.db.repositories.local_credentials import local_credentials_repository
from app.models.auth_models import LocalCredentialDocument
from app.models.hil_models import ApprovalProposal
from app.models.sandbox_models import SandboxAcquisition
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.mark.parametrize(
    ("table", "key"),
    [
        ("approval_ledger", ["approval_id"]),
        ("calendar", ["user_id"]),
        ("e2b_sandboxes", ["user_id"]),
        ("auth_credentials", ["user_id"]),
    ],
)
async def test_the_table_is_keyed_by_its_own_identity_alone(
    pg_engine: AsyncEngine, table: str, key: list[str]
) -> None:
    async with pg_engine.connect() as connection:
        primary_key = (
            await connection.execute(
                text(
                    "SELECT a.attname FROM pg_index i "
                    "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey) "
                    "WHERE i.indrelid = CAST(:table AS regclass) AND i.indisprimary"
                ),
                {"table": table},
            )
        ).scalars()
        columns = (
            await connection.execute(
                text("SELECT column_name FROM information_schema.columns WHERE table_name = :t"),
                {"t": table},
            )
        ).scalars()
        assert (sorted(primary_key), "id" in set(columns)) == (key, False)


async def test_a_users_calendar_preferences_are_addressed_by_the_user(make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())
    await calendar_repository.set_selected_calendars(user_id, ["primary"])

    stored = await calendar_repository.get(user_id)

    assert stored is not None and stored.selected_calendars == ["primary"]


async def test_a_users_sandbox_is_addressed_by_the_user(make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())
    await e2b_sandbox_repository.record_acquisition(
        SandboxAcquisition(
            user_id=user_id,
            sandbox_id="sbx_1",
            template_id="tpl_1",
            shard_id=0,
            workspace_version=1,
            last_canary_ts="2026-12-10T00:00:00+00:00",
            timestamp=datetime.now(UTC),
        )
    )

    stored = await e2b_sandbox_repository.get(user_id)

    assert stored is not None and stored.sandbox_id == "sbx_1"


async def test_a_users_local_credential_is_addressed_by_the_user(make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())
    await local_credentials_repository.create(
        LocalCredentialDocument(user_id=user_id, password_hash="bcrypt-hash")
    )

    stored = await local_credentials_repository.get(user_id)

    assert stored is not None and stored.password_hash == "bcrypt-hash"


async def test_an_approval_is_addressed_by_its_approval_id(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user_id = await make_user(new_object_id())
    conversation_id = f"conv-{new_object_id()}"
    await ensure_postgres_conversation(pg_engine, conversation_id, user_id)
    approval_id = new_approval_id()
    await approval_ledger_repository.register(
        ApprovalProposal(
            conversation_id=conversation_id,
            user_id=user_id,
            fingerprint="fp",
            tool_name="GMAIL_SEND_EMAIL",
        ),
        approval_id,
    )

    stored = await approval_ledger_repository.get(approval_id)

    assert stored is not None and stored.conversation_id == conversation_id
