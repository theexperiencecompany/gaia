"""Repository for the users table, with its onboarding, onboarding-step and platform-link tables.

A user is read in one statement: the users columns plus the onboarding row, its reached steps and
the platform links as JSON subqueries, composed into the UserDocument every caller already knew.
quiet_hours and first_steps are composed from users columns.

Caching is on and global: get_by_email (the authentication hot path) cannot know which user it
resolves to before it reads, so any user's write bumps the one generation. Every write here,
child-table writes included, refreshes the user's entity cache once its unit commits. The one
exception is set_last_active, which fires on every active minute and so skips the cache; activity
is read through get_activity_dates instead.

hil_preferences and nurture are composed too: standing permissions, tool overrides and nurture
events are child-table rows, each change one set-based statement, so concurrent changes land.
notification_channel_prefs and feature_flags stay JSONB, merged in place by one UPDATE.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import ClassVar

from pydantic import BaseModel, TypeAdapter
from sqlalchemy import (
    Column,
    ColumnClause,
    ColumnElement,
    Select,
    Text,
    and_,
    cast,
    delete,
    func,
    inspect,
    literal,
    literal_column,
    not_,
    or_,
    select,
    update as sql_update,
)
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by, insert as pg_insert
from sqlalchemy.engine import RowMapping

from app.config.feature_flags import FeatureFlag
from app.constants.cache import USER_CACHE_PREFIX
from app.constants.email import SignupDelivery
from app.constants.notifications import DEFAULT_CHANNEL_PREFERENCES, NotificationChannel
from app.constants.user_activity import ActivityStatus
from app.db.repositories.cache import CachePolicy, cached_query
from app.db.repositories.errors import RepositoryError
from app.db.repositories.postgres_base import DESCENDING
from app.db.repositories.postgres_cached_base import CachedPostgresRepository
from app.db.tables import metadata
from app.db.tables.identity import (
    UserHilToolOverrideRow,
    UserNurtureEventRow,
    UserOnboardingRow,
    UserOnboardingStepRow,
    UserPlatformLinkRow,
    UserRow,
    UserStandingPermissionRow,
)
from app.db.unit_of_work import unit_of_work
from app.models.first_steps_models import FirstStepsState
from app.models.hil_models import HILPreferences, StandingPermission
from app.models.nurture_models import NurtureHistoryEntry, NurtureState
from app.models.onboarding_models import (
    PersistedTriageSummary,
    SocialProfile,
    WritingStyleExampleBlocks,
)
from app.models.quiet_hours_models import QuietHours
from app.models.user_activity_models import UserActivityDates, UserActivityRow, status_window
from app.models.user_models import (
    BioStatus,
    NamedEmailRow,
    OnboardingPhase,
    OnboardingPreferences,
    OnboardingSubdocument,
    PersonalizationBundle,
    PlatformLinkRecord,
    StartingJobs,
    UserDocument,
    UserHours,
    UserUpdate,
)
from app.utils.email_utils import canonical_email
from shared.py.analytics.catalog.onboarding import OnboardingStep
from shared.py.ids import object_id_floor

_ONBOARDING = "onboarding"
_CASCADE = "CASCADE"
_ONBOARDING_STEPS = "onboarding_steps"
_PLATFORM_LINKS = "platform_links"
_HIL_TOOL_OVERRIDES = "hil_tool_overrides"
_STANDING_PERMISSIONS = "standing_permissions"
_NURTURE_HISTORY = "nurture_history"
_STANDING_PERMISSION_REACH = "user_standing_permissions_reach_key"
#: Onboarding columns that are not OnboardingSubdocument fields of the same name.
_ONBOARDING_KEYS_ONLY = ("user_id", "updated_at")
_PREFERENCE_FIELDS = tuple(OnboardingPreferences.model_fields)
_USER_COLUMNS = inspect(UserRow).columns
#: The enclosing statement's users.id, named outright: a child subquery in an INSERT's or
#: UPDATE's RETURNING list is not auto-correlated, and would otherwise join users itself.
_OUTER_USER_ID: ColumnClause[str] = literal_column(f"{UserRow.__tablename__}.id", Text)
_ONBOARDING_COLUMNS = inspect(UserOnboardingRow).columns
_LINK_COLUMNS = inspect(UserPlatformLinkRow).columns
_PERMISSION_COLUMNS = inspect(UserStandingPermissionRow).columns
_NURTURE_COLUMNS = inspect(UserNurtureEventRow).columns
#: The users columns quiet_hours and first_steps are composed from.
_COMPOSED_USER_COLUMNS = (
    "quiet_hours_enabled",
    "quiet_hours_start_hour",
    "quiet_hours_end_hour",
    "first_steps_collapsed",
    "first_steps_collapsed_at",
    "hil_mode",
    "hil_never_auto_tools",
)
#: A new onboarding row's NOT NULL columns, from the model's own defaults.
_ONBOARDING_DEFAULTS = OnboardingSubdocument()


def _json_object(columns: Iterable[Column[object]]) -> ColumnElement[object]:
    pairs: list[object] = []
    for column in columns:
        pairs.extend((literal(column.key), column))
    return func.jsonb_build_object(*pairs)


def _onboarding_subquery() -> ColumnElement[object]:
    columns = [column for column in _ONBOARDING_COLUMNS if column.key not in _ONBOARDING_KEYS_ONLY]
    return (
        select(_json_object(columns))
        .where(UserOnboardingRow.user_id == _OUTER_USER_ID)
        .scalar_subquery()
        .label(_ONBOARDING)
    )


def _steps_subquery() -> ColumnElement[object]:
    return (
        select(func.jsonb_object_agg(UserOnboardingStepRow.step, UserOnboardingStepRow.reached_at))
        .where(UserOnboardingStepRow.user_id == _OUTER_USER_ID)
        .scalar_subquery()
        .label(_ONBOARDING_STEPS)
    )


def _links_subquery() -> ColumnElement[object]:
    columns = [
        _LINK_COLUMNS[name]
        for name in ("platform", "platform_user_id", "username", "display_name", "connected_at")
    ]
    return (
        select(func.jsonb_agg(_json_object(columns)))
        .where(UserPlatformLinkRow.user_id == _OUTER_USER_ID)
        .scalar_subquery()
        .label(_PLATFORM_LINKS)
    )


def _tool_overrides_subquery() -> ColumnElement[object]:
    return (
        select(func.jsonb_object_agg(UserHilToolOverrideRow.tool_name, UserHilToolOverrideRow.ask))
        .where(UserHilToolOverrideRow.user_id == _OUTER_USER_ID)
        .scalar_subquery()
        .label(_HIL_TOOL_OVERRIDES)
    )


def _standing_permissions_subquery() -> ColumnElement[object]:
    columns = [_PERMISSION_COLUMNS[name] for name in StandingPermission.model_fields]
    return (
        select(
            func.jsonb_agg(
                aggregate_order_by(
                    _json_object(columns),
                    UserStandingPermissionRow.granted_at,
                    UserStandingPermissionRow.id,
                ),
            )
        )
        .where(UserStandingPermissionRow.user_id == _OUTER_USER_ID)
        .scalar_subquery()
        .label(_STANDING_PERMISSIONS)
    )


def _nurture_history_subquery() -> ColumnElement[object]:
    columns = [_NURTURE_COLUMNS[name] for name in ("step", "at", "status")]
    return (
        select(func.jsonb_agg(aggregate_order_by(_json_object(columns), UserNurtureEventRow.id)))
        .where(UserNurtureEventRow.user_id == _OUTER_USER_ID)
        .scalar_subquery()
        .label(_NURTURE_HISTORY)
    )


def _hil_preferences(row: RowMapping) -> HILPreferences | None:
    """Compose the preferences from the users columns and the override and permission rows; None when the user set none."""
    mode = row[_USER_COLUMNS.hil_mode]
    never_auto_tools = row[_USER_COLUMNS.hil_never_auto_tools]
    tool_overrides = row[_HIL_TOOL_OVERRIDES]
    permissions = row[_STANDING_PERMISSIONS]
    if mode is None and not (never_auto_tools or tool_overrides or permissions):
        return None
    stored: dict[str, object] = {
        "never_auto_tools": never_auto_tools,
        "tool_overrides": tool_overrides or {},
        "standing_permissions": permissions or [],
    }
    if mode is not None:
        stored["mode"] = mode
    return HILPreferences.model_validate(stored)


_NURTURE_HISTORY_EVENTS = TypeAdapter(list[NurtureHistoryEntry])


def _nurture_state(history: Sequence[Mapping[str, object]] | None) -> NurtureState | None:
    """Compose the nurture state: a step is completed once it has any recorded outcome."""
    if not history:
        return None
    events = _NURTURE_HISTORY_EVENTS.validate_python(history)
    completed = list(dict.fromkeys(event.step for event in events))
    return NurtureState(completed_steps=completed, history=events)


def _onboarding_document(
    stored: Mapping[str, object], steps: Mapping[str, object] | None
) -> OnboardingSubdocument:
    """Compose the onboarding row (as JSON) and its steps into the onboarding the document carries."""
    fields = dict(stored)
    preferences = {
        name: value for name in _PREFERENCE_FIELDS if (value := fields.pop(name)) is not None
    }
    fingerprint = fields.pop("starting_jobs_fingerprint")
    chips = fields.pop("starting_jobs_chips")
    return OnboardingSubdocument.model_validate(
        {
            **fields,
            "preferences": preferences or None,
            "starting_jobs": (
                None
                if fingerprint is None
                else {"answers_fingerprint": fingerprint, "chips": chips}
            ),
            "steps_reached": dict(steps or {}),
        }
    )


class _StoredLink(BaseModel):
    """One user_platform_links row as the links subquery aggregates it."""

    platform: str
    platform_user_id: str
    username: str | None = None
    display_name: str | None = None
    connected_at: datetime | None = None


_STORED_LINKS = TypeAdapter(list[_StoredLink])


def _link_records(
    stored: Sequence[Mapping[str, object]] | None,
) -> tuple[dict[str, PlatformLinkRecord] | None, dict[str, datetime] | None]:
    if not stored:
        return None, None
    links: dict[str, PlatformLinkRecord] = {}
    connected: dict[str, datetime] = {}
    for link in _STORED_LINKS.validate_python(stored):
        record: PlatformLinkRecord = {"id": link.platform_user_id}
        if link.username is not None:
            record["username"] = link.username
        if link.display_name is not None:
            record["display_name"] = link.display_name
        links[link.platform] = record
        if link.connected_at is not None:
            connected[link.platform] = link.connected_at
    return links, connected or None


def _activity_window(status: ActivityStatus, now: datetime) -> ColumnElement[bool]:
    """Match users whose last-seen instant (last_active_at, else created_at) is in status."""
    after, until = status_window(status, now)

    def within(column: Column[object]) -> ColumnElement[bool]:
        bounds: list[ColumnElement[bool]] = []
        if after is not None:
            bounds.append(column > after)
        if until is not None:
            bounds.append(column <= until)
        return and_(*bounds)

    return or_(
        within(_USER_COLUMNS.last_active_at),
        and_(UserRow.last_active_at.is_(None), within(_USER_COLUMNS.created_at)),
    )


def _jsonb_merge(column: Column[object], patch: Mapping[str, object]) -> ColumnElement[object]:
    """Column's object with patch's keys set over it (a jsonb || merge of a subdocument patch)."""
    base = func.coalesce(column, cast(literal({}, JSONB), JSONB))
    return base.op("||")(cast(literal(dict(patch), JSONB), JSONB))


def _json_fields(model: BaseModel, *, exclude_unset: bool = False) -> dict[str, object]:
    """Dump model as the JSON its column stores."""
    # pragma: no mutate start — the models written here hold only strings and str enums
    return model.model_dump(mode="json", exclude_unset=exclude_unset)
    # pragma: no mutate end


def _now() -> datetime:
    return datetime.now(UTC)  # pragma: no mutate — a naive now() stores as the same instant


class UserRepository(CachedPostgresRepository[UserDocument, UserUpdate]):
    """The users table and its child tables; see the module docstring for the caching contract."""

    table = UserRow
    document_model = UserDocument
    update_model = UserUpdate
    blank_is_null = frozenset(("name", "picture"))
    uses_object_id = True
    cache_policy = CachePolicy(prefix=USER_CACHE_PREFIX)
    composed_fields: ClassVar[frozenset[str]] = frozenset(
        {
            "quiet_hours",
            "first_steps",
            "hil_preferences",
            "nurture",
            _ONBOARDING,
            _PLATFORM_LINKS,
            "platform_links_connected_at",
        }
    )

    # ------------------------------------------------- row <-> document mapping

    def _document_columns(self) -> list[ColumnElement[object]]:
        return [
            *super()._document_columns(),
            *(self._column(name) for name in _COMPOSED_USER_COLUMNS),
            _tool_overrides_subquery(),
            _standing_permissions_subquery(),
            _nurture_history_subquery(),
            _onboarding_subquery(),
            _steps_subquery(),
            _links_subquery(),
        ]

    def _to_model(self, row: RowMapping) -> UserDocument:
        fields: dict[str, object] = {
            name: row[name]
            for name in UserDocument.model_fields
            if name not in self.composed_fields
        }
        if row[_USER_COLUMNS.quiet_hours_enabled] is not None:
            fields["quiet_hours"] = QuietHours(
                enabled=row[_USER_COLUMNS.quiet_hours_enabled],
                start_hour=row[_USER_COLUMNS.quiet_hours_start_hour],
                end_hour=row[_USER_COLUMNS.quiet_hours_end_hour],
            )
        if row[_USER_COLUMNS.first_steps_collapsed] is not None:
            fields["first_steps"] = FirstStepsState(
                collapsed=row[_USER_COLUMNS.first_steps_collapsed],
                collapsed_at=row[_USER_COLUMNS.first_steps_collapsed_at],
            )
        fields["hil_preferences"] = _hil_preferences(row)
        fields["nurture"] = _nurture_state(row[_NURTURE_HISTORY])
        stored_onboarding = row[_ONBOARDING]
        if stored_onboarding is not None:
            fields[_ONBOARDING] = _onboarding_document(stored_onboarding, row[_ONBOARDING_STEPS])
        links, connected_at = _link_records(row[_PLATFORM_LINKS])
        fields[_PLATFORM_LINKS] = links
        fields["platform_links_connected_at"] = connected_at
        return UserDocument.model_validate(fields)

    def _row_values(self, doc: UserDocument) -> dict[str, object]:
        preferences = doc.hil_preferences
        if (
            doc.onboarding is not None
            or doc.platform_links
            or doc.nurture is not None
            or (
                preferences is not None
                and (preferences.tool_overrides or preferences.standing_permissions)
            )
        ):
            raise ValueError(
                "a new user's onboarding, platform links, tool overrides, standing permissions"
                " and nurture history are written by their own methods"
            )
        values = super()._row_values(doc)
        values["hil_mode"] = None if preferences is None else preferences.mode
        values["hil_never_auto_tools"] = [] if preferences is None else preferences.never_auto_tools
        hours = doc.quiet_hours
        values["quiet_hours_enabled"] = None if hours is None else hours.enabled
        values["quiet_hours_start_hour"] = None if hours is None else hours.start_hour
        values["quiet_hours_end_hour"] = None if hours is None else hours.end_hour
        steps = doc.first_steps
        values["first_steps_collapsed"] = None if steps is None else steps.collapsed
        values["first_steps_collapsed_at"] = None if steps is None else steps.collapsed_at
        return values

    # ------------------------------------------------- write primitives

    async def _set(
        self, user_id: str, values: Mapping[str, object], *guards: ColumnElement[bool]
    ) -> UserDocument | None:
        """UPDATE the users columns in values where guards hold; None when no user qualified."""
        statement = (
            sql_update(UserRow)
            .where(UserRow.id == user_id, *guards)
            .values(dict(values))
            .returning(*self._document_columns())
        )
        async with unit_of_work():
            stored = await self._one(statement)
            if stored is not None:
                await self._after_write([stored], [])
        return stored

    async def _refresh(self, user_id: str) -> UserDocument | None:
        """Read the user as this unit left it and refresh its cache on commit: a child write's tail."""
        stored = await self._fetch(user_id)
        if stored is not None:
            await self._after_write([stored], [])
        return stored

    async def _lock_user(self, user_id: str) -> None:
        """Lock the user's row for this unit, so child writes take turns and each caches the whole user."""
        # pragma: no mutate start — the row lock is the point; the selected column is not read
        await self._scalars(select(UserRow.id).where(UserRow.id == user_id).with_for_update())
        # pragma: no mutate end

    async def _ensure_onboarding(self, user_id: str) -> bool:
        """Create the user's onboarding row unless it exists; False when there is no such user."""
        ensure = (
            pg_insert(UserOnboardingRow)
            .from_select(
                ["user_id", "overlay_color", "overlay_opacity"],
                select(
                    UserRow.id,
                    literal(_ONBOARDING_DEFAULTS.overlay_color),
                    literal(_ONBOARDING_DEFAULTS.overlay_opacity),
                ).where(UserRow.id == user_id),
            )
            .on_conflict_do_nothing()
        )
        await self._rowcount(ensure)
        # pragma: no mutate start — only whether a row exists is read, not its column
        held = select(UserOnboardingRow.user_id).where(UserOnboardingRow.user_id == user_id)
        # pragma: no mutate end
        return bool(await self._scalars(held))

    async def _write_onboarding(
        self, user_id: str, values: Mapping[str, object], *guards: ColumnElement[bool]
    ) -> UserDocument | None:
        """Set onboarding columns, creating the row on first write; None when no user or a guard refused."""
        update = (
            sql_update(UserOnboardingRow)
            .where(UserOnboardingRow.user_id == user_id, *guards)
            .values(dict(values))
        )
        async with unit_of_work():
            if not await self._ensure_onboarding(user_id) or not await self._rowcount(update):
                return None
            return await self._refresh(user_id)

    async def get_or_create_by_email(self, doc: UserDocument) -> tuple[UserDocument, bool]:
        """Insert doc unless its email already has a user; return that user and whether this call created it.

        The email's unique index arbitrates, so of two sign-ups racing on one address exactly
        one is told it created the user.
        """
        # The target keeps an id clash an error; no test can mint one.
        claim = (
            self._insert_statement(doc)
            .on_conflict_do_nothing(index_elements=[UserRow.email])  # pragma: no mutate
            .returning(*self._document_columns())
        )
        async with unit_of_work():
            created = await self._one(claim)
            if created is not None:
                await self._after_write([created], [])
                return created, True
            existing = await self._find_one(UserRow.email == canonical_email(doc.email))
        if existing is None:
            raise RepositoryError(f"user {doc.email!r} conflicted on insert but cannot be read")
        return existing, False

    # ---------------------------------------------------------------- reads

    @cached_query(UserDocument)
    async def get_by_email(self, email: str) -> UserDocument | None:
        """Return a user by email: the authentication hot path."""
        return await self._find_one(UserRow.email == canonical_email(email))

    async def find_by_ids(self, user_ids: Collection[str]) -> list[UserDocument]:
        """Return the users whose id is in user_ids; an unknown or malformed id matches no one."""
        return await self._find(UserRow.id.in_(list(user_ids)))

    async def get_by_platform_id(self, platform: str, platform_user_id: str) -> UserDocument | None:
        """Return the user linked to platform_user_id on platform."""
        linked = select(UserPlatformLinkRow.user_id).where(
            UserPlatformLinkRow.platform == platform,
            UserPlatformLinkRow.platform_user_id == platform_user_id,
        )
        return await self._find_one(UserRow.id.in_(linked))

    async def list_all_ids(self) -> list[str]:
        """Return every user id: the bulk workspace-provisioning scan, reading no user whole."""
        return [str(user_id) for user_id in await self._scalars(select(UserRow.id))]

    async def count_rows_deleted_with(self, user_id: str) -> dict[str, int]:
        """Count, per table, the users row and every row whose foreign key cascades from it.

        The account-erasure inventory: what DELETE FROM users removes, read from the schema's
        own foreign keys, so a table added later is counted without being listed here.
        """
        counts = {UserRow.__tablename__: await self._count(UserRow.id == user_id)}
        for table in metadata.sorted_tables:
            for key in table.foreign_keys:
                if key.column is UserRow.__table__.c.id and key.ondelete == _CASCADE:
                    counted = await self._scalars(
                        select(func.count()).select_from(table).where(key.parent == user_id)
                    )
                    counts[table.name] = counts.get(table.name, 0) + int(
                        str(counted[0])
                    )  # pragma: no mutate — no table has two cascading keys to users yet
        return counts

    async def get_hours(self, user_id: str) -> UserHours | None:
        """Read only the user's timezone and quiet hours, as a migration may: never the whole user."""
        rows = await self._rows(
            select(
                UserRow.timezone,
                UserRow.quiet_hours_enabled,
                UserRow.quiet_hours_start_hour,
                UserRow.quiet_hours_end_hour,
            ).where(UserRow.id == user_id)
        )
        if not rows:
            return None
        row = rows[0]
        hours = (
            None
            if row[_USER_COLUMNS.quiet_hours_enabled] is None
            else QuietHours(
                enabled=row[_USER_COLUMNS.quiet_hours_enabled],
                start_hour=row[_USER_COLUMNS.quiet_hours_start_hour],
                end_hour=row[_USER_COLUMNS.quiet_hours_end_hour],
            )
        )
        return UserHours(timezone=row[_USER_COLUMNS.timezone], quiet_hours=hours)

    async def find_named_with_email(self) -> list[NamedEmailRow]:
        """Return every user holding a name, with their email: the derived-name cleanup scan."""
        rows = await self._rows(
            select(UserRow.id, UserRow.name, UserRow.email).where(UserRow.name.is_not(None))
        )
        return [NamedEmailRow.model_validate(dict(row)) for row in rows]

    async def count_created_before(self, created_at: datetime) -> int:
        """Return the number of users created before created_at: the holo-card rank."""
        return await self._count(UserRow.created_at < created_at)

    # ------------------------------------------------------------ worker scans

    async def find_stuck_personalization(
        self, cutoff: datetime, *, limit: int = 50
    ) -> list[UserDocument]:
        """Users stuck at personalization-pending whose onboarding has not changed since cutoff."""
        stuck = select(UserOnboardingRow.user_id).where(
            UserOnboardingRow.phase == OnboardingPhase.PERSONALIZATION_PENDING.value,
            UserOnboardingRow.updated_at < cutoff,
        )
        return await self._find(
            UserRow.id.in_(stuck),
            sort=[("id", 1)],  # pragma: no mutate
            limit=limit,
        )

    def _status_where(
        self, status: ActivityStatus, among: Collection[str] | None
    ) -> list[ColumnElement[bool]]:
        where = [_activity_window(status, _now())]
        if among is not None:
            where.append(UserRow.id.in_(list(among)))
        return where

    async def find_by_activity_status(
        self, status: ActivityStatus, *, among: Collection[str] | None = None
    ) -> list[UserDocument]:
        """Users in status now, as whole documents; a sweep needing only ids reads find_activity_rows."""
        return await self._find(*self._status_where(status, among))

    async def find_activity_rows(
        self, status: ActivityStatus, *, among: Collection[str] | None = None
    ) -> list[UserActivityRow]:
        """Users in status now, as their id and last-seen instant only."""
        rows = await self._rows(
            select(UserRow.id, UserRow.last_active_at).where(*self._status_where(status, among))
        )
        return [UserActivityRow.model_validate(dict(row)) for row in rows]

    async def find_nurture_candidates(
        self, created_since: datetime, *, limit: int, after: str | None = None
    ) -> list[UserDocument]:
        """One page, in id order after after, of recent signups who have not turned email off: the nurture cohort.

        Send eligibility (timezone hour, frequency caps, step windows) is decided per user per
        run, not by this query.
        """
        email_off = UserRow.notification_channel_prefs.contains(
            {NotificationChannel.EMAIL.value: False}
        )
        return await self._find(
            UserRow.created_at >= created_since,
            or_(UserRow.notification_channel_prefs.is_(None), not_(email_off)),
            *(() if after is None else (UserRow.id > after,)),
            sort=[("id", 1)],  # pragma: no mutate — any non-descending direction sorts ascending
            limit=limit,
        )

    async def find_undelivered_signup_ids(
        self, created_since: datetime, *, limit: int
    ) -> list[str]:
        """Ids of recent signups still missing at least one delivery stamp.

        created_since is load-bearing: every account that predates the stamps is missing both,
        so an unbounded window would hand the entire user base to the recovery sweep.
        """
        statement = (
            select(UserRow.id)
            .where(
                UserRow.created_at >= created_since,
                or_(*(self._column(delivery.value).is_(None) for delivery in SignupDelivery)),
            )
            .order_by(*self._order_by([("created_at", DESCENDING)]))
            .limit(limit)
        )
        return [str(user_id) for user_id in await self._scalars(statement)]

    def _backfill_where(self, eligible_before: datetime) -> list[ColumnElement[bool]]:
        # An id is ordered by its creation second, so the launch cutoff is an id bound.
        return [
            _activity_window(ActivityStatus.ACTIVE, _now()),
            UserRow.id < object_id_floor(eligible_before),
            UserRow.memory_backfilled.is_(None),
        ]

    async def count_backfill_candidates(self, eligible_before: datetime) -> int:
        """Active, pre-launch users not yet memory-backfilled."""
        return await self._count(*self._backfill_where(eligible_before))

    async def find_backfill_candidate_ids(
        self, eligible_before: datetime, *, limit: int
    ) -> list[str]:
        """Ids of the next batch of backfill candidates, most recently active first."""
        statement: Select[tuple[str]] = (
            select(UserRow.id)
            .where(*self._backfill_where(eligible_before))
            .order_by(*self._order_by([("last_active_at", DESCENDING)]))
            .limit(limit)
        )
        return [str(user_id) for user_id in await self._scalars(statement)]

    async def list_platform_user_ids(
        self, platform: str, *, limit: int, after: str | None = None
    ) -> list[str]:
        """One page of the external ids linked to platform, in id order after after (the first page when None)."""
        statement = (
            select(UserPlatformLinkRow.platform_user_id)
            .where(
                UserPlatformLinkRow.platform == platform,
                *(() if after is None else (UserPlatformLinkRow.platform_user_id > after,)),
            )
            .order_by(UserPlatformLinkRow.platform_user_id)
            .limit(limit)
        )
        return [str(platform_user_id) for platform_user_id in await self._scalars(statement)]

    # ------------------------------------------------------- activity

    async def get_activity_dates(self, user_id: str) -> UserActivityDates | None:
        """Read the user's activity dates from Postgres, never the cache.

        set_last_active skips the cache, so a cached user can carry a last_active_at that is
        days old.
        """
        rows = await self._rows(
            select(UserRow.last_active_at, UserRow.created_at).where(UserRow.id == user_id)
        )
        return UserActivityDates.model_validate(dict(rows[0])) if rows else None

    async def set_last_active(self, user_id: str, at: datetime) -> None:
        """Write last_active_at past the cache: it moves on every active minute.

        Bumping the generation that often would invalidate every user's cache, and nothing
        reads activity off a cached user (see get_activity_dates).
        """
        await self._rowcount(
            sql_update(UserRow).where(UserRow.id == user_id).values(last_active_at=at)
        )

    # ------------------------------------------------------- onboarding writes

    async def complete_onboarding(
        self,
        user_id: str,
        *,
        phase: OnboardingPhase,
        bio_status: BioStatus,
        preferences: OnboardingPreferences,
        completed_at: datetime | None = None,
    ) -> UserDocument | None:
        """Mark onboarding complete, gated on it not being complete yet; None when the gate misses.

        Only the preferences the caller set are written, so one the wizard stored earlier (the
        browser language) survives completion.
        """
        return await self._write_onboarding(
            user_id,
            {
                "completed": True,
                "completed_at": completed_at or _now(),
                "phase": phase.value,
                "bio_status": bio_status.value,
                **_json_fields(preferences, exclude_unset=True),
            },
            UserOnboardingRow.completed.is_not(True),
        )

    async def update_onboarding_preferences(
        self, user_id: str, preferences: OnboardingPreferences
    ) -> UserDocument | None:
        """PATCH the onboarding preferences field by field, so one settings surface can't clobber another."""
        values = _json_fields(preferences, exclude_unset=True)
        if not values:
            return await self.get(user_id)
        return await self._write_onboarding(user_id, values)

    async def set_starting_jobs(self, user_id: str, jobs: StartingJobs) -> None:
        """Store the jobs drafted for the welcome thread and the paywall preview."""
        await self._write_onboarding(
            user_id,
            {
                "starting_jobs_fingerprint": jobs.answers_fingerprint,
                "starting_jobs_chips": jobs.chips,
            },
        )

    async def set_first_conversation_id(
        self, user_id: str, conversation_id: str
    ) -> UserDocument | None:
        """Record the seeded "Getting started" conversation on the user's onboarding.

        Its own field, not the legacy first_message_conversation_id: a user who ran the
        pre-relocation flow and onboards again carries both.
        """
        return await self._write_onboarding(
            user_id, {"getting_started_conversation_id": conversation_id}
        )

    async def reset_onboarding(self, user_id: str) -> None:
        """Wipe the user's onboarding and its reached steps."""
        async with unit_of_work():
            await self._rowcount(
                delete(UserOnboardingRow).where(UserOnboardingRow.user_id == user_id)
            )
            await self._refresh(user_id)

    # ---------------------------------------------------- intelligence writes

    async def record_onboarding_step(
        self, user_id: str, step: OnboardingStep, reached_at: datetime
    ) -> bool:
        """Stamp the first time this onboarding run reached step; False when it was already stamped."""
        insert_step = (
            pg_insert(UserOnboardingStepRow)
            .values(user_id=user_id, step=step.value, reached_at=reached_at)
            .on_conflict_do_nothing()
        )
        async with unit_of_work():
            if not await self._ensure_onboarding(user_id) or not await self._rowcount(insert_step):
                return False
            await self._refresh(user_id)
        return True

    async def mark_gmail_personalization_done(
        self, user_id: str, *, conversation_id: str | None = None
    ) -> None:
        """Stamp the Gmail personalization pipeline as run for this user.

        The marker is what makes a later Gmail reconnect a no-op. The seeded holo-card
        conversation id rides along so reset_onboarding can tear it down with the rest.
        """
        values: dict[str, object] = {"gmail_personalization_at": _now()}
        if conversation_id is not None:
            values["holo_conversation_id"] = conversation_id
        await self._write_onboarding(user_id, values)

    async def set_social_profiles_if_unset(
        self, user_id: str, profiles: list[SocialProfile]
    ) -> None:
        """Persist social profiles only if none are stored yet (idempotent first write)."""
        await self._write_onboarding(
            user_id,
            {"social_profiles": [_json_fields(profile) for profile in profiles]},
            func.jsonb_array_length(UserOnboardingRow.social_profiles) == 0,
        )

    async def set_writing_style_and_triage(
        self,
        user_id: str,
        *,
        writing_style_summary: str | None = None,
        writing_style_example: WritingStyleExampleBlocks | None = None,
        triage_summary: PersistedTriageSummary | None = None,
    ) -> None:
        """Persist any provided writing-style and triage summaries on the user's onboarding."""
        style: dict[str, object] = {}
        if writing_style_summary is not None:
            style["summary"] = writing_style_summary
        if writing_style_example is not None:
            style["example"] = writing_style_example.model_dump(mode="json")
        values: dict[str, object] = {}
        if style:
            values["writing_style"] = _jsonb_merge(_ONBOARDING_COLUMNS.writing_style, style)
        if triage_summary is not None:
            values["triage_summary"] = triage_summary.model_dump(mode="json")
        if values:
            await self._write_onboarding(user_id, values)

    async def set_bio_status(self, user_id: str, bio_status: BioStatus) -> None:
        """Update the onboarding bio-generation status (back to processing on a Gmail reconnect)."""
        await self._write_onboarding(user_id, {"bio_status": bio_status.value})

    async def set_writing_style_user_summary(self, user_id: str, summary: str) -> None:
        """Persist a user-edited writing-style summary as the canonical style."""
        await self._write_onboarding(
            user_id,
            {
                "writing_style": _jsonb_merge(
                    _ONBOARDING_COLUMNS.writing_style, {"user_edited_summary": summary}
                )
            },
        )

    async def set_social_profiles(self, user_id: str, profiles: Iterable[SocialProfile]) -> None:
        """Overwrite the stored social profiles (the user-confirmed selection)."""
        await self._write_onboarding(
            user_id,
            {"social_profiles": [_json_fields(profile) for profile in profiles]},
        )

    async def save_personalization(self, user_id: str, bundle: PersonalizationBundle) -> None:
        """Persist the generated personalization bundle and advance the phase to personalization-complete."""
        await self._write_onboarding(
            user_id,
            {
                **_json_fields(bundle),
                "phase": OnboardingPhase.PERSONALIZATION_COMPLETE.value,
            },
        )

    async def set_holo_card_colors(
        self, user_id: str, overlay_color: str, overlay_opacity: int
    ) -> bool:
        """Set the holo-card overlay color and opacity; returns whether the user existed."""
        written = await self._write_onboarding(
            user_id, {"overlay_color": overlay_color, "overlay_opacity": overlay_opacity}
        )
        return written is not None

    # ---------------------------------------------------------- HIL preferences

    async def set_hil_preference_fields(
        self,
        user_id: str,
        *,
        mode: str | None = None,
        tool_overrides: dict[str, bool] | None = None,
        never_auto_tools: list[str] | None = None,
    ) -> None:
        """Set the provided hil_preferences parts, leaving the rest alone; tool_overrides replaces them all."""
        columns: dict[str, object] = {}
        if mode is not None:
            columns["hil_mode"] = mode
        if never_auto_tools is not None:
            columns["hil_never_auto_tools"] = never_auto_tools
        async with unit_of_work():
            await self._lock_user(user_id)
            if columns:
                await self._set(user_id, columns)
            if tool_overrides is not None:
                await self._replace_tool_overrides(user_id, tool_overrides)
                await self._refresh(user_id)

    async def _replace_tool_overrides(self, user_id: str, overrides: Mapping[str, bool]) -> None:
        """Make overrides the user's whole set: drop the rest, upsert these."""
        # pragma: no mutate start — deleting the kept rows too, then upserting them, ends the same
        await self._rowcount(
            delete(UserHilToolOverrideRow).where(
                UserHilToolOverrideRow.user_id == user_id,
                UserHilToolOverrideRow.tool_name.not_in(list(overrides)),
            )
        )
        # pragma: no mutate end
        for tool_name, ask in overrides.items():
            await self._upsert_tool_override(user_id, tool_name, ask)

    async def _upsert_tool_override(self, user_id: str, tool_name: str, ask: bool) -> None:
        override = pg_insert(UserHilToolOverrideRow).from_select(
            ["user_id", "tool_name", "ask"],
            select(UserRow.id, literal(tool_name), literal(ask)).where(UserRow.id == user_id),
        )
        await self._rowcount(
            override.on_conflict_do_update(
                index_elements=[UserHilToolOverrideRow.user_id, UserHilToolOverrideRow.tool_name],
                set_={"ask": override.excluded.ask},
            )
        )

    async def add_standing_permission(
        self, user_id: str, permission: StandingPermission
    ) -> StandingPermission:
        """Add one standing permission, or give the one with the same reach these newest words; return it.

        The judge matches calls on the grant's words, so the newest wording is kept. The reach
        is unique per user, so two identical grants in one turn leave one permission.
        """
        grant = pg_insert(UserStandingPermissionRow).from_select(
            ["user_id", "id", "scope", "todo_id", "integration", "tool", "grant", "granted_at"],
            select(
                UserRow.id,
                literal(permission.id),
                literal(permission.scope.value),
                literal(permission.todo_id),
                literal(permission.integration),
                literal(permission.tool),
                literal(permission.grant),
                literal(permission.granted_at),
            ).where(UserRow.id == user_id),
        )
        statement = grant.on_conflict_do_update(
            constraint=_STANDING_PERMISSION_REACH, set_={"grant": grant.excluded.grant}
        ).returning(*(_PERMISSION_COLUMNS[name] for name in StandingPermission.model_fields))
        async with unit_of_work():
            await self._lock_user(user_id)
            rows = await self._rows(statement)
            if not rows:
                raise LookupError(f"no user {user_id} to hold a standing permission")
            await self._refresh(user_id)
        return StandingPermission.model_validate(dict(rows[0]))

    async def remove_standing_permission(
        self, user_id: str, permission_id: str
    ) -> StandingPermission | None:
        """Remove the standing permission with this id; return it, or None when the user has none."""
        revoke = (
            delete(UserStandingPermissionRow)
            .where(
                UserStandingPermissionRow.user_id == user_id,
                UserStandingPermissionRow.id == permission_id,
            )
            .returning(*(_PERMISSION_COLUMNS[name] for name in StandingPermission.model_fields))
        )
        async with unit_of_work():
            await self._lock_user(user_id)
            rows = await self._rows(revoke)
            if rows:
                await self._refresh(user_id)
        return StandingPermission.model_validate(dict(rows[0])) if rows else None

    async def set_hil_tool_override(self, user_id: str, tool_name: str, ask: bool | None) -> None:
        """Set (ask = True/False) or clear (ask = None) one HIL tool override, touching only its row."""
        async with unit_of_work():
            await self._lock_user(user_id)
            if ask is None:
                await self._rowcount(
                    delete(UserHilToolOverrideRow).where(
                        UserHilToolOverrideRow.user_id == user_id,
                        UserHilToolOverrideRow.tool_name == tool_name,
                    )
                )
            else:
                await self._upsert_tool_override(user_id, tool_name, ask)
            await self._refresh(user_id)

    # ---------------------------------------------------------- settings writes

    async def set_quiet_hours(self, user_id: str, hours: QuietHours) -> UserDocument | None:
        """Store the user's quiet hours; None when there is no such user."""
        return await self._set(
            user_id,
            {
                "quiet_hours_enabled": hours.enabled,
                "quiet_hours_start_hour": hours.start_hour,
                "quiet_hours_end_hour": hours.end_hour,
            },
        )

    async def set_chat_channel_priority(self, user_id: str, priority: list[str]) -> None:
        """Store the order a proactive message picks its ONE chat platform from."""
        await self._set(user_id, {"chat_channel_priority": priority})

    async def clear_name_if_unchanged(self, user_id: str, name: str) -> bool:
        """Clear the user's name while it still equals name; False when it changed or the user is gone."""
        return await self._set(user_id, {"name": None}, UserRow.name == name) is not None

    async def set_channel_preferences(self, user_id: str, preferences: Mapping[str, bool]) -> None:
        """Set the given notification channel flags; unlisted channels are left untouched."""
        unknown = sorted(set(preferences) - set(DEFAULT_CHANNEL_PREFERENCES))
        if unknown:
            raise ValueError(f"Unknown notification channels: {unknown}")
        if preferences:
            await self._set(
                user_id,
                {
                    "notification_channel_prefs": _jsonb_merge(
                        _USER_COLUMNS.notification_channel_prefs, preferences
                    )
                },
            )

    async def set_feature_flag(self, user_id: str, flag: FeatureFlag, enabled: bool) -> bool:
        """Store the user's choice for one flag, leaving their other choices alone; returns whether the user existed."""
        stored = await self._set(
            user_id,
            {"feature_flags": _jsonb_merge(_USER_COLUMNS.feature_flags, {flag.value: enabled})},
        )
        return stored is not None

    async def set_selected_voice(self, user_id: str, voice_id: str) -> None:
        """Persist the user's selected TTS voice id."""
        await self._set(user_id, {"selected_voice_id": voice_id})

    async def set_starred_voices(self, user_id: str, voice_ids: list[str]) -> None:
        """Replace the user's starred voice id set."""
        await self._set(user_id, {"starred_voice_ids": voice_ids})

    async def set_first_steps_collapsed(self, user_id: str, collapsed: bool) -> bool:
        """Persist the checklist's collapse; returns whether the user existed (for a 404)."""
        stored = await self._set(
            user_id,
            {
                "first_steps_collapsed": collapsed,
                "first_steps_collapsed_at": _now() if collapsed else None,
            },
        )
        return stored is not None

    # ---------------------------------------------------- lifecycle-job markers

    async def record_inactive_email(self, user_id: str, count: int) -> None:
        """Stamp the inactivity-email send: the send time and the episode counter.

        count is set (not incremented) so the counter restarts at 1 for a new inactivity
        episode.
        """
        await self._set(
            user_id, {"last_inactive_email_sent": _now(), "inactive_email_count": count}
        )

    async def record_nurture_step(
        self, user_id: str, step_key: str, *, at: datetime, status: str
    ) -> None:
        """Record one nurture-step outcome in the history the caps read; the step is then completed for good."""
        event = pg_insert(UserNurtureEventRow).from_select(
            ["user_id", "step", "at", "status"],
            select(UserRow.id, literal(step_key), literal(at), literal(status)).where(
                UserRow.id == user_id
            ),
        )
        async with unit_of_work():
            await self._lock_user(user_id)
            await self._rowcount(event)
            await self._refresh(user_id)

    async def claim_limit_email_slot(self, user_id: str, *, stale_before: datetime) -> bool:
        """Take the weekly limit-email slot; False when it is already taken.

        One conditional UPDATE matches only a user whose marker is missing or older than
        stale_before, so exactly one caller wins.
        """
        claimed = await self._set(
            user_id,
            {"last_limit_email_sent": _now()},
            or_(
                UserRow.last_limit_email_sent.is_(None),
                UserRow.last_limit_email_sent < stale_before,
            ),
        )
        return claimed is not None

    async def release_limit_email_slot(self, user_id: str, previous: datetime | None) -> None:
        """Put the weekly marker back after a claimed send failed, so the week is not burned."""
        await self._set(user_id, {"last_limit_email_sent": previous})

    async def record_activity_tier_promotion(
        self, user_id: str, tier: str, lower_tiers: list[str]
    ) -> UserDocument | None:
        """Persist tier as the user's highest badge, returning the user only on a first-time promotion.

        The guard is monotonic, so downgrades are silent and a re-crossed boundary can't re-fire;
        the guarded update also makes a retried job idempotent.
        """
        return await self._set(
            user_id,
            {"highest_activity_tier": tier, "highest_activity_tier_at": _now()},
            or_(
                UserRow.highest_activity_tier.is_(None),
                UserRow.highest_activity_tier.in_(lower_tiers),
            ),
        )

    async def stamp_signup_deliveries(
        self, user_id: str, deliveries: Iterable[SignupDelivery]
    ) -> bool:
        """Record signup deliveries as settled; False when no such user exists.

        Written on each delivery's own success, once the ESP has accepted it. A False is a
        delivery that landed for a user who has since been deleted.
        """
        now = _now()
        stored = await self._set(user_id, {delivery.value: now for delivery in deliveries})
        return stored is not None

    async def mark_memory_backfilled(self, user_id: str) -> None:
        """Stamp the memory-backfill marker so the daily cron won't re-select the user."""
        await self._set(user_id, {"memory_backfilled": _now()})

    async def mark_email_processing_complete(self, user_id: str, memory_count: int) -> None:
        """Mark the user's Gmail-to-memory processing as complete."""
        await self._set(
            user_id,
            {
                "email_memory_processed_at": _now(),
                "email_memory_count": memory_count,
            },
        )

    async def set_gmail_scan_timestamp(self, user_id: str, timestamp: datetime) -> None:
        """Record the last Gmail scan time so the next scan only fetches newer mail."""
        await self._set(user_id, {"gmail_scanned_at": timestamp})

    # ------------------------------------------------------- platform linking

    async def link_platform(
        self, user_id: str, platform: str, link: PlatformLinkRecord, connected_at: datetime
    ) -> UserDocument | None:
        """Link the user to an external platform account, replacing their earlier link there."""
        replaced = {
            "platform": platform,
            "platform_user_id": link["id"],
            "username": link.get("username"),
            "display_name": link.get("display_name"),
            "connected_at": connected_at,
        }
        statement = (
            pg_insert(UserPlatformLinkRow)
            .from_select(
                ["user_id", *replaced],
                select(UserRow.id, *(literal(value) for value in replaced.values())).where(
                    UserRow.id == user_id
                ),
            )
            .on_conflict_do_update(
                index_elements=[UserPlatformLinkRow.user_id, UserPlatformLinkRow.platform],
                set_=replaced,
            )
        )
        async with unit_of_work():
            await self._rowcount(statement)
            return await self._refresh(user_id)

    async def unlink_platform(self, user_id: str, platform: str) -> UserDocument | None:
        """Remove the user's link to an external platform account."""
        statement = delete(UserPlatformLinkRow).where(
            UserPlatformLinkRow.user_id == user_id, UserPlatformLinkRow.platform == platform
        )
        async with unit_of_work():
            await self._rowcount(statement)
            return await self._refresh(user_id)


user_repository = UserRepository()
