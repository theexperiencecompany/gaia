"""Task templates as stored: what people copy from Explore."""

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from app.constants.tasks import TaskDelivery
from app.models.document_models import Document
from app.models.field_types import HexColor, NonBlankStr


class TaskTemplateDocument(Document):
    """A task anyone can copy; one with no user_id is GAIA's own."""

    id: NonBlankStr
    user_id: NonBlankStr | None = None
    slug: NonBlankStr | None = None
    title: NonBlankStr
    summary: str = ""
    body: str
    icon: str | None = None
    icon_color: HexColor | None = None
    #: The trigger a copy starts with, as the form sends one.
    trigger: dict[str, JsonValue] | None = None
    delivery: TaskDelivery = TaskDelivery.NOW
    categories: list[str] = Field(default_factory=list)
    is_featured: bool = False
    published_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @model_validator(mode="after")
    def _only_gaia_is_featured(self) -> "TaskTemplateDocument":
        if self.is_featured and self.user_id is not None:
            raise ValueError("only GAIA's own template is featured")
        return self


class TaskTemplateUpdate(BaseModel):
    """The columns publishing a task again rewrites."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    summary: str | None = None
    body: str | None = None
    icon: str | None = None
    icon_color: str | None = None
    trigger: dict[str, JsonValue] | None = None
    delivery: TaskDelivery | None = None
    published_at: datetime | None = None


class TemplateAuthor(BaseModel):
    """Who published a template, as its card names them."""

    name: str
    picture: str | None = None
