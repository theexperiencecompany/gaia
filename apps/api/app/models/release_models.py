"""A release step (scripts/post_deploy.py) as stored once it has run to completion."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.document_models import Document


class DeployStepDocument(Document):
    """A release step that ran to completion; a step with no row is pending."""

    name: str
    applied_at: datetime


class DeployStepUpdate(BaseModel):
    """No field is settable: an applied step stays applied."""

    model_config = ConfigDict(extra="forbid")
