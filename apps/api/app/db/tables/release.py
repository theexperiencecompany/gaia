"""The release's own bookkeeping: which data-migration steps have been applied."""

from datetime import datetime

from sqlalchemy import DateTime, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.postgresql import Base


class DeployStepRow(Base):
    """A release step (scripts/post_deploy.py) that ran to completion; a step with no row is pending."""

    __tablename__ = "deploy_steps"

    name: Mapped[str] = mapped_column(Text, primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
