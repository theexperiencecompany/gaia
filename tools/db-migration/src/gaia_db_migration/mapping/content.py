"""Notifications (with channels) and short links."""

from collections.abc import Mapping
from typing import cast

from pydantic import BaseModel, TypeAdapter, ValidationError

from app.constants.notifications import NotificationKind
from app.db.repositories.notifications import notification_repository
from app.db.repositories.short_links import short_link_repository
from app.models.notification.details_models import NotificationDetails
from app.models.notification.notification_models import (
    NotificationRecord,
    NotificationSourceEnum,
    NotificationStatus,
)
from app.models.short_link_models import ShortLinkTargetType
from gaia_db_migration.build import Rules, Shape, collection
from gaia_db_migration.mapping.keys import (
    APPROVAL_OWNERS,
    ARTIFACT_OWNERS,
    BRIEFING_OWNERS,
    CONVERSATION_OWNERS,
    CONVERSATIONS,
    REMINDER_OWNERS,
    TODO_OWNERS,
    USERS,
    WORKFLOW_OWNERS,
    WORKFLOW_RUN_OWNERS,
)
from gaia_db_migration.normalise import drop_fields
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import (
    CollectionSpec,
    KeySet,
    OnMissing,
    Quarantined,
    Reference,
    Row,
    TableRows,
    When,
)

REQUEST = "original_request"
METADATA = "metadata"
DETAILS = "details"

#: The kind each metadata shape a current producer wrote stands for, by its key set
#: (scripts/migrate_notification_details.py, which goes with Mongo).
KIND_BY_KEYS: dict[frozenset[str], NotificationKind] = {
    frozenset({"todo_id"}): NotificationKind.TODO,
    frozenset({"todo_id", "retry_count"}): NotificationKind.TODO_FAILED,
    frozenset({"todo_id", "subscription_id"}): NotificationKind.TODO_TRIGGER_FIRED,
    frozenset({"todo_count"}): NotificationKind.DORMANT_TODOS,
    frozenset({"reminder_id", "created_at"}): NotificationKind.REMINDER,
    frozenset({"workflow_id", "conversation_id"}): NotificationKind.WORKFLOW_COMPLETED,
    frozenset({"workflow_id", "error_type"}): NotificationKind.WORKFLOW_FAILED,
    frozenset({"workflow_id", "missing_integrations"}): NotificationKind.WORKFLOW_PAUSED,
    frozenset({"integration_id", "paused_workflows"}): NotificationKind.INTEGRATION_EXPIRED,
    frozenset({"integration_display_name"}): NotificationKind.SYSTEM_WORKFLOWS_PROVISIONED,
}
#: The {"source": ...} tags two producers wrote in place of a kind.
KIND_BY_SOURCE_TAG: dict[object, NotificationKind] = {
    "memory_backfill": NotificationKind.MEMORY_READY,
    "gmail_personalization": NotificationKind.GMAIL_PERSONALIZED,
}
#: Key sets that name a kind only beside one source.
KIND_BY_KEYS_AND_SOURCE: dict[tuple[frozenset[str], object], NotificationKind] = {
    (frozenset({"workflow_id"}), NotificationSourceEnum.WORKFLOW_FAILED.value): (
        NotificationKind.WORKFLOW_FAILED
    ),
}
#: The reminder's own copy of the notification's created_at, which its details do not repeat.
DROPPED_METADATA_KEYS = frozenset({"created_at"})
#: Fields no producer ever set, dropped with their columns; a set one is quarantined, not lost.
DEAD_REQUEST_FIELD = "scheduled_for"
DEAD_CHANNEL_FIELD = "retry_count"
DETAILS_ADAPTER: TypeAdapter[NotificationDetails] = TypeAdapter(NotificationDetails)


def _candidate(metadata: Mapping[str, object], source: object) -> dict[str, object] | None:
    if "kind" in metadata:
        return dict(metadata)
    if set(metadata) == {"source"}:
        tagged = KIND_BY_SOURCE_TAG.get(metadata["source"])
        return None if tagged is None else {"kind": tagged}
    keys = frozenset(metadata)
    sourced = KIND_BY_KEYS_AND_SOURCE.get((keys, source))
    if sourced is not None:
        return {"kind": sourced, **metadata}
    kind = KIND_BY_KEYS.get(keys)
    if kind is None:
        return None
    candidate = {
        "kind": kind,
        **{k: v for k, v in metadata.items() if k not in DROPPED_METADATA_KEYS},
    }
    if kind is NotificationKind.WORKFLOW_PAUSED:
        candidate["missing_integrations"] = str(metadata["missing_integrations"]).split(",")
    return candidate


def details_from_metadata(
    metadata: Mapping[str, object], source: object
) -> dict[str, object] | None:
    """Return the details a stored metadata stands for; None when no current producer wrote it."""
    candidate = _candidate(metadata, source) if metadata else None
    if candidate is None:
        return None
    try:
        details: BaseModel = DETAILS_ADAPTER.validate_python(candidate)
    except ValidationError:
        return None
    return cast("dict[str, object]", details.model_dump(mode="json"))


def notification_request_today(document: RawDocument) -> RawDocument:
    """Derive details from free-form metadata where none is stored, then drop the metadata.

    The request's own id, user and created_at are the row's (one legacy copy disagreed).
    """
    request = document.get(REQUEST)
    if not isinstance(request, Mapping):
        return document
    if request.get(DEAD_REQUEST_FIELD) is not None:
        raise Quarantined(f"{REQUEST}.{DEAD_REQUEST_FIELD}: set, but nothing reads it")
    fields = {k: v for k, v in request.items() if k not in (METADATA, DEAD_REQUEST_FIELD)}
    if fields.get(DETAILS) is None and isinstance(request.get(METADATA), Mapping):
        fields[DETAILS] = details_from_metadata(request[METADATA], request.get("source"))
    fields.update(
        id=document.get("id"),
        user_id=document.get("user_id"),
        created_at=document.get("created_at"),
    )
    return {**document, REQUEST: fields}


def notification_status_derived(document: RawDocument) -> RawDocument:
    """Derive a null status (a redirect action stored it): read, else delivered by a channel, else failed."""
    if document.get("status") is not None:
        return document
    channels = document.get("channels") or []
    if document.get("read_at") is not None:
        status = NotificationStatus.READ
    elif any(
        isinstance(c, Mapping) and c.get("status") == NotificationStatus.DELIVERED.value
        for c in channels
    ):
        status = NotificationStatus.DELIVERED
    else:
        status = NotificationStatus.FAILED
    return {**document, "status": status.value}


def notification_channels_unique(document: RawDocument) -> RawDocument:
    """Keep one channel status per channel type, the last stored, in channel-type order.

    The table keys a status by (notification, channel type) and reads them back in that order;
    no code reads the stored order.
    """
    channels = document.get("channels")
    if not isinstance(channels, list):
        return document
    by_type: dict[str, object] = {}
    for channel in channels:
        if not isinstance(channel, Mapping):
            raise Quarantined("channels: an entry is not a channel status")
        if channel.get(DEAD_CHANNEL_FIELD):
            raise Quarantined(f"channels: {DEAD_CHANNEL_FIELD} set, but nothing reads it")
        by_type[str(channel.get("channel_type"))] = {
            k: v for k, v in channel.items() if k != DEAD_CHANNEL_FIELD
        }
    return {**document, "channels": [by_type[kind] for kind in sorted(by_type)]}


def notification_channels(doc: NotificationRecord, _row: Row) -> TableRows:
    return {
        "notification_channels": [
            {"notification_id": doc.id, **channel.model_dump(), "status": channel.status.value}
            for channel in doc.channels
        ]
    }


def snapshot_published_at(document: RawDocument) -> RawDocument:
    """Date a snapshot stored before published_at was recorded by when its link was made."""
    snapshot = document.get("snapshot")
    if not isinstance(snapshot, Mapping) or snapshot.get("published_at") is not None:
        return document
    return {**document, "snapshot": {**snapshot, "published_at": document.get("created_at")}}


#: The table key each id a notification's details hold names; a deleted row's id moves as null.
DETAIL_KEYS: dict[str, KeySet] = {
    "todo_id": TODO_OWNERS,
    "workflow_id": WORKFLOW_OWNERS,
    "reminder_id": REMINDER_OWNERS,
    "approval_id": APPROVAL_OWNERS,
    "conversation_id": CONVERSATION_OWNERS,
}

#: The table key each record target kind's id names.
LINK_TARGET_KEYS: dict[ShortLinkTargetType, KeySet] = {
    ShortLinkTargetType.TODO_DELIVERABLE: TODO_OWNERS,
    ShortLinkTargetType.BRIEFING: BRIEFING_OWNERS,
    ShortLinkTargetType.WORKFLOW_RUN: WORKFLOW_RUN_OWNERS,
    ShortLinkTargetType.OPENUI_ARTIFACT: ARTIFACT_OWNERS,
}

CONTENT_SPECS: tuple[CollectionSpec, ...] = (
    collection(
        "notifications",
        notification_repository,
        Rules(
            normalisers=(
                drop_fields("snoozed_until", "archived_at"),
                notification_request_today,
                notification_status_derived,
                notification_channels_unique,
            ),
            references=(
                Reference(("user_id",), USERS, OnMissing.DROP),
                Reference((f"{REQUEST}.conversation_id",), CONVERSATIONS, OnMissing.NULL),
                *(
                    Reference(
                        (f"{REQUEST}.{DETAILS}.{field}", "user_id"),
                        keys,
                        OnMissing.NULL,
                        keeps_key=True,
                    )
                    for field, keys in DETAIL_KEYS.items()
                ),
            ),
        ),
        Shape(
            key=lambda doc: doc.id,
            children=notification_channels,
            child_tables=("notification_channels",),
        ),
    ),
    collection(
        "short_links",
        short_link_repository,
        Rules(
            normalisers=(snapshot_published_at,),
            references=(
                Reference(("user_id",), USERS, OnMissing.DROP),
                *(
                    Reference(
                        ("target.id", "user_id"),
                        keys,
                        OnMissing.NULL,
                        when=When("target.type", kind.value),
                    )
                    for kind, keys in LINK_TARGET_KEYS.items()
                ),
                Reference(
                    ("target.conversation_id", "user_id"), CONVERSATION_OWNERS, OnMissing.NULL
                ),
            ),
        ),
        # Generated from revoked_reason, so a link revoked without a reason reads as live.
        Shape(not_compared=frozenset({"revoked"})),
    ),
)
