"""The release's own bookkeeping: which data-migration and self-host upgrade steps have been applied."""

from datetime import datetime

from sqlalchemy import Text
from sqlalchemy.orm import Mapped

from app.db.postgresql import Base
from app.db.tables.column_kinds import cli_owned
from app.db.tables.columns import AwareDateTime, mapped_column
from app.db.timeline_rules import NotRecorded


class DeployStepRow(Base):
    """A release step (scripts/post_deploy.py) that ran to completion; a step with no row is pending."""

    __tablename__ = "deploy_steps"
    timeline = NotRecorded("our own releases, not about a user")

    name: Mapped[str] = mapped_column(Text, primary_key=True)


class UpgradeStepRow(Base):
    """A self-host data upgrade step (packages/cli/src/upgrades) applied to this database; no row means pending."""

    __tablename__ = "upgrade_steps"
    timeline = NotRecorded("a self-hosted install's upgrades")

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(
        AwareDateTime(), nullable=False, **cli_owned("When the step's verify passed")
    )
    release: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        **cli_owned(
            "The GAIA release the install ran when the step applied; older ones can't read it"
        ),
    )
