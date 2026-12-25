"""One nightly count of how GAIA was used."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.constants.chat import ConversationSource
from app.constants.product_totals import ProductMetric
from app.models.document_models import Document
from app.models.field_types import Int64
from app.models.payment_models import PlanType


class DailyProductTotal(Document):
    """How many of one metric a UTC day had, for one plan on one surface."""

    day: date
    metric: ProductMetric
    plan: PlanType
    surface: ConversationSource | Literal["all"]
    count: Int64


class DailyProductTotalUpdate(BaseModel):
    """A total is written once and never changed."""

    model_config = ConfigDict(extra="forbid")
