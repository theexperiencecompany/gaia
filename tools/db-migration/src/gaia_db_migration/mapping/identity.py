"""Identity: users (with onboarding, steps and platform links), credentials, invites, settings."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import cast

from pydantic import ValidationError
from pymongo.database import Database

from app.constants.auth import InstanceRole
from app.db.repositories.device_tokens import device_token_repository
from app.db.repositories.instance_settings import instance_settings_repository
from app.db.repositories.local_credentials import local_credentials_repository
from app.db.repositories.local_invites import local_invites_repository
from app.db.repositories.pending_platform_registrations import (
    pending_platform_registration_repository,
)
from app.db.repositories.user_instructions import user_instructions_repository
from app.db.repositories.users import user_repository
from app.models.auth_models import ADMIN_CREDENTIAL_SLOT
from app.models.chat_channel_models import CHAT_CHANNEL_VALUES
from app.models.nurture_models import NurtureStepStatus
from app.models.user_instructions_models import GLOBAL_INSTRUCTIONS_SCOPE, scope_integration_id
from app.models.user_models import (
    BioStatus,
    OnboardingNeed,
    OnboardingPhase,
    OnboardingPreferences,
    UserDocument,
    _drop_retired_flags,
)
from app.utils.email_utils import canonical_email
from gaia_db_migration.build import Rules, Shape, collection
from gaia_db_migration.mapping.integrations import current_spelling
from gaia_db_migration.mapping.keys import CONVERSATIONS, INTEGRATIONS, TODOS, USERS
from gaia_db_migration.normalise import drop_fields, null_empty, parse_iso
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import (
    CollectionSpec,
    Moved,
    Normaliser,
    OnMissing,
    Reference,
    Row,
    Superseded,
    TableRows,
)

ONBOARDING = "onboarding"
PREFERENCES = "preferences"
HIL_PREFERENCES = "hil_preferences"
PERMISSIONS = "user_standing_permissions"
#: Fields no code reads or writes (design note, users: dropped with the grep evidence).
DEAD_USER_FIELDS = (
    "first_name",
    "is_active",
    "email_verified",
    "given_name",
    "gmail_history_id",
    "gmail_watch_enabled",
    "selected_model",
    "sub",
)
#: Onboarding keys no model field holds: retired wizard versions, and member_since and
#: account_number, which the card now derives from users.created_at.
RETIRED_ONBOARDING_KEYS = (
    "focus",
    "pipeline_mode",
    "selected_integrations",
    "early_intelligence_done_at",
    "member_since",
    "account_number",
)
#: preferences.country was never read; custom_instructions moved to user_instructions.
RETIRED_PREFERENCE_KEYS = ("country", "custom_instructions")
CUSTOM_INSTRUCTIONS = "onboarding.preferences.custom_instructions"
#: The onboarding fields naming a seeded conversation, each a user_onboarding column.
ONBOARDING_CONVERSATIONS = (
    "first_message_conversation_id",
    "getting_started_conversation_id",
    "holo_conversation_id",
)
#: The free-text preferences the model cleans on every write.
CLEANED_PREFERENCES = ("profession", "other_need", "language", "response_style")

EMAIL_MEMORY_PROCESSED = "email_memory_processed"
SCAN_STATES = "integration_scan_states"


def canonical_user_email(document: RawDocument) -> RawDocument:
    """Store the email in the one form sign-in compares (lowercase_user_emails, deleted)."""
    email = document.get("email")
    if isinstance(email, str) and email != canonical_email(email):
        return {**document, "email": canonical_email(email)}
    return document


def known_chat_channels(document: RawDocument) -> RawDocument:
    """Drop chat_channel_priority entries naming no bot platform, as every reader of the list already does."""
    priority = document.get("chat_channel_priority")
    if not isinstance(priority, list):
        return document
    return {
        **document,
        "chat_channel_priority": [entry for entry in priority if entry in CHAT_CHANNEL_VALUES],
    }


def platform_links_as_records(document: RawDocument) -> RawDocument:
    """Turn a link stored as a bare platform id into the {id} record the model requires; none is None."""
    links = document.get("platform_links")
    if not isinstance(links, Mapping):
        return document
    if not links:
        return {**document, "platform_links": None}
    records = {
        platform: {"id": link} if isinstance(link, str) else link
        for platform, link in links.items()
    }
    return {**document, "platform_links": records}


def platform_link_times(document: RawDocument) -> RawDocument:
    """Parse platform_links_connected_at's ISO strings to the timestamps the table holds."""
    connected = document.get("platform_links_connected_at")
    if not isinstance(connected, Mapping):
        return document
    if not connected:
        return {**document, "platform_links_connected_at": None}
    parsed = {
        platform: parse_iso(value, f"platform_links_connected_at.{platform}")
        for platform, value in connected.items()
    }
    return {**document, "platform_links_connected_at": parsed}


def standing_permission_times(document: RawDocument) -> RawDocument:
    """Parse each standing permission's granted_at, which the app stored as ISO text, to a timestamp."""
    preferences = document.get("hil_preferences")
    if not isinstance(preferences, Mapping):
        return document
    permissions = preferences.get("standing_permissions")
    if not isinstance(permissions, list):
        return document
    parsed = [
        {**permission, "granted_at": parse_iso(permission.get("granted_at"), "granted_at")}
        if isinstance(permission, Mapping) and "granted_at" in permission
        else permission
        for permission in permissions
    ]
    return {**document, "hil_preferences": {**preferences, "standing_permissions": parsed}}


def retired_feature_flags(document: RawDocument) -> RawDocument:
    """Drop the feature flags the app retired; the model drops them on every read."""
    flags = document.get("feature_flags")
    if not isinstance(flags, Mapping):
        return document
    return {**document, "feature_flags": _drop_retired_flags(dict(flags))}


def unprocessed_email_memory(document: RawDocument) -> RawDocument:
    """Read a user whose email memory was never processed as False: None and False said the same."""
    if document.get(EMAIL_MEMORY_PROCESSED) is None:
        return {**document, EMAIL_MEMORY_PROCESSED: False}
    return document


def gmail_scan_as_column(document: RawDocument) -> RawDocument:
    """Move the one scan state ever written, Gmail's last scan time, into gmail_scanned_at."""
    rest = {key: value for key, value in document.items() if key != SCAN_STATES}
    states = document.get(SCAN_STATES)
    if states is None:
        return rest
    gmail = states.get("gmail") if isinstance(states, Mapping) else None
    if not isinstance(gmail, Mapping) or set(states) != {"gmail"}:
        raise ValueError(f"user {document.get('_id')}: unexpected {SCAN_STATES} shape")
    return {**rest, "gmail_scanned_at": gmail.get("last_scan_timestamp")}


def _enum_or_none(value: object, members: frozenset[str]) -> object:
    return value if value is None or value in members else None


def onboarding_today(document: RawDocument) -> RawDocument:
    """Bring onboarding to today's model: retired keys out, values outside today's sets cleared.

    The read shims that used to drop these are gone and the model now refuses them, so the
    transfer does what the shim did: a phase, bio status, need or answer today's rules refuse is
    cleared, and the cleaned form of a free-text answer is stored.
    """
    onboarding = document.get(ONBOARDING)
    if not isinstance(onboarding, Mapping):
        return document
    fields = {k: v for k, v in onboarding.items() if k not in RETIRED_ONBOARDING_KEYS}
    fields["phase"] = _enum_or_none(fields.get("phase"), frozenset(OnboardingPhase))
    fields["bio_status"] = _enum_or_none(fields.get("bio_status"), frozenset(BioStatus))
    preferences = fields.get(PREFERENCES)
    if isinstance(preferences, Mapping):
        fields[PREFERENCES] = _preferences_today(preferences)
    return {**document, ONBOARDING: fields}


def _preferences_today(preferences: Mapping[str, object]) -> dict[str, object]:
    kept = {k: v for k, v in preferences.items() if k not in RETIRED_PREFERENCE_KEYS}
    for name in CLEANED_PREFERENCES:
        if kept.get(name) is None:
            continue
        try:
            cleaned = OnboardingPreferences.model_validate({name: kept[name]})
        except ValidationError:
            kept[name] = None
        else:
            kept[name] = getattr(cleaned, name)
    needs = kept.get("needs")
    if isinstance(needs, list):
        kept["needs"] = [need for need in needs if need in frozenset(OnboardingNeed)]
    if kept.get("heard_from") is not None:
        try:
            OnboardingPreferences.model_validate({"heard_from": kept["heard_from"]})
        except ValidationError:
            kept["heard_from"] = None
    return kept


def admin_role_from_credentials(source: Database[RawDocument]) -> Normaliser:
    """Give the self-host admin from before roles (credential slot admin, no role) the admin role."""
    admins = {
        str(credential["user_id"])
        for credential in source["auth_credentials"].find({"slot": ADMIN_CREDENTIAL_SLOT})
    }

    def admin_role(document: RawDocument) -> RawDocument:
        if document.get("role") is None and str(document["_id"]) in admins:
            return {**document, "role": InstanceRole.ADMIN.value}
        return document

    return admin_role


def inactive_email_count_from_sends(document: RawDocument) -> RawDocument:
    """Count a send recorded before the counter existed (a timestamp, no count) as one."""
    if document.get("inactive_email_count") is not None:
        return document
    sent = document.get("last_inactive_email_sent") is not None
    return {**document, "inactive_email_count": 1 if sent else 0}


def hil_children(doc: UserDocument, user_id: str) -> TableRows:
    """Return the tool overrides and standing permissions a user's hil_preferences holds as rows."""
    preferences = doc.hil_preferences
    if preferences is None:
        return {"user_hil_tool_overrides": [], "user_standing_permissions": []}
    return {
        "user_hil_tool_overrides": [
            {"user_id": user_id, "tool_name": tool_name, "ask": ask}
            for tool_name, ask in preferences.tool_overrides.items()
        ],
        "user_standing_permissions": [
            {"user_id": user_id, **permission.model_dump(mode="python")}
            for permission in preferences.standing_permissions
        ],
    }


def nurture_events(doc: UserDocument, user_id: str) -> list[Row]:
    """Return a user's nurture history as event rows, in order.

    A step in completed_steps with no history entry becomes a skipped event dated at the user's
    signup: the step stays completed, and only sent events count against the frequency caps.
    """
    nurture = doc.nurture
    if nurture is None:
        return []
    events: list[Row] = [
        {"user_id": user_id, "step": entry.step, "at": entry.at, "status": entry.status.value}
        for entry in nurture.history
    ]
    recorded = {entry.step for entry in nurture.history}
    for step in nurture.completed_steps:
        if step in recorded:
            continue
        if doc.created_at is None:
            raise ValueError(
                f"user {user_id}: nurture step {step} has no history and no signup time"
            )
        events.append(
            {
                "user_id": user_id,
                "step": step,
                "at": doc.created_at,
                "status": NurtureStepStatus.SKIPPED.value,
            }
        )
    return events


def user_children(doc: UserDocument, row: Row) -> TableRows:
    """Return the onboarding row, its reached steps, platform links, HIL overrides, permissions and nurture events a user document holds."""
    user_id = str(row["id"])
    held = {**hil_children(doc, user_id), "user_nurture_events": nurture_events(doc, user_id)}
    links: list[Row] = [
        {
            "user_id": user_id,
            "platform": platform,
            "platform_user_id": record["id"],
            "username": record.get("username"),
            "display_name": record.get("display_name"),
            "connected_at": (doc.platform_links_connected_at or {}).get(platform),
        }
        for platform, record in (doc.platform_links or {}).items()
    ]
    onboarding = doc.onboarding
    if onboarding is None:
        return {**held, "user_platform_links": links}
    fields = cast(
        "Row",
        onboarding.model_dump(
            mode="json",
            include={"clarify_answers", "writing_style", "triage_summary", "social_profiles"},
        ),
    )
    plain = cast(
        "Row",
        onboarding.model_dump(
            exclude={
                "preferences",
                "starting_jobs",
                "steps_reached",
                "clarify_answers",
                "writing_style",
                "triage_summary",
                "social_profiles",
            }
        ),
    )
    preferences = onboarding.preferences or OnboardingPreferences()
    jobs = onboarding.starting_jobs
    onboarding_row: Row = {
        "user_id": user_id,
        **plain,
        **cast("Row", preferences.model_dump()),
        **fields,
        "starting_jobs_fingerprint": None if jobs is None else jobs.answers_fingerprint,
        "starting_jobs_chips": None if jobs is None else jobs.chips,
    }
    steps: list[Row] = [
        {"user_id": user_id, "step": step.value, "reached_at": reached}
        for step, reached in onboarding.steps_reached.items()
    ]
    return {
        **held,
        "user_onboarding": [onboarding_row],
        "user_onboarding_steps": steps,
        "user_platform_links": links,
    }


def without_children(doc: UserDocument) -> UserDocument:
    """Return the users row alone: the repository writes its child tables in their own methods."""
    preferences = doc.hil_preferences
    return doc.model_copy(
        update={
            "onboarding": None,
            "platform_links": None,
            "nurture": None,
            "hil_preferences": None
            if preferences is None
            else preferences.model_copy(update={"tool_overrides": {}, "standing_permissions": []}),
        }
    )


def unless_recorded_in_user_instructions(source: Database[RawDocument]) -> Normaliser:
    """Skip a user whose global scope user_instructions already holds: an edit there wins."""
    recorded = {
        str(doc["user_id"])
        for doc in source["user_instructions"].find({"scope": GLOBAL_INSTRUCTIONS_SCOPE})
    }

    def unless_recorded(document: RawDocument) -> RawDocument:
        if document["user_id"] in recorded:
            raise Superseded("user_instructions already holds the global scope")
        return document

    return unless_recorded


def scope_as_integration(document: RawDocument) -> RawDocument:
    """Key a scope's instructions by its integration's current id; the global scope by none."""
    keyed = {key: value for key, value in document.items() if key != "scope"}
    integration_id = scope_integration_id(str(document["scope"]))
    if integration_id is None:
        return {**keyed, "integration_id": None}
    return current_spelling({**keyed, "integration_id": integration_id})


def global_instructions(document: RawDocument) -> RawDocument:
    """Turn a user's onboarding custom_instructions into their global user_instructions record."""
    content = str(document[ONBOARDING][PREFERENCES]["custom_instructions"]).strip()
    created: object = document.get("updated_at") or document.get("created_at")
    if not isinstance(created, datetime):
        created = document["_id"].generation_time
    return {
        "_id": document["_id"],
        "user_id": str(document["_id"]),
        "integration_id": None,
        "content": content,
        "revision": 1,
        "updated_by": "user",
        "updated_at": created,
    }


USERS_SPEC = collection(
    "users",
    user_repository,
    Rules(
        normalisers=(
            drop_fields(*DEAD_USER_FIELDS),
            null_empty("name", "picture"),
            canonical_user_email,
            known_chat_channels,
            platform_links_as_records,
            platform_link_times,
            standing_permission_times,
            retired_feature_flags,
            onboarding_today,
            unprocessed_email_memory,
            gmail_scan_as_column,
            inactive_email_count_from_sends,
        ),
        context=admin_role_from_credentials,
        references=tuple(
            Reference(
                (f"{ONBOARDING}.{column}",),
                CONVERSATIONS,
                OnMissing.NULL,
                deferred=column,
                deferred_table="user_onboarding",
            )
            for column in ONBOARDING_CONVERSATIONS
        ),
    ),
    Shape(
        row_document=without_children,
        children=user_children,
        # Standing permissions load in their own spec, after the todos a task-scoped one names.
        child_tables=(
            "user_onboarding",
            "user_onboarding_steps",
            "user_platform_links",
            "user_hil_tool_overrides",
            "user_nurture_events",
        ),
    ),
)


def _permissions_moved(document: RawDocument) -> Moved:
    rows = USERS_SPEC.move(document).rows
    return Moved(key=str(document["_id"]), rows={PERMISSIONS: rows[PERMISSIONS]})


def _permissions_of(user: object) -> object:
    """Return the standing permissions inside a user's canonical form."""
    if not isinstance(user, Mapping):
        raise TypeError("a user's canonical form is a mapping")
    preferences = user.get(HIL_PREFERENCES)
    return preferences.get("standing_permissions") if isinstance(preferences, Mapping) else None


def _expect_permissions(document: RawDocument) -> tuple[str, object]:
    key, user = USERS_SPEC.expect(document)
    return key, _permissions_of(user)


async def _read_permissions(keys: Sequence[str]) -> Mapping[str, object]:
    users = await USERS_SPEC.read_back(keys)
    return {key: _permissions_of(user) for key, user in users.items()}


STANDING_PERMISSIONS_SPEC = CollectionSpec(
    collection="users",
    label="users.standing_permissions",
    selects={f"{HIL_PREFERENCES}.standing_permissions.0": {"$exists": True}},
    tables=(PERMISSIONS,),
    normalisers=USERS_SPEC.normalisers,
    context=USERS_SPEC.context,
    references=(
        Reference(("_id",), USERS, OnMissing.DROP),
        Reference((f"{HIL_PREFERENCES}.standing_permissions.todo_id",), TODOS, OnMissing.DROP_ITEM),
    ),
    move=_permissions_moved,
    expect=_expect_permissions,
    read_back=_read_permissions,
    key_columns=("user_id",),
    row_per_document=False,
)

USER_SPECS: tuple[CollectionSpec, ...] = (
    USERS_SPEC,
    STANDING_PERMISSIONS_SPEC,
    collection(
        "user_instructions",
        user_instructions_repository,
        Rules(
            normalisers=(scope_as_integration,),
            references=(
                Reference(("user_id",), USERS, OnMissing.DROP),
                Reference(("integration_id",), INTEGRATIONS, OnMissing.DROP),
            ),
        ),
    ),
    collection(
        "users",
        user_instructions_repository,
        Rules(
            label="users.custom_instructions",
            selects={CUSTOM_INSTRUCTIONS: {"$nin": [None, ""]}},
            normalisers=(global_instructions,),
            context=unless_recorded_in_user_instructions,
            references=(Reference(("user_id",), USERS, OnMissing.DROP),),
        ),
    ),
    collection(
        "auth_credentials",
        local_credentials_repository,
        Rules(references=(Reference(("user_id",), USERS, OnMissing.DROP),)),
    ),
    collection(
        "auth_invites",
        local_invites_repository,
        Rules(
            references=(Reference(("created_by",), USERS, OnMissing.DROP),),
            dropped=frozenset({"used_by"}),
        ),
    ),
    collection(
        "pending_platform_registrations",
        pending_platform_registration_repository,
        Rules(references=(Reference(("user_id",), USERS, OnMissing.DROP),)),
    ),
    collection(
        "device_tokens",
        device_token_repository,
        Rules(references=(Reference(("user_id",), USERS, OnMissing.DROP),)),
    ),
    collection("instance_settings", instance_settings_repository),
)
