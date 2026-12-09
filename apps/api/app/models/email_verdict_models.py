"""The email_verdicts collection: one email's JEV answers and the bucket code derived from them."""

from datetime import UTC, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.constants.desk_buckets import DeskBucket, Judgment
from app.models.document_models import OwnedDocument
from app.models.field_types import NonBlankStr
from app.services.quiet_hours_urgency import Urgency

#: P(true) for one judgment; NaN and infinity are not probabilities and not JSON.
Probability = Annotated[float, Field(ge=0, le=1)]


class EmailVerdictDocument(OwnedDocument):
    """One user's verdict on one Gmail message, kept 48h so the sweep reuses the gate's call.

    answers holds P(true) per judgment JEV was asked; it is empty for a conversation, reply unasked.
    """

    message_id: NonBlankStr
    answers: dict[Judgment, Probability]
    bucket: DeskBucket | None = None
    # Asked only inside quiet hours.
    urgency: Urgency | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class EmailVerdictUpdate(BaseModel):
    """A verdict asked again for the same message, replacing the kept one."""

    model_config = ConfigDict(extra="forbid")

    answers: dict[Judgment, Probability]
    bucket: DeskBucket | None
    urgency: Urgency | None
