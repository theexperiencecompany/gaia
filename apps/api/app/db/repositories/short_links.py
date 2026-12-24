"""Repository for the short_links table.

Short links are capability URLs (heygaia.link/<slug>): the slug alone grants read-only access to
one artifact with no session, so resolution (get_by_slug) is a deliberately global, unscoped
read, the one operation in this user-scoped repository with no user_id in its filter. Finding a
target's live link and revoking are owner-scoped: a target is only unique per owner (a workspace
file is a conversation id and a path), so a link one user mints can never be handed to, or block,
another.

The target is the target_* columns, one key per kind, and the pinned snapshot the snapshot_*
columns, composed back into the document here. A target's deletion clears its key, which reads
as a DeletedTarget. Partial unique indexes hold one live link per owner and target.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import override

from pydantic import BaseModel
from sqlalchemy import ColumnElement, and_, func, inspect, or_, select
from sqlalchemy.engine import RowMapping

from app.db.repositories.postgres_base import DESCENDING, UserScopedPostgresRepository
from app.db.tables.content import RECORD_TARGET_COLUMNS, ShortLinkRow
from app.models.short_link_models import (
    DeletedTarget,
    LinkSnapshot,
    LinkTarget,
    RecordTarget,
    RevokeReason,
    ShortLink,
    ShortLinkTargetType,
    ShortLinkUpdate,
    WorkspaceFileTarget,
    target_short_id,
)

_TARGET = "target"
_SNAPSHOT = "snapshot"
_LIVE = ShortLinkRow.revoked.is_(False)
_PINS_CONTENT = ShortLinkRow.snapshot_content_id.is_not(None)
#: Each LinkSnapshot field's column.
_SNAPSHOT_COLUMNS = {field: f"snapshot_{field}" for field in LinkSnapshot.model_fields}
_TARGET_COLUMNS = (
    "target_type",
    *RECORD_TARGET_COLUMNS.values(),
    "target_conversation_id",
    "target_path",
)


def _target_columns(target: LinkTarget | DeletedTarget) -> dict[str, object]:
    values: dict[str, object] = {}
    values.update(dict.fromkeys(_TARGET_COLUMNS))
    values["target_type"] = target.type.value
    match target:
        case RecordTarget():
            values[RECORD_TARGET_COLUMNS[target.type]] = target.id
        case WorkspaceFileTarget():
            values.update(target_conversation_id=target.conversation_id, target_path=target.path)
        case DeletedTarget():
            values["target_path"] = target.path
    return values


_COLUMNS = inspect(ShortLinkRow).columns


def _target_of(row: RowMapping) -> LinkTarget | DeletedTarget:
    """Compose a row's target from the key its kind names; a cleared key is a deleted target."""
    kind = ShortLinkTargetType(row[_COLUMNS.target_type])
    if kind is ShortLinkTargetType.WORKSPACE_FILE:
        if row[_COLUMNS.target_conversation_id] is None:
            return DeletedTarget(type=kind, path=row[_COLUMNS.target_path])
        return WorkspaceFileTarget(
            type=kind,
            conversation_id=row[_COLUMNS.target_conversation_id],
            path=row[_COLUMNS.target_path],
        )
    record_id = row[RECORD_TARGET_COLUMNS[kind]]
    if record_id is None:
        return DeletedTarget(type=kind)
    return RecordTarget.model_validate({"type": kind, "id": record_id})


def _snapshot_columns(snapshot: LinkSnapshot | None) -> dict[str, object]:
    # pragma: no mutate start — a snapshot's fields are text, numbers, flags and StrEnums, and published_at is set below
    dumped = {} if snapshot is None else snapshot.model_dump(mode="json")
    # pragma: no mutate end
    values: dict[str, object] = {
        column: dumped.get(field) for field, column in _SNAPSHOT_COLUMNS.items()
    }
    if snapshot is not None:
        values["snapshot_published_at"] = snapshot.published_at
    return values


def _is_target(target: LinkTarget) -> ColumnElement[bool]:
    """Match the links to one target: an equality on each of its reference's columns."""
    return and_(
        *(
            ShortLinkRow.__table__.c[column].is_(None)
            if value is None
            else ShortLinkRow.__table__.c[column] == value
            for column, value in _target_columns(target).items()
        )
    )


def _snapshot_of(row: RowMapping) -> LinkSnapshot | None:
    if row[_COLUMNS.snapshot_filename] is None:
        return None
    return LinkSnapshot.model_validate(
        {field: row[column] for field, column in _SNAPSHOT_COLUMNS.items()}
    )


class ShortLinksRepository(UserScopedPostgresRepository[ShortLink, ShortLinkUpdate]):
    table = ShortLinkRow
    document_model = ShortLink
    update_model = ShortLinkUpdate
    uses_object_id = True
    identity_field = "slug"
    composed_fields = frozenset({_TARGET, _SNAPSHOT})

    @override
    def _document_columns(self) -> list[ColumnElement[object]]:
        return [
            *super()._document_columns(),
            *(self._column(column) for column in _TARGET_COLUMNS),
            *(self._column(column) for column in _SNAPSHOT_COLUMNS.values()),
        ]

    @override
    def _to_model(self, row: RowMapping) -> ShortLink:
        fields: dict[str, object] = {
            name: row[name] for name in ShortLink.model_fields if name not in self.composed_fields
        }
        fields.update(target=_target_of(row), snapshot=_snapshot_of(row))
        return ShortLink.model_validate(fields)

    @override
    def _dump(self, model: BaseModel, *, exclude_unset: bool = False) -> dict[str, object]:
        values = super()._dump(model, exclude_unset=exclude_unset)
        if isinstance(model, ShortLink):
            target = model.live_target
            values.update(
                _target_columns(model.target),
                short_id=None if target is None else target_short_id(target),
                **_snapshot_columns(model.snapshot),
            )
        elif isinstance(model, ShortLinkUpdate) and (
            not exclude_unset or _SNAPSHOT in model.model_fields_set
        ):
            values.update(_snapshot_columns(model.snapshot))
        return values

    async def insert_unless_taken(self, link: ShortLink) -> ShortLink | None:
        """Insert link; None when its slug is taken or its target already has a live link.

        ON CONFLICT DO NOTHING covers both unique keys, so neither conflict aborts the caller's
        transaction; the caller tells them apart by looking for the target's live link.
        """
        statement = (
            self._insert_statement(link)
            .on_conflict_do_nothing()
            .returning(*self._document_columns())
        )
        return await self._one(statement)

    async def get_by_slug(self, slug: str) -> ShortLink | None:
        """Look a link up by slug alone.

        Global on purpose: the public capability-URL resolver has no user in context.
        """
        return await self._find_one(ShortLinkRow.slug == slug)

    async def get_live_for_target(self, user_id: str, target: LinkTarget) -> ShortLink | None:
        """Return the owner's one live (non-revoked) link to a target."""
        return await self._find_one(ShortLinkRow.user_id == user_id, _is_target(target), _LIVE)

    async def live_for_targets(
        self, user_id: str, targets: Sequence[LinkTarget]
    ) -> list[ShortLink]:
        """Return the owner's live links to any of targets."""
        if not targets:
            return []
        return await self._find(
            ShortLinkRow.user_id == user_id,
            or_(*(_is_target(target) for target in targets)),
            _LIVE,
        )

    async def live_workspace_files_in(
        self, user_id: str, conversation_id: str
    ) -> list[WorkspaceFileTarget]:
        """Return the owner's live-linked files in one conversation's workspace."""
        rows = await self._rows(
            select(  # pragma: no mutate — the owned FK keeps links to their owner's chats
                ShortLinkRow.target_conversation_id, ShortLinkRow.target_path
            ).where(
                ShortLinkRow.user_id == user_id,
                ShortLinkRow.target_conversation_id == conversation_id,
                _LIVE,
            )
        )
        return [
            WorkspaceFileTarget(
                type=ShortLinkTargetType.WORKSPACE_FILE,
                conversation_id=str(row[_COLUMNS.target_conversation_id]),
                path=str(row[_COLUMNS.target_path]),
            )
            for row in rows
        ]

    async def live_by_short_ids(self, user_id: str, short_ids: Sequence[str]) -> list[ShortLink]:
        """Return the owner's live links whose placeholder id is one of short_ids."""
        if not short_ids:
            return []
        return await self._find(
            ShortLinkRow.user_id == user_id, ShortLinkRow.short_id.in_(list(short_ids)), _LIVE
        )

    async def live_for_owner(self, user_id: str) -> list[ShortLink]:
        """Return every live link the owner holds."""
        return await self._find(ShortLinkRow.user_id == user_id, _LIVE)

    async def get_latest_for_target(self, user_id: str, target: LinkTarget) -> ShortLink | None:
        """Return the owner's newest link to a target, live or revoked.

        A live link is always the newest (a link is only minted while none is live), so the
        newest one alone tells whether sharing is on (live), turned off by the owner (revoked)
        or never started (None).
        """
        return await self._find_one(
            ShortLinkRow.user_id == user_id,
            _is_target(target),
            sort=[("created_at", DESCENDING)],
        )

    async def revoke(self, user_id: str, slug: str, reason: RevokeReason) -> ShortLink | None:
        """Revoke a live link its owner holds; the URL goes dead immediately.

        None when the slug does not belong to this user or is already dead.
        """
        return await self.update_live(
            user_id,
            slug,
            ShortLinkUpdate(revoked=True, revoked_at=datetime.now(UTC), revoked_reason=reason),
        )

    async def update_live(
        self, user_id: str, slug: str, update: ShortLinkUpdate
    ) -> ShortLink | None:
        """Set fields on a live link its owner holds; None when it is not theirs or already dead.

        A revoked link's fields are its record: a rotation already carried them to the new link.
        """
        return await self._apply_update(slug, update, ShortLinkRow.user_id == user_id, _LIVE)

    async def get_live_by_content_id(self, content_id: str) -> ShortLink | None:
        """Return the live link serving a snapshot; global like get_by_slug, for the content origin."""
        return await self._find_one(ShortLinkRow.snapshot_content_id == content_id, _LIVE)

    async def live_pins_content(self, content_id: str) -> bool:
        """Whether any live link still pins content_id (a rotation hands it to the new link)."""
        return await self._exists(ShortLinkRow.snapshot_content_id == content_id, _LIVE)

    async def count_takedowns(self, user_id: str) -> int:
        """Count the owner's links taken down for abuse."""
        return await self._count(
            ShortLinkRow.user_id == user_id,
            ShortLinkRow.revoked_reason == RevokeReason.TAKEDOWN.value,
        )

    async def stored_snapshot_bytes(self, user_id: str) -> int:
        """Bytes of the snapshots the owner's live links pin."""
        [total] = await self._scalars(
            select(func.coalesce(func.sum(ShortLinkRow.snapshot_size_bytes), 0)).where(
                ShortLinkRow.user_id == user_id, _LIVE, _PINS_CONTENT
            )
        )
        return int(str(total))

    async def pinned_snapshots(self, user_id: str) -> list[LinkSnapshot]:
        """Every snapshot whose bytes any of the owner's links, live or revoked, pinned."""
        links = await self._find(ShortLinkRow.user_id == user_id, _PINS_CONTENT)
        return [link.snapshot for link in links if link.snapshot is not None]


short_link_repository = ShortLinksRepository()
