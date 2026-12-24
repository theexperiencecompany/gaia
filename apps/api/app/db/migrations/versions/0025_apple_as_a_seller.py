"""Let a subscription be sold by Apple as well as Dodo.

Revision ID: 0025_apple_as_a_seller
Revises: 0024_mobile_devices
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0025_apple_as_a_seller"
down_revision: str | Sequence[str] | None = "0024_mobile_devices"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DODO_ID = "An id the Dodo issues; not a row of ours"
_SELLER_ID = "An id the seller the row names issues; not a row of ours"
_DODO_VALUES = "Values the Dodo defines; the set is theirs"
_SELLER_VALUES = "Values the seller the row names defines; the set is theirs"

# Columns that held only Dodo's ids and now hold whichever seller the row names.
_SHARED_IDS = (
    ("subscriptions", "product_id"),
    ("processed_webhooks", "payment_id"),
    ("processed_webhooks", "subscription_id"),
)


def _describe(new_id: str, old_id: str, new_values: str, old_values: str) -> None:
    for table, column in _SHARED_IDS:
        op.alter_column(
            table,
            column,
            existing_type=sa.Text(),
            existing_nullable=True,
            comment=new_id,
            existing_comment=old_id,
        )
    op.alter_column(
        "processed_webhooks",
        "event_type",
        existing_type=sa.Text(),
        existing_nullable=False,
        comment=new_values,
        existing_comment=old_values,
    )


def upgrade() -> None:
    # The one_seller check below keeps the guarantee: a row Dodo sold always has its id.
    op.execute(
        "-- squawk-ignore ban-drop-not-null\n"
        "ALTER TABLE subscriptions ALTER COLUMN dodo_subscription_id DROP NOT NULL"
    )
    op.add_column(
        "subscriptions",
        sa.Column(
            "apple_original_transaction_id",
            sa.Text(),
            nullable=True,
            comment="An id the App Store issues; not a row of ours",
        ),
    )
    op.add_column(
        "subscriptions",
        sa.Column("next_product_id", sa.Text(), nullable=True, comment=_SELLER_ID),
    )
    op.add_column("subscriptions", sa.Column("price_amount", sa.Integer(), nullable=True))
    op.add_column(
        "subscriptions", sa.Column("grace_until", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "subscriptions",
        sa.Column("is_test_purchase", sa.Boolean(), server_default="false", nullable=False),
    )
    op.create_unique_constraint(
        op.f("subscriptions_apple_original_transaction_id_key"),
        "subscriptions",
        ["apple_original_transaction_id"],
    )
    op.create_check_constraint(
        op.f("subscriptions_one_seller_check"),
        "subscriptions",
        "num_nonnulls(dodo_subscription_id, apple_original_transaction_id) = 1",
    )
    op.create_check_constraint(
        op.f("subscriptions_apple_original_transaction_id_nonblank_check"),
        "subscriptions",
        "apple_original_transaction_id <> ''",
    )
    _describe(_SELLER_ID, _DODO_ID, _SELLER_VALUES, _DODO_VALUES)


def downgrade() -> None:
    _describe(_DODO_ID, _SELLER_ID, _DODO_VALUES, _SELLER_VALUES)
    op.drop_constraint(
        op.f("subscriptions_apple_original_transaction_id_nonblank_check"),
        "subscriptions",
        type_="check",
    )
    op.drop_constraint(op.f("subscriptions_one_seller_check"), "subscriptions", type_="check")
    op.drop_constraint(
        op.f("subscriptions_apple_original_transaction_id_key"), "subscriptions", type_="unique"
    )
    for column in (
        "is_test_purchase",
        "grace_until",
        "price_amount",
        "next_product_id",
        "apple_original_transaction_id",
    ):
        op.drop_column("subscriptions", column)
    op.alter_column(
        "subscriptions", "dodo_subscription_id", existing_type=sa.Text(), nullable=False
    )
