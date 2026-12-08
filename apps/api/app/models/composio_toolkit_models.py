"""Composio toolkit definitions: what an instance keeps about one toolkit it offers beyond the code catalog."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.document_models import Document
from app.models.field_types import NonBlankStr

# Composio's own category for toolkits it files under none.
UNCATEGORISED_TOOLKIT_CATEGORY = "other"


class ToolkitRecord(BaseModel):
    """What the instance keeps about one toolkit; an admin-enabled one keeps its auth config id in the auth config store."""

    slug: NonBlankStr
    name: str
    description: str
    logo: str | None = None
    category: str = UNCATEGORISED_TOOLKIT_CATEGORY
    auth_scheme: str


class ComposioToolkitDoc(ToolkitRecord, Document):
    """One user-added toolkit definition in ``composio_toolkits``, keyed by ``slug``."""

    model_config = ConfigDict(extra="ignore")

    auth_config_id: str
    # The adding user; None once that account is deleted, since the definition is the instance's.
    created_by: str | None
    created_at: datetime


class ComposioToolkitUpdate(BaseModel):
    """Typed ``$set`` fields for a toolkit definition; definitions are insert-once, so none are settable."""

    model_config = ConfigDict(extra="forbid")
