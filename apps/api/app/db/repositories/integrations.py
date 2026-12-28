"""Repository for the integrations table and its integration_tools rows.

Global, addressed by the business key integration_id. An integration is read in one statement:
its columns, the mcp_* and composio_* columns composed back into mcp_config and composio_config,
and its stored tools as an ordered JSON subquery. Every integration id has a row: a custom one is
the integration itself, a platform one (the code catalogue, an instance or user toolkit) is the
identity row register_platform keeps, which every table naming an integration references.

The marketplace reads join the creator's users row, so a listing is one query, and a deleted
creator (created_by NULL, or no such user) reads as creator None.
"""

from collections.abc import Collection, Sequence
from datetime import UTC, datetime
from itertools import batched
from typing import ClassVar, override

from pydantic import BaseModel
from sqlalchemy import (
    ColumnClause,
    ColumnElement,
    Select,
    Text,
    and_,
    delete,
    exists,
    func,
    insert,
    literal,
    literal_column,
    null,
    or_,
    select,
    true,
    tuple_,
    update as sql_update,
)
from sqlalchemy.dialects.postgresql import JSONB, Insert, aggregate_order_by, insert as pg_insert
from sqlalchemy.engine import RowMapping

from app.constants.cache import INTEGRATION_CACHE_PREFIX
from app.constants.connectors import MANAGED_BY_CONNECTOR
from app.constants.db import INTEGRATION_SLUG_LOCK_CLASS, INTEGRATION_TOOLS_LOCK_CLASS
from app.db.repositories.cache import CachePolicy, cached_query
from app.db.repositories.postgres_base import ASCENDING, DESCENDING
from app.db.repositories.postgres_cached_base import CachedPostgresRepository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.tables.identity import UserRow
from app.db.tables.integrations import IntegrationRow, IntegrationToolRow, UserIntegrationRow
from app.db.typed_sql import typed_sql
from app.db.unit_of_work import unit_of_work
from app.helpers.integration_helpers import dedup_server_url_key
from app.helpers.slug_helpers import generate_integration_slug
from app.models.integration_models import (
    CatalogueApp,
    ComposioConfigDoc,
    CreatorInfo,
    Integration,
    IntegrationToolsRecord,
    IntegrationUpdate,
    IntegrationWithCreator,
    StoredIntegrationTool,
    WrittenPage,
)
from app.models.mcp_config import MCPConfig
from app.models.oauth_models import IntegrationContent, OAuthIntegration

# Community browse sort options; "popular" is the default.
_CLONE_COUNT = "clone_count"
_POPULAR_COMMUNITY_SORT: list[tuple[str, int]] = [
    (_CLONE_COUNT, DESCENDING),
    ("published_at", DESCENDING),
]
_COMMUNITY_SORT: dict[str, list[tuple[str, int]]] = {
    "popular": _POPULAR_COMMUNITY_SORT,
    "recent": [("published_at", DESCENDING)],
    "name": [("name", ASCENDING)],
}
_ALL_CATEGORIES = "all"
_SLUG_SUFFIX_LIMIT = 100

_MCP_CONFIG = "mcp_config"
_COMPOSIO_CONFIG = "composio_config"
_TOOLS = "tools"
_MCP_PREFIX = "mcp_"
_MCP_OAUTH_METADATA = "mcp_oauth_metadata"
_COMPOSIO_PREFIX = "composio_"
_Tool = IntegrationToolRow
#: The enclosing statement's integrations.integration_id, named outright: a child subquery in an
#: INSERT's or UPDATE's RETURNING list is not auto-correlated.
_OUTER_INTEGRATION_ID: ColumnClause[str] = literal_column(
    f"{IntegrationRow.__tablename__}.integration_id", Text
)
#: The enclosing statement's integrations.created_by, named outright for the same reason.
_OUTER_CREATED_BY: ColumnClause[str] = literal_column(
    f"{IntegrationRow.__tablename__}.created_by", Text
)
_PLATFORM = "platform"
#: What a platform row copies from its catalogue entry, which stays the owner of every runtime read.
_CATALOGUE_COLUMNS = ("name", "description", "category", "managed_by", "icon_url")
# A statement carries at most 32,767 values; a catalogue row takes nine.
_SYNC_CHUNK = 1000
_CREATOR_ID = "creator_id"
_CREATOR_NAME = "creator_name"
_CREATOR_PICTURE = "creator_picture"


def _prefixed_values(
    model_class: type[BaseModel], prefix: str, value: BaseModel | None
) -> dict[str, object]:
    """Flatten a nested config into its prefixed columns; every column NULL when the config is absent."""
    dumped = {} if value is None else value.model_dump()
    return {f"{prefix}{name}": dumped.get(name) for name in model_class.model_fields}


def _tools_json() -> ColumnElement[object]:
    """Aggregate the grouped or correlated id's stored tools in stored order; [] when it has none."""
    tool = func.jsonb_build_object("name", _Tool.name, "description", _Tool.description)
    ordered = aggregate_order_by(tool, _Tool.position)
    return typed_sql(func.coalesce(func.jsonb_agg(ordered), literal([], JSONB)))


def _tools_subquery() -> ColumnElement[object]:
    return typed_sql(
        select(_tools_json())
        .where(_Tool.integration_id == _OUTER_INTEGRATION_ID)
        .scalar_subquery()
        .label(_TOOLS)
    )


def _clone_count() -> ColumnElement[int]:
    """Count the integration's holders other than its creator: the users who cloned it."""
    return typed_sql(
        select(func.count())
        .select_from(UserIntegrationRow)
        .where(
            UserIntegrationRow.integration_id == _OUTER_INTEGRATION_ID,
            UserIntegrationRow.user_id.is_distinct_from(_OUTER_CREATED_BY),
        )
        .scalar_subquery()
        .label(_CLONE_COUNT)
    )


def _in_category(category: str | None) -> tuple[ColumnElement[bool], ...]:
    if not category or category == _ALL_CATEGORIES:
        return ()
    return (IntegrationRow.category == category,)


class IntegrationsRepository(CachedPostgresRepository[Integration, IntegrationUpdate]):
    table = IntegrationRow
    document_model = Integration
    update_model = IntegrationUpdate
    uses_object_id = True
    identity_field = "integration_id"
    # Resolved on every custom-MCP tool lookup; every write here goes through the base.
    cache_policy = CachePolicy(prefix=INTEGRATION_CACHE_PREFIX)
    composed_fields: ClassVar[frozenset[str]] = frozenset({_MCP_CONFIG, _COMPOSIO_CONFIG, _TOOLS})

    # ------------------------------------------------- row <-> document mapping

    @override
    def _document_columns(self) -> list[ColumnElement[object]]:
        return [
            *super()._document_columns(),
            *(self._column(f"{_MCP_PREFIX}{name}") for name in MCPConfig.model_fields),
            *(self._column(f"{_COMPOSIO_PREFIX}{name}") for name in ComposioConfigDoc.model_fields),
            _tools_subquery(),
        ]

    @override
    def _order_by(self, sort: Sequence[tuple[str, int]]) -> list[ColumnElement[object]]:
        """Order as the base does, with clone_count ordering by its counted value."""
        ordered: list[ColumnElement[object]] = []
        for field, direction in sort:
            if field == _CLONE_COUNT:
                ordered.append(
                    literal_column(_CLONE_COUNT).desc()
                    if direction == DESCENDING
                    else literal_column(_CLONE_COUNT).asc()
                )
            else:
                ordered.extend(super()._order_by([(field, direction)]))
        return ordered

    @override
    def _to_model(self, row: RowMapping) -> Integration:
        fields: dict[str, object] = {
            name: row[self._column(name)]
            for name in Integration.model_fields
            if name not in self.composed_fields
        }
        if row[self._column("mcp_server_url")] is not None:
            fields[_MCP_CONFIG] = {
                name: row[self._column(f"{_MCP_PREFIX}{name}")] for name in MCPConfig.model_fields
            }
        if row[self._column("composio_auth_config_id")] is not None:
            fields[_COMPOSIO_CONFIG] = {
                name: row[self._column(f"{_COMPOSIO_PREFIX}{name}")]
                for name in ComposioConfigDoc.model_fields
            }
        fields[_TOOLS] = row[_TOOLS]
        return Integration.model_validate(fields)

    @override
    def _dump(self, model: BaseModel, *, exclude_unset: bool = False) -> dict[str, object]:
        """Add the mcp_* and composio_* columns a document or an update carries as nested configs."""
        values = super()._dump(model, exclude_unset=exclude_unset)
        sets = model.model_fields_set
        if isinstance(model, Integration | IntegrationUpdate) and (
            not exclude_unset or _MCP_CONFIG in sets
        ):
            mcp = _prefixed_values(MCPConfig, _MCP_PREFIX, model.mcp_config)
            if mcp[_MCP_OAUTH_METADATA] is None:
                mcp[_MCP_OAUTH_METADATA] = null()
            values.update(mcp)
        if isinstance(model, Integration):
            values.update(
                _prefixed_values(ComposioConfigDoc, _COMPOSIO_PREFIX, model.composio_config)
            )
        return values

    # ------------------------------------------------- write primitives

    @unit_of_work
    async def register_platform(self, integrations: Sequence[OAuthIntegration]) -> None:
        """Upsert the identity row of each integration defined outside this table; a custom row is never touched."""
        if not integrations:
            return
        upsert = platform_upsert(integrations).returning(*self._document_columns())
        await self._after_write(await self._all(upsert))

    @unit_of_work
    async def sync_platform(self, apps: Sequence[CatalogueApp]) -> int:
        """Write the apps whose row is missing or says something else; return how many were written."""
        written = 0
        for chunk in batched(apps, _SYNC_CHUNK):
            written += await self._rowcount(catalogue_upsert(chunk))
        return written

    async def page_content(self, integration_id: str) -> IntegrationContent | None:
        """Return the page written for a platform app, or None while it has none."""
        stored = await self._scalars(
            select(IntegrationRow.content).where(
                IntegrationRow.integration_id == integration_id, IntegrationRow.source == _PLATFORM
            )
        )
        content = next(iter(stored), None)
        return None if content is None else IntegrationContent.model_validate(content)

    async def written_pages(self) -> list[WrittenPage]:
        """Return every platform app that has a page of its own, by name."""
        rows = await self._rows(
            select(
                IntegrationRow.integration_id,
                IntegrationRow.name,
                IntegrationRow.description,
                IntegrationRow.updated_at,
            )
            .where(IntegrationRow.source == _PLATFORM, IntegrationRow.content.is_not(None))
            .order_by(IntegrationRow.name)
        )
        return [WrittenPage.model_validate(dict(row)) for row in rows]

    @unit_of_work
    @override
    async def create(self, doc: Integration) -> Integration:
        """Insert the integration with its tools in one unit; the tools land first so RETURNING reads them."""
        if doc.tools:
            await self._replace_tools(doc.integration_id, doc.tools)
        return await super().create(doc)

    @unit_of_work
    async def _set(
        self, values: dict[str, object], *where: ColumnElement[bool]
    ) -> Integration | None:
        """UPDATE the columns in values where every clause holds; None when no integration qualified."""
        statement = (
            sql_update(IntegrationRow)
            .where(*where)
            .values(dict(values))
            .returning(*self._document_columns())
        )
        stored = await self._one(statement)
        if stored is not None:
            await self._after_write([stored])
        return stored

    @unit_of_work
    @override
    async def _delete_returning(self, *where: ColumnElement[bool]) -> list[Integration]:
        """Delete the integrations, removing their user records first so that cache sees it; the rest cascade."""
        doomed = await self._distinct(self.identity_field, *where)
        if not doomed:
            return []
        await user_integration_repository.delete_for_integrations(doomed)
        return await super()._delete_returning(self._column(self.identity_field).in_(doomed))

    async def _replace_tools(
        self, integration_id: str, tools: Sequence[StoredIntegrationTool]
    ) -> bool:
        """Make tools the integration's stored list; False when it already was, and nothing was written."""
        # A racing replace waits here for the other's commit, then deletes what it wrote.
        await self._scalars(
            select(
                func.pg_advisory_xact_lock(
                    INTEGRATION_TOOLS_LOCK_CLASS, func.hashtext(integration_id)
                )
            )
        )
        # Every connect reports its server's list, nearly always the one already stored.
        if await self.get_tools(integration_id) == list(tools):
            return False
        await self._rowcount(delete(_Tool).where(_Tool.integration_id == integration_id))
        if tools:
            await self._rowcount(
                insert(_Tool).values(
                    [
                        {
                            "integration_id": integration_id,
                            "position": position,
                            "name": tool.name,
                            "description": tool.description,
                        }
                        for position, tool in enumerate(tools)
                    ]
                )
            )
        return True

    # ------------------------------------------------- reads

    @cached_query(Integration)
    async def find_by_id_prefix_or_name(self, search: str) -> Integration | None:
        """Resolve a partial id or exact name to an integration.

        Matches integration_id by case-insensitive prefix, or name by case-insensitive exact
        match: the caller may hold either a short id or a name.
        """
        return await self._find_one(
            or_(
                IntegrationRow.integration_id.istartswith(search, autoescape=True),
                func.lower(IntegrationRow.name) == search.lower(),
            ),
            _is_custom(),
            sort=[("created_at", ASCENDING)],
        )

    async def get_custom(self, integration_id: str) -> Integration | None:
        """Return a custom-source integration by id (the delete-ownership check reads this)."""
        return await self._find_one(self._identity_is(integration_id), _is_custom())

    async def get_custom_for_user(self, integration_id: str, user_id: str) -> Integration | None:
        """Return a custom integration owned by user_id: the creator-only edit guard."""
        return await self._find_one(
            self._identity_is(integration_id), _is_custom(), IntegrationRow.created_by == user_id
        )

    async def find_custom_by_server_url(
        self, server_url: str, created_by: str
    ) -> Integration | None:
        """Find a user's custom integration at this server URL, normalization-insensitive.

        Matches on the stored dedup key; an unusable URL matches nothing rather than raising.
        """
        key = dedup_server_url_key(server_url)
        if key is None:
            return None
        return await self._find_one(
            _is_custom(),
            IntegrationRow.created_by == created_by,
            IntegrationRow.mcp_server_url_normalized == key,
        )

    async def published_at_server(self, server_url: str, *, except_id: str) -> Integration | None:
        """Return another published integration at this server URL, normalization-insensitive."""
        key = dedup_server_url_key(server_url)
        if key is None:
            return None
        return await self._find_one(
            # leads the index; without it the read scans the table, which only volume_scan sees
            _is_custom(),  # pragma: no mutate
            IntegrationRow.is_public.is_(True),
            IntegrationRow.mcp_server_url_normalized == key,
            IntegrationRow.integration_id != except_id,
        )

    async def find_custom_connector(
        self, created_by: str, provider_domain: str
    ) -> Integration | None:
        """Return the user's own connector for a provider; one exists per creator and domain."""
        return await self._find_one(
            # Only a custom connector holds a spec, so the domain alone names one.
            IntegrationRow.created_by == created_by,
            IntegrationRow.connector_config.op("->>")("provider_domain") == provider_domain,
        )

    async def platform_ids(self) -> list[str]:
        """Every registered platform integration id, whether or not the catalogue still defines it."""
        return await self._distinct(self.identity_field, IntegrationRow.source == _PLATFORM)

    async def delete_platform(self, integration_id: str) -> bool:
        """Delete a platform integration's row; the user records, tools and credentials naming it cascade."""
        return await self._remove(integration_id, IntegrationRow.source == _PLATFORM)

    async def delete_custom(self, integration_id: str, created_by: str) -> bool:
        """Delete a custom integration only if created_by owns it (creator-only)."""
        return await self._remove(
            integration_id, _is_custom(), IntegrationRow.created_by == created_by
        )

    async def retire_custom(self, integration_id: str, created_by: str) -> bool:
        """Detach a creator's custom integration instead of deleting it: private, unpublished, creator gone.

        Its row stays for the users who keep running an approved copy of it, since deleting
        it would cascade their records and credentials away. Creator-only, like delete_custom.
        """
        stored = await self._set(
            {"is_public": False, "published_at": None, "slug": None, "created_by": None},
            self._identity_is(integration_id),
            # A platform row has no creator, so this names a custom one.
            IntegrationRow.created_by == created_by,
        )
        return stored is not None

    async def delete_abandoned(self, integration_id: str) -> bool:
        """Delete a retired connector once nobody has it: its row was kept only for the users running a copy."""
        return await self._remove(
            integration_id,
            _is_custom(),
            IntegrationRow.managed_by == MANAGED_BY_CONNECTOR,
            IntegrationRow.created_by.is_(None),
            IntegrationRow.is_public.is_(False),
            ~exists().where(UserIntegrationRow.integration_id == IntegrationRow.integration_id),
        )

    async def list_public_custom(self, category: str | None = None) -> list[IntegrationWithCreator]:
        """Public custom integrations for the marketplace, newest first, optionally by category."""
        return await self._find_with_creators(
            _is_custom(),
            IntegrationRow.is_public.is_(True),
            *_in_category(category),
            sort=[("created_at", DESCENDING)],
        )

    async def find_by_ids(self, integration_ids: Collection[str]) -> list[Integration]:
        """Read the custom integrations among the given ids, any visibility (workspace hydration)."""
        return await self._find(
            IntegrationRow.integration_id.in_(list(integration_ids)), _is_custom()
        )

    async def get_public(self, integration_id: str) -> Integration | None:
        """Return a published integration by id (the public add-to-workspace read)."""
        return await self._find_one(
            self._identity_is(integration_id), IntegrationRow.is_public.is_(True)
        )

    async def delete_private_of(self, user_id: str) -> int:
        """Delete the custom integrations only their creator has: server addresses and secrets go with the account.

        A public one, or one somebody else added, stays with its creator cleared.
        """
        added_by_others = exists().where(
            UserIntegrationRow.integration_id == IntegrationRow.integration_id,
            UserIntegrationRow.user_id != user_id,
        )
        return await self._delete_where(
            IntegrationRow.created_by == user_id,
            _is_custom(),
            IntegrationRow.is_public.is_(False),
            ~added_by_others,
        )

    async def get_by_creator(self, integration_id: str, created_by: str) -> Integration | None:
        """Return an integration by id constrained to its creator (publish conflict check)."""
        return await self._find_one(
            self._identity_is(integration_id), IntegrationRow.created_by == created_by
        )

    # ---- marketplace reads, each with its creator joined (detail + community) ----

    def _with_creator_select(self) -> Select[tuple[object, ...]]:
        return select(
            *self._document_columns(),
            _clone_count(),
            UserRow.id.label(_CREATOR_ID),
            UserRow.name.label(_CREATOR_NAME),
            UserRow.picture.label(_CREATOR_PICTURE),
        ).select_from(IntegrationRow.__table__.outerjoin(UserRow))

    def _with_creator(self, row: RowMapping) -> IntegrationWithCreator:
        integration = self._to_model(row)
        creator = (
            None
            if row[_CREATOR_ID] is None
            else CreatorInfo(name=row[_CREATOR_NAME], picture=row[_CREATOR_PICTURE])
        )
        return IntegrationWithCreator.model_validate(
            {**dict(integration), "creator": creator, _CLONE_COUNT: row[_CLONE_COUNT]}
        )

    async def _find_with_creators(
        self,
        *where: ColumnElement[bool],
        sort: Sequence[tuple[str, int]] = (),
        offset: int = 0,
        limit: int = 0,
    ) -> list[IntegrationWithCreator]:
        statement = self._with_creator_select().where(*where).order_by(*self._order_by(sort))
        if offset:
            statement = statement.offset(offset)
        if limit:
            statement = statement.limit(limit)
        return [self._with_creator(row) for row in await self._rows(statement)]

    async def get_public_by_slug(self, slug: str) -> IntegrationWithCreator | None:
        """Return a published integration by exact slug, with its creator."""
        found = await self._find_with_creators(
            IntegrationRow.slug == slug, IntegrationRow.is_public == true()
        )
        return found[0] if found else None

    async def get_public_by_id_prefix(self, short_id: str) -> IntegrationWithCreator | None:
        """Return a published integration by integration_id prefix (legacy hash slugs), with its creator."""
        # the limit bounds a public read; a short prefix matches many
        found = await self._find_with_creators(  # pragma: no mutate
            IntegrationRow.integration_id.istartswith(short_id, autoescape=True),
            IntegrationRow.is_public.is_(True),
            sort=[("created_at", ASCENDING)],
            limit=1,
        )
        return found[0] if found else None

    async def community_by_ids(self, integration_ids: list[str]) -> list[IntegrationWithCreator]:
        """Return published integrations among the given ids, with creators (semantic-search hits).

        Caller reorders to match the search ranking.
        """
        return await self._find_with_creators(
            IntegrationRow.integration_id.in_(integration_ids), IntegrationRow.is_public.is_(True)
        )

    @staticmethod
    def _community_search_where(query: str, category: str) -> tuple[ColumnElement[bool], ...]:
        tool_matches = exists().where(
            _Tool.integration_id == IntegrationRow.integration_id,
            or_(
                _Tool.name.icontains(query, autoescape=True),
                _Tool.description.icontains(query, autoescape=True),
            ),
        )
        return (
            IntegrationRow.is_public.is_(True),
            or_(
                IntegrationRow.name.icontains(query, autoescape=True),
                IntegrationRow.description.icontains(query, autoescape=True),
                tool_matches,
            ),
            *_in_category(category),
        )

    async def count_community_search(self, query: str, category: str) -> int:
        return await self._count(*self._community_search_where(query, category))

    async def community_search(
        self, query: str, category: str, *, offset: int, limit: int
    ) -> list[IntegrationWithCreator]:
        """Substring fallback search over published integrations and their tools, popular first."""
        return await self._find_with_creators(
            *self._community_search_where(query, category),
            sort=_POPULAR_COMMUNITY_SORT,
            offset=offset,
            limit=limit,
        )

    @staticmethod
    def _community_browse_where(category: str) -> tuple[ColumnElement[bool], ...]:
        return (
            IntegrationRow.is_public.is_(True),
            IntegrationRow.published_at.is_not(None),
            *_in_category(category),
        )

    async def count_community_browse(self, category: str) -> int:
        return await self._count(*self._community_browse_where(category))

    async def community_browse(
        self, sort: str, category: str, *, offset: int, limit: int
    ) -> list[IntegrationWithCreator]:
        """Browse published integrations by the given sort (popular/recent/name)."""
        return await self._find_with_creators(
            *self._community_browse_where(category),
            sort=_COMMUNITY_SORT.get(sort, _POPULAR_COMMUNITY_SORT),
            offset=offset,
            limit=limit,
        )

    # ---- publish / connection-status writes ----

    async def set_mcp_auth(self, integration_id: str, requires_auth: bool, auth_type: str) -> bool:
        """Sync the stored mcp_config auth flags after server probe discovery.

        Returns whether an integration with an MCP config was updated.
        """
        stored = await self._set(
            {"mcp_requires_auth": requires_auth, "mcp_auth_type": auth_type},
            self._identity_is(integration_id),
            IntegrationRow.mcp_server_url.is_not(None),
        )
        return stored is not None

    async def _free_slug(self, name: str, category: str, integration_id: str) -> str:
        """Return the marketplace slug name and category take, appending -2, -3, ... when another published integration holds it."""
        base_slug = generate_integration_slug(name, category)
        for candidate in (
            base_slug,
            *(f"{base_slug}-{suffix}" for suffix in range(2, _SLUG_SUFFIX_LIMIT + 1)),
        ):
            taken = await self._exists(
                IntegrationRow.slug == candidate,
                IntegrationRow.is_public == true(),
            )
            if not taken:
                return candidate
        return f"{base_slug}-{integration_id[:6]}"

    @unit_of_work
    async def publish(
        self,
        integration_id: str,
        *,
        created_by: str,
        category: str,
        name: str,
        content: IntegrationContent | None,
    ) -> str | None:
        """Publish a creator's unpublished custom integration under a marketplace slug no other holds; return it.

        None when nothing qualified (already public, or not the creator's custom). content is
        written even when None, so a republish never serves copy from an earlier publish. Publishes
        of one name queue on a lock, so two creators never read the same slug as free.
        """
        base_slug = generate_integration_slug(name, category)
        await self._scalars(
            select(
                func.pg_advisory_xact_lock(INTEGRATION_SLUG_LOCK_CLASS, func.hashtext(base_slug))
            )
        )
        slug = await self._free_slug(name, category, integration_id)
        # JSON mode keeps a future date field writable to the JSONB column
        content_json = content.model_dump(mode="json") if content else None  # pragma: no mutate
        stored = await self._set(
            {
                "is_public": True,
                "published_at": datetime.now(UTC),
                "category": category,
                "slug": slug,
                "content": null() if content is None else content_json,
            },
            self._identity_is(integration_id),
            IntegrationRow.created_by == created_by,
            _is_custom(),
            IntegrationRow.is_public.is_(False),
        )
        return None if stored is None else slug

    async def unpublish(self, integration_id: str) -> bool:
        """Take a published integration private. Returns whether it was updated."""
        stored = await self._set(
            {"is_public": False, "published_at": None}, self._identity_is(integration_id)
        )
        return stored is not None

    # ---- stored MCP tool metadata (frontend display), for custom and platform integrations alike ----

    @unit_of_work
    async def store_tools(self, integration_id: str, tools: list[StoredIntegrationTool]) -> bool:
        """Replace an integration's stored tools and refresh its cache; False when they were already these."""
        if not await self._replace_tools(integration_id, tools):
            return False
        stored = await self._fetch(integration_id)
        if stored is not None:
            await self._after_write([stored])
        return True

    @unit_of_work
    async def store_tools_batch(self, items: list[tuple[str, list[StoredIntegrationTool]]]) -> bool:
        """Replace the stored tools of several integrations; False when every list was already stored.

        Ids are locked in sorted order, so two batches over shared ids queue instead of deadlocking.
        """
        changed = False
        for integration_id, tools in sorted(items, key=lambda item: item[0]):
            changed = await self.store_tools(integration_id, tools) or changed
        return changed

    async def get_tools(self, integration_id: str) -> list[StoredIntegrationTool]:
        """Return the stored tools for an integration id, in stored order (empty when none)."""
        rows = await self._rows(
            select(_Tool.name, _Tool.description)
            .where(_Tool.integration_id == integration_id)
            .order_by(_Tool.position)
        )
        return [
            StoredIntegrationTool(
                name=row[_Tool.__table__.c.name], description=row[_Tool.__table__.c.description]
            )
            for row in rows
        ]

    def _tools_records_select(self) -> Select[tuple[str, str, str | None, object]]:
        return (
            select(
                _Tool.integration_id,
                IntegrationRow.name,
                IntegrationRow.icon_url,
                _tools_json().label(_TOOLS),
            )
            .select_from(_Tool.__table__.join(IntegrationRow))
            .group_by(_Tool.integration_id, IntegrationRow.name, IntegrationRow.icon_url)
        )

    async def _tools_records(self, *where: ColumnElement[bool]) -> list[IntegrationToolsRecord]:
        rows = await self._rows(self._tools_records_select().where(*where))
        return [
            IntegrationToolsRecord(
                integration_id=row[_Tool.__table__.c.integration_id],
                name=row[IntegrationRow.__table__.c.name],
                icon_url=row[IntegrationRow.__table__.c.icon_url],
                tools=row[_TOOLS],
            )
            for row in rows
        ]

    async def all_with_tools(self) -> list[IntegrationToolsRecord]:
        """Every integration id that has stored tools, with its name and icon when it has a row."""
        return await self._tools_records()

    async def tools_by_ids(self, integration_ids: Collection[str]) -> list[IntegrationToolsRecord]:
        """Those of integration_ids that have stored tools, shaped like all_with_tools."""
        return await self._tools_records(_Tool.integration_id.in_(list(integration_ids)))


def platform_upsert(integrations: Sequence[OAuthIntegration]) -> Insert:
    """Return the upsert of each integration's platform identity row; a custom row is never touched."""
    rows = [
        {
            "integration_id": integration.id,
            "name": integration.name,
            "description": integration.description,
            "category": integration.category,
            "managed_by": integration.managed_by,
            "icon_url": integration.icon_url,
            "source": _PLATFORM,
            "created_at": func.now(),
        }
        for integration in integrations
    ]
    insert_rows = pg_insert(IntegrationRow).values(rows)
    return insert_rows.on_conflict_do_update(
        index_elements=[IntegrationRow.integration_id],
        set_={column: insert_rows.excluded[column] for column in _CATALOGUE_COLUMNS},
        where=IntegrationRow.source == _PLATFORM,
    )


def catalogue_upsert(apps: Sequence[CatalogueApp]) -> Insert:
    """Return the upsert of each app's row that touches only the rows it would change, and never a custom one."""
    columns = (*_CATALOGUE_COLUMNS, "content")
    insert_rows = pg_insert(IntegrationRow).values(
        [
            {
                **app.model_dump(),
                "content": null() if app.content is None else app.content.model_dump(),
                "source": _PLATFORM,
                "created_at": func.now(),
            }
            for app in apps
        ]
    )
    return insert_rows.on_conflict_do_update(
        index_elements=[IntegrationRow.integration_id],
        set_={column: insert_rows.excluded[column] for column in columns},
        where=and_(
            IntegrationRow.source == _PLATFORM,
            tuple_(*(getattr(IntegrationRow, column) for column in columns)).is_distinct_from(
                tuple_(*(insert_rows.excluded[column] for column in columns))
            ),
        ),
    )


def _is_custom() -> ColumnElement[bool]:
    return IntegrationRow.source == "custom"


integration_repository = IntegrationsRepository()
