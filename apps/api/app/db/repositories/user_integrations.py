"""Repository for the user_integrations table and its user_integration_accounts rows.

User-scoped; one row per (user_id, integration_id) (UNIQUE), addressed by the business
integration_id within a user. A record is read in one statement: its columns plus its accounts,
oldest first, as an ordered JSON subquery. Every write, account writes included, refreshes the
user's cached record once its unit commits.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import ClassVar, NamedTuple, cast, override

from sqlalchemy import (
    ColumnClause,
    ColumnElement,
    Text,
    delete,
    func,
    insert,
    literal_column,
    or_,
    select,
    tuple_,
    update as sql_update,
)
from sqlalchemy.dialects.postgresql import aggregate_order_by, insert as pg_insert
from sqlalchemy.engine import RowMapping

from app.constants.cache import USER_INTEGRATION_CACHE_PREFIX
from app.constants.db import USER_INTEGRATION_ACCOUNTS_LOCK_CLASS
from app.constants.integrations import IntegrationStatus, ReadIssue, ToolsSetup
from app.db.repositories.cache import CachePolicy, cached_query
from app.db.repositories.errors import RepositoryError
from app.db.repositories.postgres_cached_base import CachedUserScopedPostgresRepository
from app.db.tables.integrations import UserIntegrationAccountRow, UserIntegrationRow
from app.db.typed_sql import typed_sql
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.integration_models import (
    ApprovedConnector,
    IntegrationAccount,
    UserIntegrationDocument,
    UserIntegrationUpdate,
)

_ACCOUNTS = "accounts"
_Account = UserIntegrationAccountRow
#: The enclosing statement's record key, named outright: a child subquery in an INSERT's or
#: UPDATE's RETURNING list is not auto-correlated.
_OUTER_USER_ID: ColumnClause[str] = literal_column(
    f"{UserIntegrationRow.__tablename__}.user_id", Text
)
_OUTER_INTEGRATION_ID: ColumnClause[str] = literal_column(
    f"{UserIntegrationRow.__tablename__}.integration_id", Text
)
_ACCOUNT_FIELDS = tuple(IntegrationAccount.model_fields)


def account_values(account: IntegrationAccount) -> dict[str, object]:
    """Return the user_integration_accounts columns an account is stored as; its status is derived."""
    return cast(
        "dict[str, object]",
        account.model_dump(exclude=set(IntegrationAccount.model_computed_fields)),
    )


def _accounts_subquery() -> ColumnElement[object]:
    pairs: list[object] = []
    for name in _ACCOUNT_FIELDS:
        pairs.extend((name, getattr(_Account, name)))
    account = func.jsonb_build_object(*pairs)
    return typed_sql(
        select(func.jsonb_agg(aggregate_order_by(account, _Account.position)))
        .where(_Account.user_id == _OUTER_USER_ID, _Account.integration_id == _OUTER_INTEGRATION_ID)
        .scalar_subquery()
        .label(_ACCOUNTS)
    )


def _record_of(user_id: str, integration_id: str) -> tuple[ColumnElement[bool], ...]:
    return (
        UserIntegrationRow.user_id == user_id,
        UserIntegrationRow.integration_id == integration_id,
    )


def _status_write(status: IntegrationStatus, expired_reason: str | None) -> dict[str, object]:
    """Return the values a status move writes, stamped now."""
    # pragma: no mutate start — a naive stamp reads as local time and stores the same instant
    return {"status": status, **_status_stamps(status, expired_reason, datetime.now(UTC))}
    # pragma: no mutate end


def _status_stamps(
    status: IntegrationStatus, expired_reason: str | None, now: datetime
) -> dict[str, object]:
    """Return the stamps a status move writes: connecting clears the expiry, expiring records it.

    CONNECTED/EXPIRED are provider-observed states, so they also stamp
    last_verified_at; CREATED is an attempt and stamps nothing.
    """
    if status == IntegrationStatus.CONNECTED:
        return {
            "connected_at": now,
            "expired_at": None,
            "expired_reason": None,
            "last_verified_at": now,
        }
    if status == IntegrationStatus.EXPIRED:
        return {"expired_at": now, "expired_reason": expired_reason, "last_verified_at": now}
    return {}


class ConnectTransition(NamedTuple):
    """What a CONNECTED write did to the record it wrote."""

    #: Whether this write is the one that connected the record.
    newly_connected: bool
    #: Whether the record had been connected before, so this connect brings it back.
    reconnected: bool


class UserIntegrationsRepository(
    CachedUserScopedPostgresRepository[UserIntegrationDocument, UserIntegrationUpdate]
):
    table = UserIntegrationRow
    document_model = UserIntegrationDocument
    update_model = UserIntegrationUpdate
    uses_object_id = True
    identity_field = "integration_id"
    # Read on every tool call and trigger event (which account a call or event is);
    # every write here goes through the base, which bumps the user's generation.
    cache_policy = CachePolicy(prefix=USER_INTEGRATION_CACHE_PREFIX)
    composed_fields: ClassVar[frozenset[str]] = frozenset({_ACCOUNTS})

    # ------------------------------------------------- row <-> document mapping

    @override
    def _document_columns(self) -> list[ColumnElement[object]]:
        return [*super()._document_columns(), _accounts_subquery()]

    @override
    def _to_model(self, row: RowMapping) -> UserIntegrationDocument:
        fields: dict[str, object] = {
            name: row[name]
            for name in UserIntegrationDocument.model_fields
            if name not in self.composed_fields
        }
        fields[_ACCOUNTS] = row[_ACCOUNTS] or []
        return UserIntegrationDocument.model_validate(fields)

    # ------------------------------------------------- write primitives

    @unit_of_work
    @override
    async def create(self, doc: UserIntegrationDocument) -> UserIntegrationDocument:
        """Insert the record, then its accounts, in one unit."""
        stored = await super().create(doc)
        if not doc.accounts:
            return stored
        await self._insert_accounts(doc.user_id, doc.integration_id, doc.accounts)
        return await self._refresh(doc.user_id, doc.integration_id)

    @unit_of_work
    async def create_if_absent(
        self, doc: UserIntegrationDocument
    ) -> UserIntegrationDocument | None:
        """Insert the record and its accounts unless the user already has the integration; None when they do."""
        # pragma: no mutate start — the (user, integration) pair is the table's only unique key
        claim = (
            self._insert_statement(doc)
            .on_conflict_do_nothing(
                index_elements=[UserIntegrationRow.user_id, UserIntegrationRow.integration_id]
            )
            .returning(*self._document_columns())
        )
        # pragma: no mutate end
        stored = await self._one(claim)
        if stored is None:
            return None
        if not doc.accounts:
            await self._after_write([stored])
            return stored
        await self._insert_accounts(doc.user_id, doc.integration_id, doc.accounts)
        return await self._refresh(doc.user_id, doc.integration_id)

    @unit_of_work
    async def lock_record(
        self, user_id: str, integration_id: str
    ) -> UserIntegrationDocument | None:
        """Take the user's lock on this integration's accounts until the open unit ends, then read the record fresh.

        Changes to one account list queue behind each other, so a read-modify-write of it
        cannot lose a racing change. Needs an open unit; the read bypasses the cache.
        """
        uow = current_unit()
        await self._scalars(
            select(
                func.pg_advisory_xact_lock(
                    USER_INTEGRATION_ACCOUNTS_LOCK_CLASS,
                    func.hashtext(f"{user_id}:{integration_id}"),
                )
            )
        )
        uow.mark_written(self.cache_policy.scope_key(user_id))
        return await self._find_one(*_record_of(user_id, integration_id))

    @staticmethod
    def _account_rows(
        user_id: str, integration_id: str, accounts: Sequence[IntegrationAccount]
    ) -> list[dict[str, object]]:
        return [
            {
                "user_id": user_id,
                "integration_id": integration_id,
                "position": position,
                **account_values(account),
            }
            for position, account in enumerate(accounts)
        ]

    async def _insert_accounts(
        self, user_id: str, integration_id: str, accounts: Sequence[IntegrationAccount]
    ) -> None:
        await self._rowcount(
            insert(_Account).values(self._account_rows(user_id, integration_id, accounts))
        )

    async def _replace_accounts(
        self, user_id: str, integration_id: str, accounts: Sequence[IntegrationAccount]
    ) -> None:
        """Make the record's account rows exactly accounts, keeping the rows of those that stay.

        A watch cascades from its account's row, so an account that stays is updated in place;
        only an account that left the list loses its row (and the watches limited to it).
        """
        await self._rowcount(
            delete(_Account).where(
                _Account.user_id == user_id,
                _Account.integration_id == integration_id,
                _Account.id.not_in([account.id for account in accounts]),
            )
        )
        if not accounts:
            return
        statement = pg_insert(_Account).values(
            self._account_rows(user_id, integration_id, accounts)
        )
        key = ("user_id", "integration_id", "id")
        await self._rowcount(
            statement.on_conflict_do_update(
                index_elements=list(key),
                set_={
                    column.name: column for column in statement.excluded if column.name not in key
                },
            )
        )

    async def _refresh(self, user_id: str, integration_id: str) -> UserIntegrationDocument:
        """Read the record as this unit left it and refresh the user's cache on commit."""
        stored = await self._find_one(*_record_of(user_id, integration_id))
        if stored is None:
            raise RepositoryError(f"user_integrations record {integration_id} vanished mid-write")
        await self._after_write([stored])
        return stored

    @unit_of_work
    async def _upsert(
        self, user_id: str, integration_id: str, values: dict[str, object]
    ) -> UserIntegrationDocument:
        """Set values on the user's record, creating it (created now) when absent."""
        changed = dict(values)
        statement = (
            pg_insert(UserIntegrationRow)
            .values(
                user_id=user_id,
                integration_id=integration_id,
                **changed,
            )
            .on_conflict_do_update(
                index_elements=[UserIntegrationRow.user_id, UserIntegrationRow.integration_id],
                set_=changed,
            )
            .returning(*self._document_columns())
        )
        stored = await self._one(statement)
        if stored is None:
            raise RepositoryError(f"user_integrations upsert returned no row for {integration_id}")
        await self._after_write([stored])
        return stored

    @unit_of_work
    async def _set(
        self, values: dict[str, object], *where: ColumnElement[bool]
    ) -> UserIntegrationDocument | None:
        statement = (
            sql_update(UserIntegrationRow)
            .where(*where)
            .values(dict(values))
            .returning(*self._document_columns())
        )
        stored = await self._one(statement)
        if stored is not None:
            await self._after_write([stored])
        return stored

    # ------------------------------------------------- reads

    @cached_query(UserIntegrationDocument)
    async def get_for_user(
        self, user_id: str, integration_id: str
    ) -> UserIntegrationDocument | None:
        return await self._find_one(*_record_of(user_id, integration_id))

    @cached_query(list[UserIntegrationDocument])
    @override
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

    async def delete_for_integrations(self, integration_ids: Sequence[str]) -> int:
        """Delete every user's record of the integrations, refreshing each owner's cache."""
        return await self._delete_where(UserIntegrationRow.integration_id.in_(integration_ids))

    async def delete_for_user(self, user_id: str, integration_id: str) -> bool:
        """Delete the user's record; its accounts go with it (ON DELETE CASCADE)."""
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

        The stored record is the only thing that tells the two apart: a live
        status check just says "not usable".
        """
        doc = await self.get_for_user(user_id, integration_id)
        return doc is not None and doc.status == IntegrationStatus.EXPIRED

    async def user_ids_with_integration(self, integration_id: str) -> list[str]:
        """Every user_id that has added integration_id (cross-user fan-out for cache-bust/cleanup)."""
        return await self._distinct("user_id", UserIntegrationRow.integration_id == integration_id)

    async def user_ids_with_a_connection(self) -> list[str]:
        """Every user_id with at least one connected integration."""
        return await self._distinct(
            "user_id", UserIntegrationRow.status == IntegrationStatus.CONNECTED
        )

    # ------------------------------------------------- writes

    async def set_status(
        self,
        user_id: str,
        integration_id: str,
        *,
        status: IntegrationStatus,
        expired_reason: str | None = None,
    ) -> bool:
        """Upsert the user's connection status; always succeeds (the upsert matches or inserts).

        connected_at/expired_at/expired_reason stamp on their transitions; reconnecting
        clears the expiry stamps.
        """
        await self._upsert(user_id, integration_id, _status_write(status, expired_reason))
        return True

    @unit_of_work
    async def mark_connected(self, user_id: str, integration_id: str) -> ConnectTransition:
        """Write CONNECTED under the record's lock and report what that write changed.

        A racing connect queues behind the lock and finds the record already connected, so two
        callbacks landing together produce one transition, not two.
        """
        previous = await self.lock_record(user_id, integration_id)
        reconnected = previous is not None and previous.connected_at is not None
        if previous is not None and previous.status == IntegrationStatus.CONNECTED:
            # A re-auth replaced the credential: stamp the verification time
            # so a concurrent verifier holding the pre-callback snapshot loses
            # its conditional write instead of expiring the restored credential.
            await self._set(
                {"last_verified_at": datetime.now(UTC)}, *_record_of(user_id, integration_id)
            )
            return ConnectTransition(newly_connected=False, reconnected=reconnected)
        await self._upsert(
            user_id, integration_id, _status_write(IntegrationStatus.CONNECTED, None)
        )
        return ConnectTransition(newly_connected=True, reconnected=reconnected)

    @unit_of_work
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

        Transition stamps move only on a real transition; conditional writes
        land only while status and last_verified_at are still as observed.
        """
        now = datetime.now(UTC)
        transition = expected_status is None or expected_status != status
        values: dict[str, object] = {"status": status, "last_verified_at": now}
        if transition:
            values.update(_status_stamps(status, expired_reason, now))
        if expected_status is None:
            await self._upsert(user_id, integration_id, values)
            return True
        stored = await self._set(
            values,
            *_record_of(user_id, integration_id),
            UserIntegrationRow.status == expected_status,
            UserIntegrationRow.last_verified_at == expected_last_verified_at,
        )
        return stored is not None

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
        conditions: list[ColumnElement[bool]] = [
            or_(
                UserIntegrationRow.last_verified_at.is_(None),
                UserIntegrationRow.last_verified_at < before,
            )
        ]
        if exclude:
            conditions.append(
                ~tuple_(UserIntegrationRow.user_id, UserIntegrationRow.integration_id).in_(exclude)
            )
        statement = (
            select(*self._document_columns())
            .where(*conditions)
            .order_by(UserIntegrationRow.last_verified_at.asc().nulls_first())
            .limit(limit)
        )
        return [self._to_model(row) for row in await self._rows(statement)]

    async def set_tools_setup(
        self,
        user_id: str,
        integration_id: str,
        state: ToolsSetup,
        *,
        only_from: ToolsSetup | None = None,
    ) -> bool:
        """Record where the integration's tool discovery stands; with only_from, only out of that state."""
        guard = () if only_from is None else (UserIntegrationRow.tools_setup == only_from,)
        stored = await self._set(
            {"tools_setup": state}, *_record_of(user_id, integration_id), *guard
        )
        return stored is not None

    async def set_approved_connector(
        self, user_id: str, integration_id: str, approved: ApprovedConnector
    ) -> None:
        """Record the connector the user's connect approved; a later spec asks again."""
        # A spec holds only JSON's own types today, so the mode shows only once a field adds another.
        stored = approved.model_dump(mode="json")  # pragma: no mutate
        await self._upsert(user_id, integration_id, {"approved_connector": stored})

    async def set_read_issue(
        self,
        user_id: str,
        integration_id: str,
        issue: ReadIssue | None,
        *,
        only_from: ReadIssue | None = None,
    ) -> bool:
        """Record why reading failed, None once it reads; False when the record held it already.

        With only_from, the issue changes only out of that one.
        """
        current = UserIntegrationRow.read_issue
        guard = current.is_distinct_from(issue) if only_from is None else current == only_from
        # pragma: no mutate start — a naive stamp reads as local time and stores the same instant
        stamp = None if issue is None else datetime.now(UTC)
        # pragma: no mutate end
        stored = await self._set(
            {"read_issue": issue, "read_issue_at": stamp},
            *_record_of(user_id, integration_id),
            guard,
        )
        return stored is not None

    async def mark_first_read(self, user_id: str, integration_id: str) -> bool:
        """Stamp the first time GAIA read the integration; True only for the read that stamped it."""
        # pragma: no mutate start — a naive stamp reads as local time and stores the same instant
        now = datetime.now(UTC)
        # pragma: no mutate end
        stored = await self._set(
            {"first_read_at": now},
            *_record_of(user_id, integration_id),
            UserIntegrationRow.first_read_at.is_(None),
        )
        return stored is not None

    @unit_of_work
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
        """Replace the account list and primary, with the status derived from them, in one unit.

        Status stamps follow set_status: connected clears the expiry, expired records it.
        """
        await self._upsert(user_id, integration_id, _status_write(status, expired_reason))
        await self._replace_accounts(user_id, integration_id, accounts)
        # After the accounts: the primary's foreign key needs its account row to exist.
        return await self._upsert(
            user_id, integration_id, {"primary_account_id": primary_account_id}
        )

    @unit_of_work
    async def set_account_nickname(
        self, user_id: str, integration_id: str, account_id: str, nickname: str | None
    ) -> UserIntegrationDocument | None:
        """Name one account in place, so concurrent writes to other accounts survive; None when absent."""
        # pragma: no mutate start — an account id is unique on its own; the record key only restates it
        renamed = (
            sql_update(_Account)
            .where(
                _Account.user_id == user_id,
                _Account.integration_id == integration_id,
                _Account.id == account_id,
            )
            .values(nickname=nickname)
            .returning(_Account.id)
        )
        # pragma: no mutate end
        if not await self._scalars(renamed):
            return None
        return await self._refresh(user_id, integration_id)

    async def user_ids_keeping_connector(self, integration_id: str, publisher_id: str) -> list[str]:
        """Every user other than the publisher whose connect approved this connector, so they keep a copy."""
        return await self._distinct(
            "user_id",
            UserIntegrationRow.integration_id == integration_id,
            UserIntegrationRow.user_id != publisher_id,
            UserIntegrationRow.approved_connector.is_not(None),
        )


user_integration_repository = UserIntegrationsRepository()
