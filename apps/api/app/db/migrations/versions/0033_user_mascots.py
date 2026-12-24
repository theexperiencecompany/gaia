"""A user's own GAIA: the name they gave it, its skin and what it wears.

Revision ID: 0033_user_mascots
Revises: 0032_push_token_phone_index
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

from app.db.tables.touch import touch_trigger

revision: str = "0033_user_mascots"
down_revision: str | Sequence[str] | None = "0032_push_token_phone_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_mascots",
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("skin", sa.Text(), nullable=False),
        sa.Column("eye_style", sa.Text(), nullable=False),
        sa.Column("eye_colour", sa.Text(), nullable=True),
        sa.Column("headwear", sa.Text(), nullable=True),
        sa.Column("eyewear", sa.Text(), nullable=True),
        sa.Column("earwear", sa.Text(), nullable=True),
        sa.Column("neckwear", sa.Text(), nullable=True),
        sa.Column("companion", sa.Text(), nullable=True),
        sa.Column("gag", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(
            "char_length(name) BETWEEN 1 AND 24 AND name = btrim(name)",
            name=op.f("user_mascots_name_length_check"),
        ),
        sa.CheckConstraint(
            "skin IN ("
            "'agate', 'astronaut', 'aurora', 'black-gold', 'blueprint', 'bubblegum', "
            "'burgundy', 'cherry', 'chrome', 'clear-shell', 'comic-print', 'contour-map', "
            "'coral', 'deep-sea', 'disco', 'dragon-scale', 'dunes', 'earth', 'emerald', "
            "'event-horizon', 'gaia', 'golden-hour', 'graphite', 'great-wave', "
            "'guilloche', 'jupiter', 'kintsugi', 'knit', 'koi-pond', 'lavender', 'lime', "
            "'magma', 'mars', 'mercury', 'midnight', 'mint', 'moon', 'moss-garden', "
            "'nebula', 'neon-city', 'neptune', 'orchid', 'pearl', 'porcelain', 'race-day', "
            "'rose', 'sage', 'samurai', 'saturn', 'sky', 'snow', 'stained-glass', "
            "'stealth', 'sun', 'sunshine', 'teal', 'terrazzo', 'thermal', 'titanium', "
            "'ultraviolet', 'uranus', 'venus', 'violet')",
            name=op.f("user_mascots_skin_check"),
        ),
        sa.CheckConstraint(
            "eye_style IN ("
            "'pixel', 'smooth')",
            name=op.f("user_mascots_eye_style_check"),
        ),
        sa.CheckConstraint(
            "eye_colour IN ("
            "'amber', 'blue', 'green', 'pink', 'red', 'violet', 'white')",
            name=op.f("user_mascots_eye_colour_check"),
        ),
        sa.CheckConstraint(
            "headwear IN ("
            "'antlers', 'bear-hood', 'beret', 'bow', 'bucket-hat', 'cat-hood', 'crown', "
            "'dad-cap', 'fisherman-beanie', 'flower', 'flower-crown', 'grad-cap', 'hoodie', "
            "'laurel', 'party-hat', 'santa', 'straw-hat', 'western-hat', 'wizard')",
            name=op.f("user_mascots_headwear_check"),
        ),
        sa.CheckConstraint(
            "eyewear IN ("
            "'aviators', 'cat-eye', 'cyber-visor', 'heart-shades', 'monocle', 'pixel-shades', "
            "'shades', 'ski-goggles', 'slim-shades', 'thick-frames', 'wire-rounds')",
            name=op.f("user_mascots_eyewear_check"),
        ),
        sa.CheckConstraint(
            "earwear IN ("
            "'earbuds', 'fox-ears', 'ram-horns', 'retro-foam', 'studio-headphones')",
            name=op.f("user_mascots_earwear_check"),
        ),
        sa.CheckConstraint(
            "neckwear IN ("
            "'bandana', 'bow-tie', 'chunky-scarf', 'gold-chain', 'pearls')",
            name=op.f("user_mascots_neckwear_check"),
        ),
        sa.CheckConstraint(
            "companion IN ("
            "'butterflies', 'cape', 'fireflies', 'halo', 'katana', 'koi-orbit', "
            "'little-bird', 'mini-gaia', 'napping-cat', 'origami-crane', 'satellite', "
            "'thrusters', 'wings')",
            name=op.f("user_mascots_companion_check"),
        ),
        sa.CheckConstraint(
            "gag IN ("
            "'3d-glasses', 'coffee-drip', 'cone-of-shame', 'cooking-pot', 'flamingo-float', "
            "'fried-egg', 'googly-eyes', 'lobster-bib', 'name-badge', 'octopus', "
            "'out-of-office', 'pigeon', 'price-tag', 'raccoon', 'rain-cloud', 'rubber-duck', "
            "'silly-disguise', 'sleep-mask', 'snorkel', 'spa-day', 'sticky-notes', "
            "'tinfoil-hat', 'traffic-cone', 'travel-pillow', 'ufo')",
            name=op.f("user_mascots_gag_check"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("user_mascots_user_id_fkey"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("user_mascots_pkey")),
        comment="A user's own GAIA: the name they gave it, its skin and what it wears. No row until they meet it.",
    )
    op.execute(touch_trigger("user_mascots"))


def downgrade() -> None:
    op.drop_table("user_mascots")
