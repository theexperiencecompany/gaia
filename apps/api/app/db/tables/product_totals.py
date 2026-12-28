"""Nightly product totals, which hold no user id so an erased account never changes them."""

import datetime as dt

from sqlalchemy import BigInteger, Date, PrimaryKeyConstraint, Text
from sqlalchemy.orm import Mapped

from app.constants.chat import ConversationSource
from app.constants.product_totals import EVERY_SURFACE, ProductMetric
from app.db.postgresql import Base
from app.db.tables.column_kinds import Reader, recorded_fact
from app.db.tables.columns import mapped_column, members, one_of
from app.db.timeline_rules import NotRecorded
from app.models.payment_models import PlanType


class DailyProductTotalRow(Base):
    """How many of one metric a UTC day had, per plan and surface; written once, so later deletions leave it."""

    __tablename__ = "daily_product_totals"
    timeline = NotRecorded("counts without users")

    day: Mapped[dt.date] = mapped_column(Date, nullable=False)
    metric: Mapped[str] = mapped_column(Text, nullable=False)
    plan: Mapped[str] = mapped_column(Text, nullable=False)
    surface: Mapped[str] = mapped_column(Text, nullable=False)
    count: Mapped[int] = mapped_column(
        BigInteger, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )

    __table_args__ = (
        PrimaryKeyConstraint("day", "metric", "plan", "surface"),
        one_of("metric", members(ProductMetric)),
        one_of("plan", members(PlanType)),
        one_of("surface", (EVERY_SURFACE, *members(ConversationSource))),
    )
