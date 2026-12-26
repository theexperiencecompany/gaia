"""Tasks with their steps, runs and playbooks, waits, skills, and the per-tool classifier caches."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    column,
    text,
)
from sqlalchemy.orm import Mapped

from app.agents.skills.models import SkillSource
from app.constants.waits import AskAnnouncement, WaitCondition, WaiterKind
from app.db.postgresql import Base
from app.db.tables.column_kinds import (
    Author,
    Process,
    free_label,
    process_id,
)
from app.db.tables.columns import (
    INTEGRATIONS_ID,
    AwareDateTime,
    OnDelete,
    array_of,
    created_at_column,
    jsonb,
    mapped_column,
    members,
    object_id,
    one_of,
    owned_reference,
    owner_key,
    system_owned_user_id_column,
    updated_at_column,
    user_id_column,
)
from app.models.field_types import CLASSIFIER_FINGERPRINT_SHAPE
from app.models.playbook_models import PlaybookRunStatus
from app.models.workflow_execution_models import (
    SKIP_END_REASONS,
)

#: The end reasons of a fire refused before it ran, as the skipped-run CHECK lists them.
_SKIP_END_REASONS = ", ".join(f"'{reason.value}'" for reason in sorted(SKIP_END_REASONS))


class PlaybookRow(Base):
    """The frozen tool-call sequence a task replays instead of running the agent."""

    __tablename__ = "playbooks"

    playbook_id: Mapped[str] = mapped_column(Text, nullable=False)
    task_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = user_id_column()
    description: Mapped[str] = mapped_column(Text, nullable=False)
    steps: Mapped[list[dict[str, object]]] = mapped_column(
        jsonb(),
        nullable=False,
        comment="The written steps (tool, for_each and pick union, nested), replaced whole per revision",
    )
    task_hash: Mapped[str] = mapped_column(Text, nullable=False)
    #: The newest run it was written from; NULL for a recipe that shipped with the app.
    authored_run_id: Mapped[str | None] = mapped_column(Text, **process_id(Process.AGENT_RUN))
    last_run_status: Mapped[str] = mapped_column(Text, nullable=False, server_default="not_run")
    last_run_reason: Mapped[str | None] = mapped_column(Text, **free_label(Author.RUN_CHECK))
    breaks: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference("task_id", "tasks", OnDelete.CASCADE),
        one_of("last_run_status", members(PlaybookRunStatus)),
        PrimaryKeyConstraint("playbook_id"),
        owner_key("playbook_id"),
        UniqueConstraint("task_id", "user_id"),
        Index("ix_playbooks_user_id", "user_id"),
    )


#: The column each condition's subject is stored in: a key to its kind's table.
WAIT_SUBJECT_COLUMNS: dict[WaitCondition, str] = {
    WaitCondition.INTEGRATION_CONNECTED: "subject_integration_id",
    WaitCondition.QUESTION_ANSWERED: "subject_conversation_id",
}
#: The column each kind of waiter is stored in: a key to its kind's table.
WAITER_COLUMNS: dict[WaiterKind, str] = {
    WaiterKind.CHAT: "waiter_conversation_id",
    WaiterKind.TASK: "waiter_task_id",
}
_SUBJECT_KEYS = tuple(WAIT_SUBJECT_COLUMNS.values())


class WaitRow(Base):
    """A waiter to pick back up once the user does what GAIA asked, live for its condition's TTL per ask."""

    __tablename__ = "waits"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    condition: Mapped[str] = mapped_column(Text, nullable=False)
    subject_integration_id: Mapped[str | None] = mapped_column(Text)
    subject_conversation_id: Mapped[str | None] = mapped_column(Text)
    subject_name: Mapped[str] = mapped_column(Text, nullable=False)
    waiter: Mapped[str] = mapped_column(Text, nullable=False)
    waiter_conversation_id: Mapped[str | None] = mapped_column(Text)
    waiter_task_id: Mapped[str | None] = mapped_column(Text)
    stream_id: Mapped[str | None] = mapped_column(Text, **process_id(Process.AGENT_RUN))
    #: The bot chat a question was sent to, where a reply answers it.
    reply_to: Mapped[str | None] = mapped_column(Text)
    #: The name a question is about, as the user would say it; naming it answers it.
    about: Mapped[str | None] = mapped_column(Text)
    #: The answers a question offered; an answer must be one of them.
    choices: Mapped[list[str]] = mapped_column(array_of(Text), nullable=False, server_default="{}")
    #: The integration whose sign-in this question rides with: telling that sign-in covers the question.
    connects_integration: Mapped[str | None] = mapped_column(Text)
    claimed_by: Mapped[str | None] = mapped_column(Text)
    claimed_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    #: Where the ask stands in reaching the user: queued, held by an ask batch, or told. NULL: not an ask to tell.
    announcement: Mapped[str | None] = mapped_column(Text)
    announcement_claimed_by: Mapped[str | None] = mapped_column(Text)
    announcement_claimed_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    answer_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(),
        comment="The user answered it on its task: the answer counts from then unless taken back",
    )
    answer_by: Mapped[datetime | None] = mapped_column(
        AwareDateTime(), comment="The answer is no use after this; NULL when it can wait"
    )
    pick_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(),
        comment="Unanswered by then, GAIA picks for the user and asks for one yes; NULL once it did",
    )
    asked_back: Mapped[str | None] = mapped_column(
        Text, comment="What the user asked back in place of an answer, while GAIA looks into it"
    )
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("condition", members(WaitCondition)),
        one_of("waiter", members(WaiterKind)),
        one_of("announcement", members(AskAnnouncement)),
        # A held ask in the brief points at its wait.
        owner_key(),
        CheckConstraint("(claimed_by IS NULL) = (claimed_at IS NULL)", name="claim_whole"),
        CheckConstraint(
            "(announcement_claimed_by IS NULL) = (announcement_claimed_at IS NULL)",
            name="announcement_claim_whole",
        ),
        ForeignKeyConstraint(
            ["subject_integration_id"], [INTEGRATIONS_ID], ondelete=OnDelete.CASCADE.value
        ),
        owned_reference(
            "subject_conversation_id",
            "conversations",
            OnDelete.CASCADE,
            parent_key="conversation_id",
        ),
        owned_reference(
            "waiter_conversation_id",
            "conversations",
            OnDelete.CASCADE,
            parent_key="conversation_id",
        ),
        owned_reference("waiter_task_id", "tasks", OnDelete.CASCADE),
        CheckConstraint(
            f"num_nonnulls({', '.join(_SUBJECT_KEYS)}) = 1 AND "
            + " AND ".join(
                f"(condition = '{condition.value}' OR {column} IS NULL)"
                for condition, column in WAIT_SUBJECT_COLUMNS.items()
            ),
            name="subject_shape",
        ),
        CheckConstraint(
            f"num_nonnulls({', '.join(WAITER_COLUMNS.values())}) = 1 AND "
            + " AND ".join(
                f"(waiter = '{kind.value}' OR {column} IS NULL)"
                for kind, column in WAITER_COLUMNS.items()
            ),
            name="waiter_shape",
        ),
        # Nulls count as equal, so the kinds a wait does not name still repeat its key.
        UniqueConstraint(
            "user_id",
            "condition",
            *_SUBJECT_KEYS,
            "waiter",
            *WAITER_COLUMNS.values(),
            name="waits_key",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_waits_created_at", "created_at"),
        Index("ix_waits_pick_at", "pick_at", postgresql_where=text("pick_at IS NOT NULL")),
        # The ask batch finds a user's queued or held asks.
        Index(
            "ix_waits_user_id_announcement",
            "user_id",
            "announcement",
            postgresql_where=text("announcement IN ('pending', 'claimed')"),
        ),
        # Each finder leads with the owner and one kind's key, and a parent's delete finds its waits by it.
        *(
            Index(
                f"ix_waits_user_id_{key}",
                "user_id",
                key,
                postgresql_where=column(key).is_not(None),
            )
            for key in (*_SUBJECT_KEYS, *WAITER_COLUMNS.values())
        ),
    )


class SkillRow(Base):
    """An installed agent skill: a user's own, or a system skill every user's agents load."""

    __tablename__ = "skills"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str | None] = system_owned_user_id_column()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    #: The integration whose agent runs the skill; NULL for the executor.
    integration_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey(INTEGRATIONS_ID, ondelete="CASCADE")
    )
    license: Mapped[str | None] = mapped_column(Text)
    compatibility: Mapped[str | None] = mapped_column(Text)
    metadata_: Mapped[dict[str, str]] = mapped_column(
        jsonb(),
        name="metadata",
        nullable=False,
        server_default="{}",
        comment="Free-form frontmatter key-values from SKILL.md, read and written whole",
    )
    allowed_tools: Mapped[list[str]] = mapped_column(
        array_of(Text), nullable=False, server_default="{}"
    )
    body_content: Mapped[str | None] = mapped_column(Text)
    vfs_path: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    source: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text)
    files: Mapped[list[str]] = mapped_column(array_of(Text), nullable=False, server_default="{}")
    installed_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        one_of("source", members(SkillSource)),
        # SKILL.md lives at /skills/<user>/<name>, so a name is the user's whatever agent runs it.
        UniqueConstraint("user_id", "name", postgresql_nulls_not_distinct=True),
        Index("ix_skills_integration_id_enabled_user_id", "integration_id", "enabled", "user_id"),
        Index("ix_skills_user_id_installed_at", "user_id", text("installed_at DESC")),
    )


class HilToolRiskRow(Base):
    """A cached destructiveness verdict for one custom-integration tool and description."""

    __tablename__ = "hil_tool_risk"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    tool_name: Mapped[str] = mapped_column(Text, nullable=False)
    description_hash: Mapped[str] = mapped_column(Text, nullable=False)
    is_destructive: Mapped[bool] = mapped_column(Boolean, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    classified_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (object_id(), UniqueConstraint("tool_name", "description_hash"))


class ToolReadOnlyVerdictRow(Base):
    """A cached read-only verdict for one tool shape from one classifier, kept 30 days."""

    __tablename__ = "tool_read_only_verdicts"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    tool_hash: Mapped[str] = mapped_column(Text, nullable=False)
    #: "<provider>:<model>:<prompt sha256>", from read_only.classifier_fingerprint.
    classifier: Mapped[str] = mapped_column(Text, nullable=False)
    tool_name: Mapped[str] = mapped_column(Text, nullable=False)
    read_only: Mapped[bool] = mapped_column(Boolean, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    classified_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        CheckConstraint(
            f"classifier ~ '{CLASSIFIER_FINGERPRINT_SHAPE}'", name="classifier_fingerprint"
        ),
        UniqueConstraint("tool_hash", "classifier"),
        Index("ix_tool_read_only_verdicts_classified_at", "classified_at"),
    )


class ToolOutputShapeRow(Base):
    """The observed output schema of one tool, and how often it was seen."""

    __tablename__ = "tool_output_shapes"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    tool_name: Mapped[str] = mapped_column(Text, nullable=False)
    #: The MCP integration whose server returned it; NULL for a catalog tool, shared by everyone.
    integration_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey(INTEGRATIONS_ID, ondelete="CASCADE")
    )
    output_schema: Mapped[dict[str, object]] = mapped_column(
        jsonb(),
        nullable=False,
        comment="The tool's observed output as a JSON-schema-like shape, replaced whole per call",
    )
    call_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_seen: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        UniqueConstraint("integration_id", "tool_name", postgresql_nulls_not_distinct=True),
    )
