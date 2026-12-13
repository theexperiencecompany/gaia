"""Repository for the user_integrations collection.

User-scoped; one document per (user_id, integration_id) (unique index),
addressed by the business integration_id within a user. Tracks which
integrations a user has added and whether they are connected.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import NamedTuple

from pymongo.errors import DuplicateKeyError

from app.constants.cache import USER_INTEGRATION_CACHE_PREFIX
from app.constants.integrations import IntegrationStatus, ToolsSetup
from app.db.repositories.cache import CachePolicy
from app.db.repositories.cached_base import CachedUserScopedRepository, cached_query
from app.models.integration_models import (
    IntegrationAccount,
    UserIntegrationDocument,
    UserIntegrationUpdate,
)

_SET_ON_INSERT = "$setOnInsert"
_COND = "$cond"
_IF_NULL = "$ifNull"
_ACCOUNTS_REF = "$accounts"


class ConnectTransition(NamedTuple):
    """What a CONNECTED write did to the record it wrote."""

    #: Whether this write is the one that connected the record.
    newly_connected: bool
    #: Whether the record had been connected before, so this connect brings it back.
    reconnected: bool


class UserIntegrationsRepository(
    CachedUserScopedRepository[UserIntegrationDocument, UserIntegrationUpdate]
):
    collection_name = "user_integrations"
    document_model = UserIntegrationDocument
    update_model = UserIntegrationUpdate
    uses_object_id = True
    identity_field = "integration_id"
    # Read on every tool call and trigger event (which account a call or event is);
    # every write here goes through the base, which bumps the user's generation.
    cache_policy = CachePolicy(prefix=USER_INTEGRATION_CACHE_PREFIX)

    @cached_query(UserIntegrationDocument)
    async def get_for_user(
        self, user_id: str, integration_id: str
    ) -> UserIntegrationDocument | None:
        return await self._find_one({"user_id": user_id, "integration_id": integration_id})

    @cached_query(list[UserIntegrationDocument])
    async def list_for_user(
        self,
        user_id: str,
        *,
        sort: Sequence[tuple[str, int]] | None = None,
        limit: int = 0,
        skip: int = 0,
    ) -> list[UserIntegrationDocument]:
        return await super().list_for_user(user_id, sort=sort, limit=limit, skip=skip)

    async def exists(self, user_id: str, integration_id: str) -> bool:
        return await self.get_for_user(user_id, integration_id) is not None

    async def list_for_user_newest_first(self, user_id: str) -> list[UserIntegrationDocument]:
        return await self.list_for_user(user_id, sort=[("created_at", -1)])

    async def delete_for_user(self, user_id: str, integration_id: str) -> bool:
        return await self.delete(integration_id, user_id=user_id)

    async def is_connected(self, user_id: str, integration_id: str) -> bool:
        doc = await self.get_for_user(user_id, integration_id)
        return doc is not None and doc.status == IntegrationStatus.CONNECTED

    async def has_connected_before(self, user_id: str, integration_id: str) -> bool:
        """Whether this user's record was ever connected; connected_at survives a later expiry or re-auth."""
        doc = await self.get_for_user(user_id, integration_id)
        return doc is not None and doc.connected_at is not None

    async def is_expired(self, user_id: str, integration_id: str) -> bool:
        """Whether a *dead* connection, not one never set up, is why this is unusable.

        The stored record is the only thing that tells the two apart — a live
        status check just says "not usable".
        """
        doc = await self.get_for_user(user_id, integration_id)
        return doc is not None and doc.status == IntegrationStatus.EXPIRED

    async def mark_connected(self, user_id: str, integration_id: str) -> ConnectTransition:
        """Write CONNECTED and report the transition, decided by the one write that makes it.

        The update matches only a record not already connected, and inserts one when the
        user has none; a record already CONNECTED turns that upsert into a duplicate-key
        insert, and the loser reports a re-auth rather than a second connect. Two callbacks
        landing together therefore produce one transition, not two.
        """
        now = datetime.now(UTC)
        try:
            previous = await self._apply_raw_update(
                {"user_id": user_id, "integration_id": integration_id},
                {
                    "$set": {
                        "status": IntegrationStatus.CONNECTED,
                        "connected_at": now,
                        "last_verified_at": now,
                        "expired_at": None,
                        "expired_reason": None,
                    },
                    _SET_ON_INSERT: {"created_at": now},
                },
                extra_filter={"status": {"$ne": IntegrationStatus.CONNECTED}},
                return_document=False,
                upsert=True,
            )
        except DuplicateKeyError:
            # Already connected (a re-auth): stamp last_verified_at so a
            # concurrent verifier's conditional write loses instead of expiring it.
            existing = await self.get_for_user(user_id, integration_id)
            if existing is not None:
                await self._apply_raw_update(
                    {"user_id": user_id, "integration_id": integration_id},
                    {"$set": {"last_verified_at": now}},
                )
            return ConnectTransition(
                newly_connected=False,
                reconnected=existing is not None and existing.connected_at is not None,
            )
        if previous is None:
            return ConnectTransition(newly_connected=True, reconnected=False)
        return ConnectTransition(
            newly_connected=True, reconnected=previous.connected_at is not None
        )

    async def set_status(
        self,
        user_id: str,
        integration_id: str,
        *,
        status: IntegrationStatus,
        expired_reason: str | None = None,
    ) -> bool:
        """Upsert the user's connection status; always succeeds (the upsert matches or inserts).

        connected_at/expired_at/expired_reason stamp on their transitions;
        reconnecting clears the expiry stamps.
        """
        set_fields: dict[str, object] = {
            "status": status,
            "user_id": user_id,
            "integration_id": integration_id,
        }
        if status == IntegrationStatus.CONNECTED:
            set_fields["connected_at"] = datetime.now(UTC)
            set_fields["last_verified_at"] = datetime.now(UTC)
            set_fields["expired_at"] = None
            set_fields["expired_reason"] = None
        elif status == IntegrationStatus.EXPIRED:
            set_fields["expired_at"] = datetime.now(UTC)
            set_fields["last_verified_at"] = datetime.now(UTC)
            set_fields["expired_reason"] = expired_reason
        doc = await self._apply_raw_update(
            {"user_id": user_id, "integration_id": integration_id},
            {"$set": set_fields, _SET_ON_INSERT: {"created_at": datetime.now(UTC)}},
            upsert=True,
        )
        return doc is not None

    async def record_verification(
        self,
        user_id: str,
        integration_id: str,
        *,
        status: IntegrationStatus,
        expired_reason: str | None = None,
        expected_status: IntegrationStatus | None = None,
        expected_last_verified_at: datetime | None = None,
    ) -> bool:
        """Write the provider-confirmed status and its verification time.

        Transition stamps move only on a real transition (expected_status
        differs); same-status re-verification refreshes last_verified_at only.
        """
        now = datetime.now(UTC)
        set_fields: dict[str, object] = {
            "status": status,
            "user_id": user_id,
            "integration_id": integration_id,
            "last_verified_at": now,
        }
        # Transition stamps describe the connection/expiry events, so a
        # same-status re-verification must not rewrite them (or clear a
        # recorded expiry reason) with the sweep time / a fresh None.
        transition = expected_status is None or expected_status != status
        if transition and status == IntegrationStatus.CONNECTED:
            set_fields["connected_at"] = now
            set_fields["expired_at"] = None
            set_fields["expired_reason"] = None
        elif transition and status == IntegrationStatus.EXPIRED:
            set_fields["expired_at"] = now
            set_fields["expired_reason"] = expired_reason
        doc = await self._apply_raw_update(
            {"user_id": user_id, "integration_id": integration_id},
            {"$set": set_fields, _SET_ON_INSERT: {"created_at": now}},
            # Conditional writes never upsert: with no index guarantee in
            # every environment, an upsert-insert could duplicate the row
            # instead of reporting the lost race.
            upsert=expected_status is None,
            extra_filter={"status": expected_status, "last_verified_at": expected_last_verified_at}
            if expected_status is not None
            else None,
        )
        return doc is not None

    async def list_unverified(
        self,
        *,
        before: datetime,
        limit: int,
        exclude: Sequence[tuple[str, str]] = (),
    ) -> list[UserIntegrationDocument]:
        """Rows never verified or verified before the given horizon, oldest first.

        Bounded sweep set for the daily reconciler; the last_verified_at
        index serves the sort, never-verified rows first. exclude carries
        (user_id, integration_id) pairs already attempted this sweep.
        """
        filter_: dict[str, object] = {
            "$or": [
                {"last_verified_at": None},
                {"last_verified_at": {"$lt": before}},
            ]
        }
        if exclude:
            filter_["$nor"] = [
                {"user_id": user_id, "integration_id": integration_id}
                for user_id, integration_id in exclude
            ]
        return await self._find(
            filter_,
            sort=[("last_verified_at", 1)],
            limit=limit,
        )

    async def set_tools_setup(
        self,
        user_id: str,
        integration_id: str,
        state: ToolsSetup,
        *,
        only_from: ToolsSetup | None = None,
    ) -> bool:
        """Record where the integration's tool discovery stands; with only_from, only out of that state."""
        query: dict[str, object] = {"user_id": user_id, "integration_id": integration_id}
        if only_from is not None:
            query["tools_setup"] = only_from
        doc = await self._apply_raw_update(query, {"$set": {"tools_setup": state}})
        return doc is not None

    async def save_accounts(
        self,
        user_id: str,
        integration_id: str,
        *,
        accounts: list[IntegrationAccount],
        primary_account_id: str | None,
        status: IntegrationStatus,
        expired_reason: str | None = None,
    ) -> UserIntegrationDocument:
        """Replace the account list and primary, with the status derived from them, in one write.

        Status stamps follow set_status: connected clears the expiry, expired records it.
        """
        now = datetime.now(UTC)
        set_fields: dict[str, object] = {
            "user_id": user_id,
            "integration_id": integration_id,
            "accounts": [a.model_dump() for a in accounts],
            "primary_account_id": primary_account_id,
            "status": status,
        }
        if status == IntegrationStatus.CONNECTED:
            set_fields["connected_at"] = now
            set_fields["last_verified_at"] = now
            set_fields["expired_at"] = None
            set_fields["expired_reason"] = None
        elif status == IntegrationStatus.EXPIRED:
            set_fields["expired_at"] = now
            set_fields["last_verified_at"] = now
            set_fields["expired_reason"] = expired_reason
        doc = await self._apply_raw_update(
            {"user_id": user_id, "integration_id": integration_id},
            {"$set": set_fields, _SET_ON_INSERT: {"created_at": now}},
            upsert=True,
        )
        if doc is None:
            raise RuntimeError(f"user_integrations upsert returned nothing for {integration_id}")
        return doc

    async def set_account_nickname(
        self, user_id: str, integration_id: str, account_id: str, nickname: str | None
    ) -> UserIntegrationDocument | None:
        """Name one account in place, so concurrent writes to other accounts survive; None when absent."""
        return await self._apply_raw_update(
            {
                "user_id": user_id,
                "integration_id": integration_id,
                "accounts.id": account_id,
            },
            {"$set": {"accounts.$[account].nickname": nickname}},
            array_filters=[{"account.id": account_id}],
        )

    async def transition_account(
        self,
        user_id: str,
        integration_id: str,
        account_id: str,
        *,
        guard: Mapping[str, object],
        updates: Mapping[str, object],
    ) -> UserIntegrationDocument | None:
        """Apply updates to one account only while it still matches guard; None when it does not.

        The guard and the write are one update, so of two callbacks racing to restore the
        same account exactly one transitions it; the other matches nothing and the caller
        is not a publisher. A transition reconnects, so the record's expiry stamps clear.
        """
        now = datetime.now(UTC)
        set_fields: dict[str, object] = {
            f"accounts.$[account].{field}": value for field, value in updates.items()
        }
        set_fields.update(
            {
                "status": IntegrationStatus.CONNECTED,
                "connected_at": now,
                "last_verified_at": now,
                "expired_at": None,
                "expired_reason": None,
            }
        )
        return await self._apply_raw_update(
            {
                "user_id": user_id,
                "integration_id": integration_id,
                "accounts": {"$elemMatch": {"id": account_id, **guard}},
            },
            {"$set": set_fields},
            array_filters=[{"account.id": account_id}],
        )

    async def append_account_if_absent(
        self, user_id: str, integration_id: str, account: IntegrationAccount
    ) -> UserIntegrationDocument:
        """Append account unless its provider account is already on the record; return the record.

        The presence check and the append are one pipeline update, so two callbacks for the
        same new provider account store one account between them; the loser's caller finds
        the winner's account by provider id in the returned record.
        """
        now = datetime.now(UTC)
        # The filter supplies the identity fields on insert; the pipeline below stamps the rest.
        await self._apply_raw_update(
            {"user_id": user_id, "integration_id": integration_id},
            {_SET_ON_INSERT: {"created_at": now}},
            upsert=True,
        )
        present = {
            "$anyElementTrue": [
                {
                    "$map": {
                        "input": {_IF_NULL: [_ACCOUNTS_REF, []]},
                        "as": "acct",
                        "in": {
                            "$eq": ["$$acct.connected_account_id", account.connected_account_id]
                        },
                    }
                }
            ]
        }
        doc = await self._apply_pipeline_update(
            {"user_id": user_id, "integration_id": integration_id},
            [
                {
                    "$set": {
                        "accounts": {
                            _COND: [
                                present,
                                {_IF_NULL: [_ACCOUNTS_REF, []]},
                                {
                                    "$concatArrays": [
                                        {_IF_NULL: [_ACCOUNTS_REF, []]},
                                        [account.model_dump()],
                                    ]
                                },
                            ]
                        },
                        "primary_account_id": {
                            _COND: [
                                present,
                                "$primary_account_id",
                                {_IF_NULL: ["$primary_account_id", account.id]},
                            ]
                        },
                        "status": {_COND: [present, "$status", account.status.value]},
                        "connected_at": {_COND: [present, "$connected_at", now]},
                        "last_verified_at": {_COND: [present, "$last_verified_at", now]},
                        "expired_at": {_COND: [present, "$expired_at", None]},
                        "expired_reason": {_COND: [present, "$expired_reason", None]},
                        "updated_at": {_COND: [present, "$updated_at", now]},
                    }
                }
            ],
        )
        if doc is None:
            raise RuntimeError(f"user_integrations append returned nothing for {integration_id}")
        return doc

    async def replace_legacy_account(
        self,
        user_id: str,
        integration_id: str,
        *,
        accounts: list[IntegrationAccount],
        primary_account_id: str | None,
        status: IntegrationStatus,
    ) -> UserIntegrationDocument | None:
        """Move a pre-multi-account record onto its account list, dropping its single account id."""
        return await self._apply_raw_update(
            {"user_id": user_id, "integration_id": integration_id},
            {
                "$set": {
                    "accounts": [a.model_dump() for a in accounts],
                    "primary_account_id": primary_account_id,
                    "status": status,
                },
                "$unset": {"connected_account_id": ""},
            },
        )

    async def user_ids_with_integration(self, integration_id: str) -> list[str]:
        """Every user_id that has added integration_id (cross-user fan-out for cache-bust/cleanup)."""
        return await self._distinct("user_id", {"integration_id": integration_id})


user_integration_repository = UserIntegrationsRepository()
