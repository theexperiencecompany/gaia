"""The self-host account stores on real Postgres.

Covers what only the real database can prove: the partial unique slot index admits one bootstrap
admin but any number of slotless members, and invite redemption is single-use under a race.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.local_credentials import LocalCredentialsRepository
from app.db.repositories.local_invites import LocalInvitesRepository
from app.db.repositories.users import UserRepository
from app.models.auth_models import (
    ADMIN_CREDENTIAL_SLOT,
    LocalCredentialDocument,
    LocalInviteDocument,
)
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

credentials = LocalCredentialsRepository()
invites = LocalInvitesRepository()


def _credential(user_id: str, *, slot: str | None = None) -> LocalCredentialDocument:
    return LocalCredentialDocument(user_id=user_id, password_hash="bcrypt-hash", slot=slot)


async def _users(make_user: MakeUser, count: int) -> list[str]:
    return [await make_user(new_object_id()) for _ in range(count)]


class TestCredentials:
    async def test_one_bootstrap_admin_and_many_members(self, make_user: MakeUser) -> None:
        admin, loser, first, second = await _users(make_user, 4)

        assert await credentials.try_create(_credential(admin, slot=ADMIN_CREDENTIAL_SLOT))
        assert await credentials.try_create(_credential(loser, slot=ADMIN_CREDENTIAL_SLOT)) is None
        await credentials.create(_credential(first))
        await credentials.create(_credential(second))

        assert await credentials.admin_exists() is True
        stored_admin = await credentials.get_admin()
        assert stored_admin is not None and stored_admin.user_id == admin
        assert [c.user_id for c in await credentials.list_all()] == [admin, first, second]
        member = await credentials.get_by_user_id(first)
        assert member is not None and member.slot is None

    async def test_no_credential_means_no_admin(self) -> None:
        assert await credentials.admin_exists() is False
        assert await credentials.get_admin() is None

    async def test_accounts_list_oldest_first_whatever_the_insert_order(
        self, make_user: MakeUser
    ) -> None:
        now = datetime.now(UTC)
        newest, oldest, middle = await _users(make_user, 3)
        for user_id, age in ((newest, 1), (oldest, 3), (middle, 2)):
            await credentials.create(
                _credential(user_id).model_copy(update={"created_at": now - timedelta(days=age)})
            )

        assert [c.user_id for c in await credentials.list_all()] == [oldest, middle, newest]

    async def test_racing_bootstrap_claims_admit_one(self, make_user: MakeUser) -> None:
        users = await _users(make_user, 5)

        outcomes = await asyncio.gather(
            *(credentials.try_create(_credential(u, slot=ADMIN_CREDENTIAL_SLOT)) for u in users)
        )

        assert sum(o is not None for o in outcomes) == 1

    async def test_racing_password_changes_from_one_version_admit_one(
        self, make_user: MakeUser
    ) -> None:
        (user_id,) = await _users(make_user, 1)
        await credentials.create(_credential(user_id))

        changes = await asyncio.gather(
            *(credentials.rotate_password(user_id, new, from_version=0) for new in ("a", "b"))
        )

        (winner,) = [change for change in changes if change is not None]
        assert (winner.password_hash in ("a", "b"), winner.token_version) == (True, 1)
        assert await credentials.get_by_user_id(user_id) == winner

    async def test_a_users_credential_goes_with_the_user(self, make_user: MakeUser) -> None:
        [user] = await _users(make_user, 1)
        await credentials.create(_credential(user))

        await UserRepository().delete(user)

        assert await credentials.get_by_user_id(user) is None


class TestInvites:
    @staticmethod
    def _invite(admin: str, token_hash: str, *, expires_in: timedelta) -> LocalInviteDocument:
        return LocalInviteDocument(
            token_hash=token_hash, created_by=admin, expires_at=datetime.now(UTC) + expires_in
        )

    @pytest.fixture
    async def people(self, make_user: MakeUser) -> tuple[str, str]:
        admin, member = await _users(make_user, 2)
        return admin, member

    async def test_an_invite_is_redeemed_once(self, people: tuple[str, str]) -> None:
        admin, member = people
        await invites.create(self._invite(admin, "h1", expires_in=timedelta(days=1)))
        now = datetime.now(UTC)

        first = await invites.redeem("h1", now)
        assert first is not None and first.used_at == now
        assert await invites.redeem("h1", now) is None

    async def test_finding_a_live_invite_does_not_spend_it(self, people: tuple[str, str]) -> None:
        admin, member = people
        await invites.create(self._invite(admin, "peek", expires_in=timedelta(days=1)))
        await invites.create(self._invite(admin, "stale", expires_in=timedelta(seconds=-1)))
        now = datetime.now(UTC)

        found = await invites.find_redeemable("peek", now)
        assert found is not None and found.used_at is None
        assert await invites.find_redeemable("stale", now) is None
        assert await invites.redeem("peek", now) is not None
        assert await invites.find_redeemable("peek", now) is None

    async def test_racing_redemptions_admit_one(self, people: tuple[str, str]) -> None:
        admin, member = people
        await invites.create(self._invite(admin, "race", expires_in=timedelta(days=1)))
        now = datetime.now(UTC)

        outcomes = await asyncio.gather(*(invites.redeem("race", now) for _ in range(5)))

        assert sum(o is not None for o in outcomes) == 1

    async def test_expired_and_revoked_invites_cannot_be_redeemed(
        self, people: tuple[str, str]
    ) -> None:
        admin, member = people
        await invites.create(self._invite(admin, "old", expires_in=timedelta(seconds=-1)))
        live = await invites.create(self._invite(admin, "live", expires_in=timedelta(days=1)))
        now = datetime.now(UTC)

        assert await invites.revoke(live.id, now) is True
        assert await invites.revoke(live.id, now) is False
        assert await invites.redeem("old", now) is None
        assert await invites.redeem("live", now) is None

    async def test_an_invite_expiring_this_instant_is_no_longer_redeemable(
        self, people: tuple[str, str]
    ) -> None:
        admin, member = people
        invite = await invites.create(self._invite(admin, "edge", expires_in=timedelta(days=1)))

        assert await invites.find_redeemable("edge", invite.expires_at) is None

    async def test_pending_lists_only_redeemable_invites_newest_first(
        self, people: tuple[str, str]
    ) -> None:
        admin, member = people
        now = datetime.now(UTC)
        await invites.create(self._invite(admin, "expired", expires_in=timedelta(seconds=-1)))
        await invites.create(self._invite(admin, "used", expires_in=timedelta(days=1)))
        revoked = await invites.create(self._invite(admin, "revoked", expires_in=timedelta(days=1)))
        for token_hash, age in (("middle", 2), ("newest", 1), ("oldest", 3)):
            await invites.create(
                self._invite(admin, token_hash, expires_in=timedelta(days=1)).model_copy(
                    update={"created_at": now - timedelta(days=age)}
                )
            )
        await invites.redeem("used", now)
        await invites.revoke(revoked.id, now)

        assert [i.token_hash for i in await invites.list_pending(now)] == [
            "newest",
            "middle",
            "oldest",
        ]

    async def test_a_used_invite_cannot_be_revoked(self, people: tuple[str, str]) -> None:
        admin, member = people
        invite = await invites.create(self._invite(admin, "h", expires_in=timedelta(days=1)))
        await invites.redeem("h", datetime.now(UTC))

        assert await invites.revoke(invite.id, datetime.now(UTC)) is False
        assert await invites.revoke("not-an-object-id", datetime.now(UTC)) is False

    async def test_two_invites_never_share_a_digest(self, people: tuple[str, str]) -> None:
        admin, _ = people
        await invites.create(self._invite(admin, "same", expires_in=timedelta(days=1)))
        with pytest.raises(AlreadyExistsError):
            await invites.create(self._invite(admin, "same", expires_in=timedelta(days=1)))

    async def test_an_invite_outlives_the_account_it_created(self, people: tuple[str, str]) -> None:
        admin, member = people
        invite = await invites.create(self._invite(admin, "kept", expires_in=timedelta(days=1)))
        await invites.redeem("kept", datetime.now(UTC))

        await UserRepository().delete(member)

        kept = await invites.get(invite.id)
        assert kept is not None and kept.used_at is not None
