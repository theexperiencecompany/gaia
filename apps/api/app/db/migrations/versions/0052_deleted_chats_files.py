"""Let the outbox delete what deleted chats leave, and the files table hold the images GAIA makes.

Revision ID: 0052_deleted_chats_files
Revises: 0051_temporary_chats
Create Date: 2026-12-28
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0052_deleted_chats_files"
down_revision: str | Sequence[str] | None = "0051_temporary_chats"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EFFECT = "outbox_effect_check"
_KIND = "files_kind_check"
_BEFORE = (
    "'account_deletion', 'account_deletion_email', 'apple_ended_email', 'email',"
    " 'inbox_desk_provision', 'paid_person_sync', 'provider_account_revoke', 'seller_overlap',"
    " 'subscription_welcome_email', 'subscription_workflow_sync', 'support_emails'"
)
_AFTER = (
    "'account_deletion', 'account_deletion_email', 'apple_ended_email', 'deleted_chats', 'email',"
    " 'inbox_desk_provision', 'paid_person_sync', 'provider_account_revoke', 'seller_overlap',"
    " 'subscription_welcome_email', 'subscription_workflow_sync', 'support_emails'"
)


def _allow(effects: str) -> None:
    op.execute(
        f"-- squawk-ignore ban-drop-constraint\nALTER TABLE outbox DROP CONSTRAINT {_EFFECT}"
    )
    op.create_check_constraint(op.f(_EFFECT), "outbox", f"effect IN ({effects})")


def upgrade() -> None:
    _allow(_AFTER)
    # Every row so far is an upload: an image GAIA made had none.
    op.add_column(
        "files", sa.Column("kind", sa.Text(), server_default="chat_upload", nullable=False)
    )
    op.create_check_constraint(
        op.f(_KIND), "files", "kind IN ('chat_upload', 'generated_image')"
    )


def downgrade() -> None:
    # The older build would list these images among the user's uploads.
    op.execute("DELETE FROM files WHERE kind = 'generated_image'")
    op.drop_constraint(op.f(_KIND), "files", type_="check")
    op.drop_column("files", "kind")
    op.execute("DELETE FROM outbox WHERE effect = 'deleted_chats'")
    _allow(_BEFORE)
