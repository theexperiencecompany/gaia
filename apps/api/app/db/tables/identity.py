"""Users, their onboarding and linked platform accounts, local auth, devices and instance settings."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    column,
    text,
)
from sqlalchemy.orm import Mapped

from app.constants.auth import InstanceRole
from app.constants.hil import PermissionScope
from app.constants.mascot import (
    MASCOT_NAME_MAX_LENGTH,
    MascotCompanion,
    MascotEarwear,
    MascotEyeColour,
    MascotEyeStyle,
    MascotEyewear,
    MascotGag,
    MascotHeadwear,
    MascotNeckwear,
    MascotSkin,
)
from app.constants.platform_links import Platform
from app.db.postgresql import Base
from app.db.tables.column_kinds import IdIssuer, external_id, leaving
from app.db.tables.columns import (
    INTEGRATIONS_ID,
    USERS_ID,
    AwareDateTime,
    OnDelete,
    array_of,
    canonical_email,
    created_at_column,
    each_one_of,
    jsonb,
    literal_members,
    mapped_column,
    members,
    not_blank,
    object_id,
    one_of,
    owned_reference,
    updated_at_column,
    user_id_column,
)
from app.db.timeline_rules import NotRecorded, Records
from app.models.chat_channel_models import CHAT_CHANNEL_VALUES
from app.models.device_token_models import PlatformType
from app.models.hil_models import HILPreferences
from app.models.nurture_models import NurtureStepStatus
from app.models.onboarding_models import ProfileCardDesign
from app.models.user_instructions_models import InstructionsEditor
from app.models.user_models import BioStatus, OnboardingNeed, OnboardingPhase, UserDocument
from shared.py.analytics.catalog.onboarding import HeardFrom, OnboardingStep, WhyLeftReason

#: The hours of a local day a quiet-hours window may start or end on.
_HOUR_RANGE = "BETWEEN 0 AND 23"


class UserRow(Base):
    """One GAIA account. Every user-owned row in the schema references it and goes with it."""

    __tablename__ = "users"
    timeline = Records(
        "account",
        changes=[
            "name",
            "timezone",
            "role",
            "quiet_hours_enabled",
            "quiet_hours_start_hour",
            "quiet_hours_end_hour",
            "hil_mode",
            "notification_channel_prefs",
            "email_topic_prefs",
            "chat_channel_priority",
            "selected_voice_id",
        ],
        mentions=["email", "picture"],
        owner="id",
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str | None] = mapped_column(Text)
    picture: Mapped[str | None] = mapped_column(Text)
    timezone: Mapped[str | None] = mapped_column(Text)
    role: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()
    last_active_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    signup_method: Mapped[str | None] = mapped_column(Text)
    last_login_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    last_login_method: Mapped[str | None] = mapped_column(Text)
    quiet_hours_enabled: Mapped[bool | None] = mapped_column(Boolean)
    quiet_hours_start_hour: Mapped[int | None] = mapped_column(Integer)
    quiet_hours_end_hour: Mapped[int | None] = mapped_column(Integer)
    hil_mode: Mapped[str | None] = mapped_column(
        Text, comment="The approval mode the user chose; NULL applies the default at read time"
    )
    hil_never_auto_tools: Mapped[list[str]] = mapped_column(
        array_of(Text),
        nullable=False,
        server_default="{}",
        comment="Tools auto mode never judges: they always get an approval card",
    )
    notification_channel_prefs: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(), comment="Per-channel notification opt-ins, read and written whole"
    )
    email_topic_prefs: Mapped[dict[str, bool] | None] = mapped_column(
        jsonb(), comment="EmailTopic name to on/off; a topic not listed is on"
    )
    chat_channel_priority: Mapped[list[str] | None] = mapped_column(array_of(Text))
    starred_voice_ids: Mapped[list[str] | None] = mapped_column(array_of(Text))
    selected_voice_id: Mapped[str | None] = mapped_column(
        Text, **external_id(IdIssuer.VOICE_PROVIDER)
    )
    email_memory_processed_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    email_memory_count: Mapped[int | None] = mapped_column(Integer)
    gmail_scanned_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    memory_backfilled: Mapped[datetime | None] = mapped_column(AwareDateTime())
    last_inactive_email_sent: Mapped[datetime | None] = mapped_column(AwareDateTime())
    inactive_email_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_limit_email_sent: Mapped[datetime | None] = mapped_column(AwareDateTime(), **leaving())
    highest_activity_tier: Mapped[str | None] = mapped_column(Text)
    highest_activity_tier_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    first_steps_collapsed: Mapped[bool | None] = mapped_column(Boolean)
    first_steps_collapsed_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    welcome_email_sent_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    feature_flags: Mapped[dict[str, bool] | None] = mapped_column(
        jsonb(), comment="FeatureFlag name to on/off, read and written whole"
    )

    __table_args__ = (
        not_blank("name"),
        not_blank("picture"),
        object_id(),
        one_of("role", members(InstanceRole)),
        each_one_of("chat_channel_priority", CHAT_CHANNEL_VALUES),
        one_of("hil_mode", literal_members(HILPreferences, "mode")),
        one_of("highest_activity_tier", literal_members(UserDocument, "highest_activity_tier")),
        one_of("signup_method", literal_members(UserDocument, "signup_method")),
        one_of("last_login_method", literal_members(UserDocument, "last_login_method")),
        CheckConstraint(
            "(quiet_hours_enabled IS NULL) = (quiet_hours_start_hour IS NULL)"
            " AND (quiet_hours_enabled IS NULL) = (quiet_hours_end_hour IS NULL)",
            name="quiet_hours_whole",
        ),
        CheckConstraint(
            f"quiet_hours_start_hour {_HOUR_RANGE} AND quiet_hours_end_hour {_HOUR_RANGE}",
            name="quiet_hours_hours",
        ),
        UniqueConstraint("email"),
        canonical_email("email"),
        # The holo card's account number counts the users who signed up earlier.
        Index("ix_users_created_at", "created_at"),
        Index("ix_users_last_active_at_created_at", "last_active_at", "created_at"),
        Index(
            "ix_users_last_inactive_email_sent",
            "last_inactive_email_sent",
            postgresql_where=text("last_inactive_email_sent IS NOT NULL"),
        ),
    )


class UserOnboardingRow(Base):
    """A user's onboarding progress and answers: one row per user that has begun onboarding."""

    __tablename__ = "user_onboarding"
    timeline = Records(
        "setup",
        changes=["completed", "phase", "profession", "response_style", "language", "bio_status"],
        id="user_id",
    )

    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), primary_key=True
    )
    completed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    completed_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    phase: Mapped[str | None] = mapped_column(Text)
    profession: Mapped[str | None] = mapped_column(Text)
    needs: Mapped[list[str] | None] = mapped_column(array_of(Text))
    response_style: Mapped[str | None] = mapped_column(Text)
    other_need: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(Text)
    heard_from: Mapped[str | None] = mapped_column(Text)
    clarify_answers: Mapped[list[dict[str, object]]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="[]",
        comment="The clarifying questions' answers as asked, read whole",
    )
    # Onboarding outlives the chats it started: a deleted one is forgotten, not the onboarding.
    first_message_conversation_id: Mapped[str | None] = mapped_column(Text)
    getting_started_conversation_id: Mapped[str | None] = mapped_column(Text)
    holo_conversation_id: Mapped[str | None] = mapped_column(Text)
    starting_jobs_fingerprint: Mapped[str | None] = mapped_column(Text)
    starting_jobs_chips: Mapped[list[str] | None] = mapped_column(array_of(Text))
    first_message: Mapped[str | None] = mapped_column(Text)
    gmail_personalization_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    bio_status: Mapped[str | None] = mapped_column(Text)
    writing_style: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(), comment="The user's writing style summary and example, read whole"
    )
    triage_summary: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(), comment="The inbox triage summary shown in onboarding, read whole"
    )
    social_profiles: Mapped[list[dict[str, object]]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="[]",
        comment="Social profiles found for the user, read whole",
    )
    suggested_workflows: Mapped[list[str]] = mapped_column(
        array_of(Text), nullable=False, server_default="{}"
    )
    house: Mapped[str | None] = mapped_column(Text)
    personality_phrase: Mapped[str | None] = mapped_column(Text)
    user_bio: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    overlay_color: Mapped[str] = mapped_column(Text, nullable=False)
    overlay_opacity: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference(
            "holo_conversation_id", "conversations", OnDelete.SET_NULL, parent_key="conversation_id"
        ),
        owned_reference(
            "getting_started_conversation_id",
            "conversations",
            OnDelete.SET_NULL,
            parent_key="conversation_id",
        ),
        owned_reference(
            "first_message_conversation_id",
            "conversations",
            OnDelete.SET_NULL,
            parent_key="conversation_id",
        ),
        one_of("phase", members(OnboardingPhase)),
        one_of("bio_status", members(BioStatus)),
        one_of("heard_from", members(HeardFrom)),
        each_one_of("needs", members(OnboardingNeed)),
        one_of("house", literal_members(ProfileCardDesign, "house")),
        CheckConstraint(
            "(starting_jobs_fingerprint IS NULL) = (starting_jobs_chips IS NULL)",
            name="starting_jobs_whole",
        ),
        # The cleanup sweep's users stuck at personalization (find_stuck_personalization).
        Index(
            "ix_user_onboarding_personalization_pending_updated_at",
            "updated_at",
            postgresql_where=column("phase") == OnboardingPhase.PERSONALIZATION_PENDING.value,
        ),
    )


class UserMascotRow(Base):
    """A user's own GAIA: the name they gave it, its skin and what it wears. No row until they meet it."""

    __tablename__ = "user_mascots"
    timeline = NotRecorded("how the user dressed up GAIA; nothing works differently")

    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    skin: Mapped[str] = mapped_column(Text, nullable=False)
    eye_style: Mapped[str] = mapped_column(Text, nullable=False)
    eye_colour: Mapped[str | None] = mapped_column(Text)
    headwear: Mapped[str | None] = mapped_column(Text)
    eyewear: Mapped[str | None] = mapped_column(Text)
    earwear: Mapped[str | None] = mapped_column(Text)
    neckwear: Mapped[str | None] = mapped_column(Text)
    companion: Mapped[str | None] = mapped_column(Text)
    gag: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        CheckConstraint(
            f"char_length(name) BETWEEN 1 AND {MASCOT_NAME_MAX_LENGTH} AND name = btrim(name)",
            name="name_length",
        ),
        one_of("skin", members(MascotSkin)),
        one_of("eye_style", members(MascotEyeStyle)),
        one_of("eye_colour", members(MascotEyeColour)),
        one_of("headwear", members(MascotHeadwear)),
        one_of("eyewear", members(MascotEyewear)),
        one_of("earwear", members(MascotEarwear)),
        one_of("neckwear", members(MascotNeckwear)),
        one_of("companion", members(MascotCompanion)),
        one_of("gag", members(MascotGag)),
    )


class UserStandingPermissionRow(Base):
    """A permission a user granted to run calls without asking: where it reaches and their words."""

    __tablename__ = "user_standing_permissions"
    timeline = Records(
        "permission", name="grant", changes=["scope", "integration", "tool", "todo_id"]
    )

    user_id: Mapped[str] = user_id_column()
    id: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[str] = mapped_column(Text, nullable=False)
    todo_id: Mapped[str | None] = mapped_column(Text)
    integration: Mapped[str | None] = mapped_column(Text)
    tool: Mapped[str | None] = mapped_column(Text)
    grant: Mapped[str] = mapped_column(Text, nullable=False)
    granted_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("user_id", "id"),
        # A task-scoped grant goes with its task.
        owned_reference("todo_id", "todos", OnDelete.CASCADE),
        Index("ix_user_standing_permissions_todo_id_user_id", "todo_id", "user_id"),
        one_of("scope", members(PermissionScope)),
        CheckConstraint(
            f"(scope = '{PermissionScope.TASK.value}') = (todo_id IS NOT NULL)",
            name="task_scope_names_its_todo",
        ),
        CheckConstraint(
            "(integration IS NULL) <> (tool IS NULL)", name="names_integration_or_tool"
        ),
        UniqueConstraint(
            "user_id",
            "scope",
            "todo_id",
            "integration",
            "tool",
            name="user_standing_permissions_reach_key",
            postgresql_nulls_not_distinct=True,
        ),
    )


class UserHilToolOverrideRow(Base):
    """One tool the user flipped away from their approval mode: always ask, or always allow."""

    __tablename__ = "user_hil_tool_overrides"
    timeline = Records(
        "approval_rule", keeps_name=True, name="tool_name", changes=["ask"], id="tool_name"
    )

    user_id: Mapped[str] = user_id_column()
    tool_name: Mapped[str] = mapped_column(Text, nullable=False)
    ask: Mapped[bool] = mapped_column(Boolean, nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (PrimaryKeyConstraint("user_id", "tool_name"),)


class UserNurtureEventRow(Base):
    """What happened to one nurture step for a user, in the order it happened."""

    __tablename__ = "user_nurture_events"
    timeline = NotRecorded("which tips email comes next; the email is its own entry")

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    user_id: Mapped[str] = user_id_column()
    step: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (
        one_of("status", members(NurtureStepStatus)),
        Index("ix_user_nurture_events_user_id", "user_id"),
    )


class UserWhyLeftRow(Base):
    """A user's answer link for "What stopped you?", and the answer once given."""

    __tablename__ = "user_why_left"
    timeline = Records("leaving_reason", changes=["reason"], id="user_id")

    user_id: Mapped[str] = user_id_column()
    token: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("user_id"),
        UniqueConstraint("token"),
        one_of("reason", members(WhyLeftReason)),
    )


class UserOnboardingStepRow(Base):
    """When a user first reached one onboarding step."""

    __tablename__ = "user_onboarding_steps"
    timeline = NotRecorded("the setup entry says where the user got to")

    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey("user_onboarding.user_id", ondelete="CASCADE"), nullable=False
    )
    step: Mapped[str] = mapped_column(Text, nullable=False)
    reached_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("user_id", "step"),
        one_of("step", members(OnboardingStep)),
    )


class UserPlatformLinkRow(Base):
    """A user's link to one account on a chat platform; one GAIA user per platform account."""

    __tablename__ = "user_platform_links"
    timeline = Records(
        "chat_app",
        keeps_name=True,
        name="platform",
        changes=["platform_user_id", "username"],
        id="platform",
    )

    user_id: Mapped[str] = user_id_column()
    platform: Mapped[str] = mapped_column(Text, nullable=False)
    platform_user_id: Mapped[str] = mapped_column(
        Text, nullable=False, **external_id(IdIssuer.CHAT_PLATFORM)
    )
    username: Mapped[str | None] = mapped_column(Text)
    display_name: Mapped[str | None] = mapped_column(Text)
    connected_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("user_id", "platform"),
        UniqueConstraint("platform", "platform_user_id"),
        one_of("platform", members(Platform)),
    )


class LocalCredentialRow(Base):
    """A self-hosted instance's password login for one user."""

    __tablename__ = "auth_credentials"
    timeline = NotRecorded("a self-hosted login's password hash")

    user_id: Mapped[str] = user_id_column()
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    slot: Mapped[str | None] = mapped_column(Text)
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    disabled_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("user_id"),
        Index(
            "ix_auth_credentials_slot",
            "slot",
            unique=True,
            postgresql_where=text("slot IS NOT NULL"),
        ),
    )


class LocalInviteRow(Base):
    """A self-hosted instance's single-use invite, stored by its token's hash."""

    __tablename__ = "auth_invites"
    timeline = NotRecorded("a self-hosted invite, which names no user until it is used")

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str] = user_id_column()
    expires_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    revoked_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        UniqueConstraint("token_hash"),
        Index("ix_auth_invites_created_by", "created_by"),
    )


class PendingPlatformRegistrationRow(Base):
    """A chat platform account waiting to be linked to the user who started the link."""

    __tablename__ = "pending_platform_registrations"
    timeline = NotRecorded("a link in progress; the finished link is recorded")

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    platform: Mapped[str] = mapped_column(Text, nullable=False)
    platform_user_id: Mapped[str] = mapped_column(
        Text, nullable=False, **external_id(IdIssuer.CHAT_PLATFORM)
    )
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        one_of("platform", members(Platform)),
        object_id(),
        UniqueConstraint("platform", "platform_user_id"),
        Index("ix_pending_platform_registrations_user_id_platform", "user_id", "platform"),
        Index("ix_pending_platform_registrations_created_at", "created_at"),
    )


class DeviceTokenRow(Base):
    """A mobile device's push token for one user."""

    __tablename__ = "device_tokens"
    timeline = NotRecorded("the phone's push address; the phone is recorded")

    user_id: Mapped[str] = user_id_column()
    token: Mapped[str] = mapped_column(Text, nullable=False)
    platform: Mapped[str] = mapped_column(Text, nullable=False)
    device_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.CLIENT_DEVICE))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        one_of("platform", members(PlatformType)),
        PrimaryKeyConstraint("token"),
        Index("ix_device_tokens_user_id_is_active", "user_id", "is_active"),
        Index("ix_device_tokens_device_id", "device_id"),
    )


class MobileDeviceRow(Base):
    """A phone linked to a web account through Settings → Link mobile."""

    __tablename__ = "mobile_devices"
    timeline = Records("phone", keeps_name=True, name="name", changes=["platform"])

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    device_id: Mapped[str] = mapped_column(
        Text, nullable=False, **external_id(IdIssuer.CLIENT_DEVICE)
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str | None] = mapped_column(Text)
    platform: Mapped[str] = mapped_column(Text, nullable=False, server_default="ios")
    os_version: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_column()
    last_seen_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    updated_at: Mapped[datetime] = updated_at_column()
    session_token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)

    __table_args__ = (
        object_id(),
        one_of("platform", members(PlatformType)),
        UniqueConstraint("user_id", "device_id"),
    )


class UserInstructionsRow(Base):
    """The standing instructions a user (or the agent for them) wrote for one scope."""

    __tablename__ = "user_instructions"
    timeline = Records(
        "instruction", name="integration_id", changes=["updated_by"], mentions=["content"]
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    #: The integration the instructions are for; NULL for the global scope, every conversation.
    integration_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey(INTEGRATIONS_ID, ondelete="CASCADE")
    )
    content: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    updated_by: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("updated_by", members(InstructionsEditor)),
        UniqueConstraint("user_id", "integration_id", postgresql_nulls_not_distinct=True),
    )


class InstanceSettingRow(Base):
    """One instance-wide setting of a self-hosted install, by key."""

    __tablename__ = "instance_settings"
    timeline = NotRecorded("a self-hosted install's setting, not about a user")

    key: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[dict[str, object]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="{}",
        comment="The setting's value, shaped by its key's owner, read and written whole",
    )
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (PrimaryKeyConstraint("key"),)
