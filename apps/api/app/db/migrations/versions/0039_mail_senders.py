"""Move what the Inbox desk learned about senders out of a file and into a table code counts in.

Each sender's conclusion and days come along, so no user is told the same thing about a sender
again. What the file said of people and recurring mail goes: nothing reads it any more.

Revision ID: 0039_mail_senders
Revises: 0038_mail_threads
Create Date: 2026-12-23
"""

from collections.abc import Sequence
from datetime import date
import re

from alembic import context, op
import sqlalchemy as sa

from app.db.tables.touch import touch_trigger

revision: str = "0039_mail_senders"
down_revision: str | Sequence[str] | None = "0038_mail_threads"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS = ("activity", "canvas", "log", "sources")
_DELIVERY_RULE = (
    "- deliver every briefing that has content whole, every section, never shortened or "
    "held back as routine\n"
)
_ADDRESS = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_CONCLUSION = re.compile(r"^- conclusion: *(.*)$", re.MULTILINE)
#: Kept a line each, or several on one line with semicolons between.
_DATED = re.compile(r"(?:^- |; *)(first seen|last seen|suggested): *([^;\n]*)", re.MULTILINE)
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_COUNT = re.compile(r"\d{2}-\d{2}: *(\d+)")


def upgrade() -> None:
    op.create_table(
        "mail_senders",
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column("first_seen", sa.Date(), nullable=False),
        sa.Column("last_seen", sa.Date(), nullable=False),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column("mails", sa.Integer(), nullable=False),
        sa.Column("treatment", sa.Text(), nullable=True),
        sa.Column("suggested_on", sa.Date(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint("address <> ''", name=op.f("mail_senders_address_nonblank_check")),
        sa.CheckConstraint(
            "days > 0 AND mails > 0 AND first_seen <= last_seen",
            name=op.f("mail_senders_counted_check"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("mail_senders_user_id_fkey"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", "address", name=op.f("mail_senders_pkey")),
        comment="Who writes to a user often: how much, and what the Inbox desk concluded about them.\n\n"
        "Counted once a morning; one not heard from for DESK_SENDER_KEPT_DAYS goes.",
    )
    op.create_index("ix_mail_senders_updated_at", "mail_senders", ["updated_at"])
    op.execute(touch_trigger("mail_senders"))
    if not context.is_offline_mode():
        # A written script reads no rows; the senders are then learned again.
        _bring_along_what_was_learned()
    op.execute("DELETE FROM task_documents WHERE kind = 'observations'")
    _kinds(_KINDS)
    op.execute(
        sa.text(
            "UPDATE task_documents d SET body = replace(d.body, :rule, '') FROM tasks t"
            " WHERE t.id = d.task_id AND t.external_ref_source = 'inbox_desk' AND d.kind = 'canvas'"
        ).bindparams(rule=_DELIVERY_RULE)
    )


def downgrade() -> None:
    _kinds((*_KINDS, "observations"))
    op.drop_table("mail_senders")


def _bring_along_what_was_learned() -> None:
    connection = op.get_bind()
    kept = connection.execute(
        sa.text(
            "SELECT t.user_id, d.body, d.updated_at::date AS seen FROM task_documents d"
            " JOIN tasks t ON t.id = d.task_id"
            " WHERE d.kind = 'observations' AND t.external_ref_source = 'inbox_desk'"
        )
    ).all()
    rows = [
        {"user_id": user_id, **sender}
        for user_id, body, seen in kept
        for sender in senders_in(body, seen)
    ]
    if rows:
        connection.execute(
            sa.text(
                "INSERT INTO mail_senders (user_id, address, first_seen, last_seen, days, mails,"
                " treatment, suggested_on) VALUES (:user_id, :address, :first_seen,"
                " :last_seen, :days, :mails, :treatment, :suggested_on)"
                " ON CONFLICT DO NOTHING"
            ),
            rows,
        )


def senders_in(body: str, seen: date) -> list[dict[str, object]]:
    """Read each sender's block out of an observations file; a day it does not give is the file's own."""
    found: list[dict[str, object]] = []
    for block in re.split(r"^### +", body, flags=re.MULTILINE)[1:]:
        address = block.partition("\n")[0].strip().casefold()
        concluded = _CONCLUSION.search(block)
        if not _ADDRESS.fullmatch(address) or concluded is None or not concluded[1].strip():
            continue
        said = dict(_DATED.findall(block))
        last = _day(said.get("last seen")) or seen
        first = min(_day(said.get("first seen")) or last, last)
        counts = [int(n) for n in _COUNT.findall(block) if int(n)]
        found.append(
            {
                "address": address,
                "first_seen": first,
                "last_seen": last,
                "days": max(len(counts), 1),
                "mails": max(sum(counts), 1),
                "treatment": concluded[1].strip(),
                "suggested_on": _day(said.get("suggested")),
            }
        )
    return found


def _day(said: str | None) -> date | None:
    match = _DAY.search(said or "")
    return date.fromisoformat(match.group()) if match else None


def _kinds(kinds: Sequence[str]) -> None:
    listed = ", ".join(f"'{kind}'" for kind in sorted(kinds))
    op.execute(
        "-- squawk-ignore ban-drop-constraint\n"
        "ALTER TABLE task_documents DROP CONSTRAINT task_documents_kind_check"
    )
    op.create_check_constraint(
        op.f("task_documents_kind_check"), "task_documents", f"kind IN ({listed})"
    )
