"""The admin password reset keeps the administrator's account and data, and logs out every session."""

from __future__ import annotations

import bcrypt
import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.local_credentials import LocalCredentialsRepository
from app.models.auth_models import ADMIN_CREDENTIAL_SLOT, LocalCredentialDocument
from app.scripts.reset_admin_password import reset_admin_credential
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

credentials = LocalCredentialsRepository()


@pytest.fixture
async def accounts(make_user: MakeUser) -> tuple[str, str]:
    admin, member = await make_user(new_object_id()), await make_user(new_object_id())
    await credentials.create(
        LocalCredentialDocument(
            user_id=admin, slot=ADMIN_CREDENTIAL_SLOT, password_hash="old-hash", token_version=3
        )
    )
    await credentials.create(LocalCredentialDocument(user_id=member, password_hash="member-hash"))
    return admin, member


async def test_the_admin_signs_in_with_the_new_password_and_every_session_is_revoked(
    accounts: tuple[str, str],
) -> None:
    admin_id, _ = accounts

    password = await reset_admin_credential()

    assert password is not None
    assert len(password) == 24  # 18 random bytes, url-safe base64
    admin = await credentials.get_admin()
    assert admin is not None and admin.user_id == admin_id
    assert bcrypt.checkpw(password.encode(), admin.password_hash.encode())
    assert admin.token_version == 4


async def test_members_are_untouched(accounts: tuple[str, str]) -> None:
    _, member_id = accounts

    await reset_admin_credential()

    member = await credentials.get_by_user_id(member_id)
    assert member is not None
    assert (member.password_hash, member.token_version) == ("member-hash", 0)


async def test_without_an_admin_there_is_nothing_to_reset() -> None:
    assert await reset_admin_credential() is None
