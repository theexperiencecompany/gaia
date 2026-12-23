"""Briefs and their delivery, each user's brief state, held items, scouts and what they have seen."""

import datetime as dt
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped

from app.constants.briefing import (
    BriefChannel,
    BriefForm,
    BriefingBag,
    BriefingKind,
    BriefItemSource,
)
from app.constants.desk_buckets import DeskBucket
from app.constants.notifications import DELIVERY_CHANNEL_TYPES
from app.db.postgresql import Base
from app.db.tables.column_kinds import IdIssuer, external_id
from app.db.tables.columns import (
    INTEGRATIONS_ID,
    USERS_ID,
    AwareDateTime,
    EnumText,
    OnDelete,
    array_of,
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
    owner_key,
    updated_at_column,
    user_id_column,
)
from app.models.brief_document_models import BriefDelivery, DeliveryStep
from app.models.brief_item_models import ItemState
from app.models.brief_preference_models import BriefPreferenceKind
from app.models.scout_models import ScoutStatus

#: The delivery plan's members the model always fills: all NULL exactly when a brief has no plan.
_DELIVERY_MEMBERS = (
    "delivery_notification_kind",
    "delivery_channels",
    "delivery_held_ids",
    "delivery_draws",
    "delivery_shown",
    "delivery_settlement_asked_goal",
    "delivery_settlement_winds_down",
    "delivery_done",
)


class BriefingRow(Base):
    """One user's brief for one local date and kind, with its edition and delivery progress."""

    __tablename__ = "briefings"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default="daily")
    payload: Mapped[dict[str, object]] = mapped_column(
        jsonb(),
        nullable=False,
        comment="The composed brief (sections, calendar, blocks, pool), written and read whole",
    )
    form: Mapped[BriefForm] = mapped_column(
        EnumText(BriefForm), Computed("payload ->> 'form'", persisted=True), nullable=False
    )
    stamp_city: Mapped[str | None] = mapped_column(
        Text, Computed("payload ->> 'stamp_city'", persisted=True)
    )
    delivered_channels: Mapped[list[str]] = mapped_column(
        array_of(Text), nullable=False, server_default="{}"
    )
    link: Mapped[str | None] = mapped_column(Text)
    edition: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(),
        comment="The rendered edition's layout and image key, written and read whole",
    )
    edition_key: Mapped[str | None] = mapped_column(
        Text, Computed("edition ->> 'key'", persisted=True)
    )
    delivery_push: Mapped[bool | None] = mapped_column(Boolean)
    delivery_channels: Mapped[list[str] | None] = mapped_column(array_of(Text))
    delivery_notification_kind: Mapped[str | None] = mapped_column(Text)
    delivery_held_ids: Mapped[list[str] | None] = mapped_column(array_of(Text))
    delivery_draws: Mapped[list[dict[str, object]] | None] = mapped_column(
        jsonb(),
        comment="The shuffle-bag draws this brief made and the bag states they leave, read whole",
    )
    delivery_shown: Mapped[list[dict[str, object]] | None] = mapped_column(
        jsonb(),
        comment="The sightings this brief shows, written whole into signal memory on delivery",
    )
    delivery_settlement_asked_goal: Mapped[bool | None] = mapped_column(Boolean)
    delivery_settlement_winds_down: Mapped[bool | None] = mapped_column(Boolean)
    delivery_done: Mapped[list[str] | None] = mapped_column(array_of(Text))
    delivery_completed_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    opened_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        one_of("kind", members(BriefingKind)),
        one_of("form", members(BriefForm)),
        one_of("delivery_notification_kind", literal_members(BriefDelivery, "notification_kind")),
        each_one_of("delivered_channels", DELIVERY_CHANNEL_TYPES),
        each_one_of("delivery_channels", members(BriefChannel)),
        each_one_of("delivery_done", members(DeliveryStep)),
        CheckConstraint(
            " AND ".join(
                f"(delivery_push IS NULL) = ({member} IS NULL)" for member in _DELIVERY_MEMBERS
            )
            + " AND (delivery_completed_at IS NULL OR delivery_push IS NOT NULL)",
            name="delivery_whole",
        ),
        UniqueConstraint("user_id", "date", "kind"),
        owner_key(),
        Index("ix_briefings_edition_key", "edition_key", unique=True),
        Index("ix_briefings_created_at", "created_at"),
    )


class BriefingStateRow(Base):
    """A user's brief settings and the brief engine's state between runs: one row per user."""

    __tablename__ = "briefing_state"

    user_id: Mapped[str] = user_id_column()
    schedule: Mapped[dict[str, object]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="{}",
        comment="Daily and weekly brief settings, replaced whole; {} reads as the defaults",
    )
    editions: Mapped[dict[str, object]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="{}",
        comment="Edition family to on/off/favourite, replaced whole by the settings page",
    )
    wind_down_idle_days: Mapped[int | None] = mapped_column(Integer)
    wind_down_date: Mapped[dt.date | None] = mapped_column(Date)
    wind_down_wound_down_since: Mapped[datetime | None] = mapped_column(AwareDateTime())
    wind_down_goal_asked_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    day_zero_hello: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(),
        comment="When and on which platform GAIA's first text after a link went out, set whole once",
    )
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("user_id"),
        CheckConstraint("wind_down_idle_days >= 0", name="wind_down_idle_days_not_negative"),
    )


class BriefingShuffleBagRow(Base):
    """One shuffle bag's state for a user: the member order and how far the draws have gone."""

    __tablename__ = "briefing_state_shuffle_bags"

    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey("briefing_state.user_id", ondelete="CASCADE"), nullable=False
    )
    bag: Mapped[str] = mapped_column(Text, nullable=False)
    member_order: Mapped[list[str]] = mapped_column(array_of(Text), nullable=False)
    next_index: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("user_id", "bag"),
        one_of("bag", members(BriefingBag)),
        CheckConstraint("next_index >= 0", name="next_index_not_negative"),
    )


class PendingBriefItemRow(Base):
    """A run result held for the user's next brief, kept 30 days."""

    __tablename__ = "pending_brief_items"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    source: Mapped[str] = mapped_column(Text, nullable=False)
    #: The task whose run held the item; NULL once deleted, its title still shown.
    task_id: Mapped[str | None] = mapped_column(Text)
    #: The question a held ask stands for; the item goes with it once the user answers.
    ask_wait_id: Mapped[str | None] = mapped_column(Text)
    source_title: Mapped[str] = mapped_column(Text, nullable=False)
    conversation_id: Mapped[str] = mapped_column(Text, nullable=False)
    text_: Mapped[str] = mapped_column(Text, name="text", nullable=False)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference(
            "conversation_id", "conversations", OnDelete.CASCADE, parent_key="conversation_id"
        ),
        owned_reference("task_id", "tasks", OnDelete.SET_NULL),
        owned_reference("ask_wait_id", "waits", OnDelete.CASCADE),
        object_id(),
        one_of("source", members(BriefItemSource)),
        CheckConstraint(
            f"(source = '{BriefItemSource.ASK}') = (ask_wait_id IS NOT NULL)",
            name="ask_wait_id_only_from_an_ask",
        ),
        Index(
            "ix_pending_brief_items_task_id_user_id",
            "task_id",
            "user_id",
            postgresql_where=text("task_id IS NOT NULL"),
        ),
        Index(
            "ix_pending_brief_items_ask_wait_id_user_id",
            "ask_wait_id",
            "user_id",
            postgresql_where=text("ask_wait_id IS NOT NULL"),
        ),
        Index("ix_pending_brief_items_user_id_created_at", "user_id", "created_at"),
        Index("ix_pending_brief_items_created_at", "created_at"),
    )


class ScoutRecipeRow(Base):
    """A learned watch for one integration's tool list: shared when user_id is NULL, else that user's."""

    __tablename__ = "scout_recipes"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    integration_id: Mapped[str] = mapped_column(
        Text, ForeignKey(INTEGRATIONS_ID, ondelete="CASCADE"), nullable=False
    )
    tool_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str | None] = mapped_column(Text, ForeignKey(USERS_ID, ondelete="CASCADE"))
    watch: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(),
        comment="The learned ScoutWatch (its calls, one per question), replaced whole on every learn",
    )
    learned_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        # A shared recipe has no user: NULLs must collide, or two shared recipes could coexist.
        UniqueConstraint(
            "integration_id", "tool_fingerprint", "user_id", postgresql_nulls_not_distinct=True
        ),
        Index("ix_scout_recipes_user_id", "user_id", postgresql_where=text("user_id IS NOT NULL")),
    )


class ScoutRow(Base):
    """What GAIA learned to watch in one of a user's integrations for the brief."""

    __tablename__ = "scouts"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    integration_id: Mapped[str] = mapped_column(
        Text, ForeignKey(INTEGRATIONS_ID, ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    tool_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    recipe_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("scout_recipes.id", ondelete="SET NULL")
    )
    learned_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    down_since: Mapped[datetime | None] = mapped_column(
        AwareDateTime(), comment="When its app first did not answer, in the run it has not answered"
    )
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("status", members(ScoutStatus)),
        UniqueConstraint("user_id", "integration_id"),
        Index("ix_scouts_recipe_id", "recipe_id", postgresql_where=text("recipe_id IS NOT NULL")),
    )


class BriefAppPreferenceRow(Base):
    """A rule the user set in chat for how the brief reads one of their apps."""

    __tablename__ = "brief_app_preferences"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    integration_id: Mapped[str] = mapped_column(
        Text, ForeignKey(INTEGRATIONS_ID, ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    rule: Mapped[str] = mapped_column(Text, nullable=False, comment="The user's own words")
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("kind", members(BriefPreferenceKind)),
        Index("ix_brief_app_preferences_user_id", "user_id"),
    )


class SignalMemoryRow(Base):
    """One outside item a user's scouts have seen, and when the brief last showed it; kept 90 days."""

    __tablename__ = "signal_memory"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    # NULL for GAIA's own items (tasks, reminders), which no integration produced.
    integration_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey(INTEGRATIONS_ID, ondelete="CASCADE")
    )
    external_id: Mapped[str] = mapped_column(
        Text, nullable=False, **external_id(IdIssuer.INTEGRATION)
    )
    first_seen: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    last_seen: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    times_shown: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_shown: Mapped[datetime | None] = mapped_column(AwareDateTime())
    last_state: Mapped[str | None] = mapped_column(
        Text,
        comment="GAIA's own item holds an ItemState; an integration's item, the status its app shows",
    )
    last_due_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    last_title: Mapped[str | None] = mapped_column(Text)
    last_assignees: Mapped[list[str]] = mapped_column(
        array_of(Text), nullable=False, server_default="{}"
    )
    last_amount: Mapped[float | None] = mapped_column(Numeric(asdecimal=False))
    changed_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(),
        comment="When the item's state, due date, title, assignees or amount last changed, as GAIA saw it",
    )
    gone_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(),
        comment="The first complete read of its app that no longer returned it; cleared when seen again",
    )
    gone_state: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("last_state", members(ItemState), open_when="integration_id IS NOT NULL"),
        one_of("gone_state", members(ItemState), open_when="integration_id IS NOT NULL"),
        UniqueConstraint(
            "user_id", "integration_id", "external_id", postgresql_nulls_not_distinct=True
        ),
        Index("ix_signal_memory_last_seen", "last_seen"),
        Index(
            "ix_signal_memory_user_id_gone_at",
            "user_id",
            "gone_at",
            postgresql_where=text("gone_at IS NOT NULL"),
        ),
    )


class MailSenderRow(Base):
    """Who writes to a user often: how much, and what the Inbox desk concluded about them.

    Counted once a morning; one not heard from for DESK_SENDER_KEPT_DAYS goes.
    """

    __tablename__ = "mail_senders"

    user_id: Mapped[str] = user_id_column()
    address: Mapped[str] = mapped_column(Text, nullable=False)
    first_seen: Mapped[date] = mapped_column(Date, nullable=False)
    last_seen: Mapped[date] = mapped_column(Date, nullable=False)
    days: Mapped[int] = mapped_column(Integer, nullable=False)
    mails: Mapped[int] = mapped_column(Integer, nullable=False)
    treatment: Mapped[str | None] = mapped_column(Text)
    suggested_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("user_id", "address"),
        not_blank("address"),
        CheckConstraint("days > 0 AND mails > 0 AND first_seen <= last_seen", name="counted"),
        Index("ix_mail_senders_updated_at", "updated_at"),
    )


class EmailVerdictRow(Base):
    """The Inbox desk's judgment of one email for one user, kept 48 hours."""

    __tablename__ = "email_verdicts"

    user_id: Mapped[str] = user_id_column()
    message_id: Mapped[str] = mapped_column(Text, nullable=False)
    answers: Mapped[dict[str, float]] = mapped_column(
        jsonb(),
        nullable=False,
        comment="Judgment name to the classifier's probability, written and read whole",
    )
    bucket: Mapped[str | None] = mapped_column(Text)
    urgency: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(),
        comment="How likely the email is worth waking the user for, and the urgent choice; whole",
    )
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        one_of("bucket", members(DeskBucket)),
        PrimaryKeyConstraint("user_id", "message_id"),
        Index("ix_email_verdicts_created_at", "created_at"),
    )
