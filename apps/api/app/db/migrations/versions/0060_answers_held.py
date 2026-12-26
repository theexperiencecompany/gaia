"""Hold the user's answer to an approval or a question for a moment, and keep what else a question may get and what became of a mail.

Revision ID: 0060_answers_held
Revises: 0059_watches_that_prove
Create Date: 2026-12-25
"""

from collections.abc import Sequence
from typing import Any

from alembic import op
import sqlalchemy as sa

revision: str = "0060_answers_held"
down_revision: str | Sequence[str] | None = "0059_watches_that_prove"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: What holds an answer: a call GAIA stopped at, and a question it asked.
_ANSWERED = ("approval_ledger", "waits")
#: What a mail the user said yes to leaves behind: where it went, and why it reached nobody.
_MAIL_COLUMNS: tuple[tuple[str, sa.types.TypeEngine[Any], str], ...] = (
    ("sent_thread_id", sa.Text(), "An id the integration the row names issues; not a row of ours"),
    (
        "undelivered_at",
        sa.DateTime(timezone=True),
        "When a mail it was to send is known to have reached nobody",
    ),
    ("undelivered_why", sa.Text(), "Why that mail reached nobody; NULL when nobody knows"),
    (
        "undelivered_settled_at",
        sa.DateTime(timezone=True),
        "The user left that mail out or said what to do instead, or a later one took its place",
    ),
    (
        "replaces_id",
        sa.Text(),
        "The approval whose mail reached nobody, which this one sends again",
    ),
)
_TROUBLES = (
    "changed",
    "inbox_full",
    "limit",
    "no_such_address",
    "signed_out",
    "too_large",
    "turned_away",
    "unsure",
)
_EFFECTS = (
    "account_deletion",
    "account_deletion_email",
    "apple_ended_email",
    "email",
    "inbox_desk_provision",
    "paid_person_sync",
    "provider_account_revoke",
    "seller_overlap",
    "subscription_welcome_email",
    "subscription_workflow_sync",
    "support_emails",
    "task_asks",
    "task_draft_send",
    "task_held_results",
    "task_listener",
    "task_message",
    "task_offer",
    "task_reminder",
    "task_run",
    "tell",
)


def upgrade() -> None:
    for table in _ANSWERED:
        op.add_column(
            table,
            sa.Column(
                "answer_at",
                sa.DateTime(timezone=True),
                nullable=True,
                comment="The user answered it on its task: the answer counts from then unless taken back",
            ),
        )
    op.add_column(
        "waits",
        sa.Column(
            "answer_by",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="The answer is no use after this; NULL when it can wait",
        ),
    )
    op.add_column(
        "waits",
        sa.Column(
            "pick_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Unanswered by then, GAIA picks for the user and asks for one yes; NULL once it did",
        ),
    )
    op.add_column(
        "waits",
        sa.Column(
            "asked_back",
            sa.Text(),
            nullable=True,
            comment="What the user asked back in place of an answer, while GAIA looks into it",
        ),
    )
    # New and empty, so nothing is locked for long.
    op.create_index(
        "ix_waits_pick_at", "waits", ["pick_at"], postgresql_where=sa.text("pick_at IS NOT NULL")
    )
    _admit((*_EFFECTS, "approval_answer", "question_answer"))
    _keep_what_became_of_a_mail()


def _keep_what_became_of_a_mail() -> None:
    for name, kind, comment in _MAIL_COLUMNS:
        op.add_column("approval_ledger", sa.Column(name, kind, nullable=True, comment=comment))
    op.create_foreign_key(
        op.f("approval_ledger_replaces_id_user_id_fkey"),
        "approval_ledger",
        "approval_ledger",
        ["replaces_id", "user_id"],
        ["approval_id", "user_id"],
        ondelete="SET NULL (replaces_id)",
    )
    listed = ", ".join(f"'{trouble}'" for trouble in _TROUBLES)
    for name, rule in (
        ("undelivered_why", f"undelivered_why IN ({listed})"),
        (
            "undelivered_whole",
            "undelivered_at IS NOT NULL"
            " OR (undelivered_why IS NULL AND undelivered_settled_at IS NULL)",
        ),
        ("replaces_another", "replaces_id <> approval_id"),
    ):
        op.create_check_constraint(op.f(f"approval_ledger_{name}_check"), "approval_ledger", rule)
    for name, columns, where in (
        ("user_id_sent_thread_id", ["user_id", "sent_thread_id"], "sent_thread_id IS NOT NULL"),
        (
            "user_id_undelivered",
            ["user_id", "conversation_id"],
            "undelivered_at IS NOT NULL AND undelivered_settled_at IS NULL",
        ),
        ("replaces_id_user_id", ["replaces_id", "user_id"], "replaces_id IS NOT NULL"),
    ):
        op.create_index(
            f"ix_approval_ledger_{name}",
            "approval_ledger",
            columns,
            postgresql_where=sa.text(where),
        )


def downgrade() -> None:
    # Its checks, its key and its indexes go with the columns.
    for name, _, _ in reversed(_MAIL_COLUMNS):
        op.drop_column("approval_ledger", name)
    op.execute("DELETE FROM outbox WHERE effect IN ('approval_answer', 'question_answer')")
    _admit(_EFFECTS)
    op.drop_index("ix_waits_pick_at", table_name="waits")
    for name in ("asked_back", "pick_at", "answer_by"):
        op.drop_column("waits", name)
    for table in _ANSWERED:
        op.drop_column(table, "answer_at")


def _admit(effects: Sequence[str]) -> None:
    listed = ", ".join(f"'{effect}'" for effect in sorted(effects))
    op.execute(
        "-- squawk-ignore ban-drop-constraint\nALTER TABLE outbox DROP CONSTRAINT outbox_effect_check"
    )
    op.create_check_constraint(op.f("outbox_effect_check"), "outbox", f"effect IN ({listed})")
